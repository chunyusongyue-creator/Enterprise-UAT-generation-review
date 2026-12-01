"""Run-local, verbatim store for human answers to Requirement Gap questions.

Rules enforced here (Prompt section C):

* the uploaded requirement is never modified;
* only answers a human explicitly confirmed may reach the enhancement context;
* an answer is stored exactly as typed (no paraphrase, no model rewrite);
* an answer that contradicts the requirement becomes CONFLICT_NEEDS_RESOLUTION
  instead of silently overriding the source;
* unanswered questions expire to NEEDS_CLARIFICATION after a timeout and never
  block the other requirements.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = "BANK_V1_CLARIFICATIONS_V1"
DEFAULT_TIMEOUT_SECONDS = 300  # 5 minutes, per the Prompt

# ---------------------------------------------------------------------------
# Human answer validation statuses
#
# A user clicking "confirm" only means the answer was submitted; it does NOT
# mean the text is a relevant business fact.  The statuses below are decided by
# one batched semantic model call and enforced by Python gates:
#   * only ANSWERED_VALID may ever reach the Generator's requirement context;
#   * insufficient / irrelevant answers stay in the audit record;
#   * skipped answers never enter the requirement;
#   * deferred/unvalidated answers are kept but never applied.
# ---------------------------------------------------------------------------
ANSWERED_VALID = "ANSWERED_VALID"
ANSWER_INSUFFICIENT = "ANSWER_INSUFFICIENT"
ANSWER_IRRELEVANT = "ANSWER_IRRELEVANT"
SKIPPED = "SKIPPED"
DEFERRED = "DEFERRED"
ANSWER_STATUSES = (ANSWERED_VALID, ANSWER_INSUFFICIENT, ANSWER_IRRELEVANT,
                   SKIPPED, DEFERRED)
ANSWER_VALIDATION_SCHEMA_VERSION = "BANK_V1_ANSWER_VALIDATION_V1"

ANSWER_VALIDATION_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question_id": {"type": "string"},
                    "status": {"type": "string"},
                    "reason": {"type": "string"},
                    "reason_zh": {"type": "string"},
                    "reason_en": {"type": "string"},
                    "business_fact": {"type": "string"},
                },
                "required": ["question_id", "status", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone().isoformat(timespec="seconds")


_NEGATION = re.compile(r"不得|禁止|不允许|不能|must not|shall not|may not|forbidden", re.I)
_PERMISSION = re.compile(r"允许|可以|may |is allowed|permitted", re.I)
_NUMBER = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text or "")}


class ClarificationStore:
    """One file per Run: bank_v1/approved_clarifications.json."""

    def __init__(self, run_dir: str | Path, run_id: str):
        self.folder = Path(run_dir)
        self.run_id = str(run_id)
        self.path = self.folder / "bank_v1" / "approved_clarifications.json"

    # -- persistence -----------------------------------------------------
    def _empty(self) -> dict:
        return {"schema_version": SCHEMA_VERSION, "run_id": self.run_id,
                "source_requirement_modified": False,
                "policy": "ONLY_CONFIRMED_VERBATIM_ANSWERS_REACH_GENERATION",
                "items": [], "conflicts": [], "updated_at": ""}

    def load(self) -> dict:
        if not self.path.is_file() or self.path.is_symlink():
            return self._empty()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return self._empty()
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            return self._empty()
        data.setdefault("items", [])
        data.setdefault("conflicts", [])
        return data

    def save(self, data: dict) -> dict:
        data["updated_at"] = _iso(_now())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name("." + self.path.name + "." + str(os.getpid()) + ".tmp")
        try:
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)
        return data

    # -- questions -------------------------------------------------------
    def register_questions(self, gap_report: dict) -> dict:
        """Add unanswered questions from a Gap Analyzer report (idempotent)."""
        data = self.load()
        existing = {item.get("question_id") for item in data["items"]}
        now = _iso(_now())
        for requirement in gap_report.get("requirements", []) or []:
            for gap in requirement.get("gaps", []) or []:
                qid = str(gap.get("gap_id") or "")
                if not qid or qid in existing:
                    continue
                data["items"].append({
                    "question_id": qid,
                    "requirement_id": str(gap.get("requirement_id") or ""),
                    "gap_type": str(gap.get("gap_type") or ""),
                    "question": str(gap.get("question") or ""),
                    "source_quote": str(gap.get("source_quote") or ""),
                    "severity": str(gap.get("severity") or ""),
                    "blocking": bool(gap.get("blocking")),
                    "status": "PENDING",
                    "asked_at": now,
                    "answered_at": "",
                    "answer": "",
                    "confirmed": False,
                    "conflict": False,
                })
                existing.add(qid)
        return self.save(data)

    def pending(self) -> list[dict]:
        return [item for item in self.load()["items"] if item.get("status") == "PENDING"]

    def answer(self, question_id: str, answer_text: str, *, confirmed: bool = True) -> dict:
        """Store a human answer VERBATIM; never rewrite it."""
        data = self.load()
        for item in data["items"]:
            if item.get("question_id") != question_id:
                continue
            item["answer"] = str(answer_text or "")   # verbatim, no trimming/copy-edit
            item["confirmed"] = bool(confirmed)
            item["answered_at"] = _iso(_now())
            item["status"] = "ANSWERED" if confirmed else "UNCONFIRMED"
            return self.save(data)
        raise KeyError(f"未知的澄清问题：{question_id}")

    def skip(self, question_id: str) -> dict:
        data = self.load()
        for item in data["items"]:
            if item.get("question_id") != question_id:
                continue
            item["status"] = "SKIPPED"
            item["confirmed"] = False
            item["answered_at"] = _iso(_now())
            return self.save(data)
        raise KeyError(f"未知的澄清问题：{question_id}")

    def expire_unanswered(self, *, timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
                          now: datetime | None = None) -> dict:
        """5 minutes without an answer -> NEEDS_CLARIFICATION (never invented)."""
        data = self.load()
        reference = now or _now()
        changed = False
        for item in data["items"]:
            if item.get("status") != "PENDING":
                continue
            asked = item.get("asked_at") or ""
            try:
                asked_at = datetime.fromisoformat(asked)
            except (TypeError, ValueError):
                continue
            if (reference - asked_at).total_seconds() >= timeout_seconds:
                item["status"] = "NEEDS_CLARIFICATION"
                changed = True
        return self.save(data) if changed else data

    # -- conflict detection ---------------------------------------------
    def detect_conflict(self, item: dict, requirement_text: str) -> bool:
        """A confirmed answer must not silently override the requirement."""
        answer = str(item.get("answer") or "")
        if not answer.strip():
            return False
        # 1) Opposite permission on the same requirement.
        if _NEGATION.search(answer) and _PERMISSION.search(requirement_text):
            return True
        if _PERMISSION.search(answer) and _NEGATION.search(requirement_text):
            return True
        # 2) A concrete number that contradicts a number already in the source.
        answer_numbers, source_numbers = _numbers(answer), _numbers(requirement_text)
        if answer_numbers and source_numbers and not (answer_numbers & source_numbers):
            return True
        return False

    def mark_conflicts(self, requirements_by_id: dict[str, str]) -> dict:
        data = self.load()
        conflicts = []
        for item in data["items"]:
            if item.get("status") != "ANSWERED" or not item.get("confirmed"):
                continue
            source = requirements_by_id.get(str(item.get("requirement_id") or ""), "")
            if self.detect_conflict(item, source):
                item["status"] = "CONFLICT_NEEDS_RESOLUTION"
                item["conflict"] = True
                conflicts.append({
                    "question_id": item.get("question_id"),
                    "requirement_id": item.get("requirement_id"),
                    "answer": item.get("answer"),
                    "source_quote": item.get("source_quote"),
                    "resolution": "NEEDS_HUMAN_DECISION",
                })
        data["conflicts"] = conflicts
        return self.save(data)

    # -- what may reach generation --------------------------------------
    def approved_for_generation(self) -> dict[str, list[dict]]:
        """Only confirmed, non-conflicting answers, grouped by requirement."""
        grouped: dict[str, list[dict]] = {}
        for item in self.load()["items"]:
            if item.get("status") != "ANSWERED" or not item.get("confirmed"):
                continue
            grouped.setdefault(str(item.get("requirement_id") or ""), []).append({
                "question": item.get("question"),
                "answer": item.get("answer"),      # verbatim
                "source_quote": item.get("source_quote"),
                "question_id": item.get("question_id"),
                "confirmed_at": item.get("answered_at"),
            })
        return grouped

    def generation_context(self) -> dict:
        """A SEPARATE context block; the uploaded requirement stays untouched."""
        return {
            "authority": "HUMAN_APPROVED_CLARIFICATION",
            "source_requirement_modified": False,
            "by_requirement": self.approved_for_generation(),
            "unresolved": [
                {"question_id": i.get("question_id"),
                 "requirement_id": i.get("requirement_id"),
                 "status": i.get("status")}
                for i in self.load()["items"]
                if i.get("status") in ("PENDING", "NEEDS_CLARIFICATION",
                                        "CONFLICT_NEEDS_RESOLUTION", "UNCONFIRMED")
            ],
        }

def filter_clarifications(payload, *, input_sha256, requirement_ids, run_id=""):
    """只接受与本份需求同一指纹、同一 Requirement 集合的已批准澄清。

    返回 ``(by_requirement, report)``：
    * 指纹不一致 / 未声明指纹 → 全部拒绝（不同文档、不同银行不能互相污染）；
    * Requirement ID 不在本次文档中 → 该条拒绝；
    * 只接受 ``approved`` 为真的条目。
    """
    report = {"accepted": 0, "rejected": 0, "reasons": []}
    expected_sha = str(input_sha256 or "").strip().lower()
    known_ids = {str(item).strip() for item in (requirement_ids or []) if str(item).strip()}
    source = payload if isinstance(payload, dict) else {}
    declared_sha = str(source.get("input_sha256") or "").strip().lower()
    declared_run = str(source.get("run_id") or "").strip()
    expected_run = str(run_id or "").strip()
    by_requirement = source.get("by_requirement") or {}
    if not expected_sha:
        report["reasons"].append("当前文档没有可核对的指纹")
        return {}, report
    if not declared_sha:
        report["reasons"].append("澄清文件未声明源文档指纹，拒绝使用")
        return {}, report
    if declared_sha != expected_sha:
        report["reasons"].append("澄清文件属于另一份文档（指纹不一致）")
        return {}, report
    if expected_run and declared_run != expected_run:
        report["reasons"].append("澄清文件不属于当前 Run（run_id 不一致）")
        return {}, report
    accepted = {}
    rejected_by_status = {}
    for requirement_id, answers in (by_requirement.items()
                                    if isinstance(by_requirement, dict) else []):
        rid = str(requirement_id or "").strip()
        if rid not in known_ids:
            report["rejected"] += len(answers or [])
            report["reasons"].append(f"未知 Requirement：{rid}")
            continue
        for answer in (answers or []):
            if not isinstance(answer, dict):
                continue
            validation = answer.get("validation")
            validation = validation if isinstance(validation, dict) else {}
            validation_status = str(validation.get("status") or "").upper()
            if not validation_status:
                # Old payloads (before answer validation) must never be
                # silently promoted to business facts.
                rejected_by_status["NOT_VALIDATED_LEGACY"] = (
                    rejected_by_status.get("NOT_VALIDATED_LEGACY", 0) + 1)
                report["rejected"] += 1
                continue
            if validation_status != ANSWERED_VALID:
                rejected_by_status[validation_status] = (
                    rejected_by_status.get(validation_status, 0) + 1)
                report["rejected"] += 1
                continue
            if answer.get("approved") is False:
                report["rejected"] += 1
                continue
            if str(answer.get("authority") or "").upper() == "SUGGESTION_ONLY":
                # Defense in depth: an AI suggestion never becomes a formal
                # business fact, even if a caller marks it approved.
                report["rejected"] += 1
                continue
            answer_run = str(answer.get("run_id") or "").strip()
            if expected_run and answer_run and answer_run != expected_run:
                rejected_by_status["CROSS_RUN"] = (
                    rejected_by_status.get("CROSS_RUN", 0) + 1)
                report["rejected"] += 1
                continue
            if not str(answer.get("answer") or "").strip():
                report["rejected"] += 1
                continue
            accepted.setdefault(rid, []).append(answer)
            report["accepted"] += 1
    if rejected_by_status:
        report["rejected_by_status"] = rejected_by_status
        report["reasons"].append(
            "未通过业务相关性校验而未应用：" + "、".join(
                f"{status}={count}" for status, count in rejected_by_status.items()))
    return accepted, report


# ---------------------------------------------------------------------------
# Question status classification (display + "do not ask again")
#
# The 02 page used to match answers only by ``gap_id``; the archived record did
# not persist that id, so four submitted answers were shown as "没回答" while
# the header counted them.  Classification is deliberately deterministic and
# transparent: no model call, no invented matching.  Every status carries the
# evidence it used (clarification answer / AC marker / optional-detail rule).
# ---------------------------------------------------------------------------

QUESTION_ANSWERED = "ANSWERED"
QUESTION_SKIPPED = "SKIPPED"
QUESTION_PENDING = "PENDING"
QUESTION_ANSWERED_BY_AC = "ANSWERED_BY_AC"
QUESTION_OPTIONAL = "OPTIONAL_RISK_SUGGESTION"
QUESTION_PARTIAL = "PARTIALLY_ANSWERED"
QUESTION_DEFERRED = "DEFERRED"
QUESTION_SUPPLEMENT = "SUPPLEMENT_NOT_IN_CURRENT_LIST"

STATUS_LABELS = {
    QUESTION_ANSWERED: "已回答",
    QUESTION_SKIPPED: "已跳过",
    QUESTION_PENDING: "待确认",
    QUESTION_ANSWERED_BY_AC: "已由 AC 回答",
    QUESTION_OPTIONAL: "可选风险建议",
    QUESTION_PARTIAL: "部分已回答",
    QUESTION_DEFERRED: "暂缓确认",
    QUESTION_SUPPLEMENT: "不属于当前问题列表的补充记录",
}

_MODEL_QUESTION_CLASSIFICATIONS = (
    "BLOCKING_GAP", "PARTIALLY_ANSWERED", "OPTIONAL_RISK_SUGGESTION",
    "ANSWERED_BY_AC", "DEFERRED",
)

_OPTIONAL_TOPIC = re.compile(r"呈现|展示|队列|界面|文案|格式|报表|日志|页面|排版")
_NUMERIC_DETAIL = re.compile(
    r"多久|多长时间|几天|几个|多少|金额|比例|费率|阈值|上限|下限|时限|次数|时长|"
    r"窗口|间隔|何时|分值|评分|限额")
_CONCEPT_AC_WORDS = (
    ("状态", ("status",)),
    ("客户", ("customer",)),
    ("通知", ("notification",)),
    ("金额", ("amount", "balance")),
    ("冲正", ("reversal", "reverse")),
    ("复核", ("review",)),
    ("重复", ("duplicate",)),
    ("超时", ("timeout", "delay", "pending")),
    ("渠道", ("channel", "push", "sms")),
    ("记录", ("record", "linked")),
    ("失败", ("fail",)),
    ("成功", ("success",)),
)


def _compact(text) -> str:
    return re.sub(r"\s+", "", str(text or "")).casefold()


def _answers_index(approved_answers) -> dict:
    """(requirement_id, identity) -> approved answer entry."""
    index = {}
    source = approved_answers if isinstance(approved_answers, dict) else {}
    by_requirement = source.get("by_requirement")
    if not isinstance(by_requirement, dict):
        by_requirement = {}
    for requirement_id, answers in by_requirement.items():
        rid = str(requirement_id or "").strip()
        for answer in answers or []:
            if not isinstance(answer, dict):
                continue
            text = str(answer.get("answer") or "").strip()
            if not text:
                continue
            entry = {
                "question_id": str(answer.get("question_id") or ""),
                "question": str(answer.get("question") or ""),
                "answer": text,
                "source_quote": str(answer.get("source_quote") or ""),
                "status": str(answer.get("status") or "").upper(),
                "approved": answer.get("approved") is not False,
                "validation": (dict(answer.get("validation"))
                               if isinstance(answer.get("validation"), dict) else {}),
            }
            for identity in (_compact(entry["question"]), _compact(entry["source_quote"]),
                             str(entry["question_id"]).strip()):
                if identity:
                    index.setdefault((rid, identity), entry)
    return index


def _ac_index(requirements) -> dict:
    """requirement_id -> [{marker, text}] from Base AC lists."""
    index = {}
    for requirement in requirements or []:
        if not isinstance(requirement, dict):
            continue
        rid = str(requirement.get("requirement_id") or "").strip()
        acs = requirement.get("acceptance_criteria") or []
        if not isinstance(acs, list):
            continue
        values = []
        for position, ac in enumerate(acs, start=1):
            text = str(ac or "").strip()
            if not text:
                continue
            match = re.match(r"^\s*(\d{1,4})[.、)．]\s+", text)
            marker = str(position)
            if match:
                marker = match.group(1)
                text = text[match.end():]
            values.append({"marker": marker, "text": text.strip()})
        index[rid] = values
    return index


def classify_question(question, *, answers_index, ac_index, default_status="") -> dict:
    """One question -> status + reason, never inventing an answer."""
    question = question if isinstance(question, dict) else {}
    rid = str(question.get("requirement_id") or "").strip()
    qid = str(question.get("gap_id") or question.get("question_id") or "").strip()
    text = str(question.get("question") or "").strip()
    quote = str(question.get("source_quote") or "").strip()
    gap_type = str(question.get("gap_type") or "")

    answer_entry = (answers_index.get((rid, _compact(text)))
                    or answers_index.get((rid, _compact(quote)))
                    or (answers_index.get((rid, qid)) if qid else None))
    embedded = str(question.get("validation_status") or "").upper()
    if embedded in ANSWER_STATUSES:
        if embedded == ANSWERED_VALID:
            return {
                "status": QUESTION_ANSWERED,
                "reason": "回答已通过业务相关性与充分性校验。",
                "answer": str(question.get("answer") or ""),
                "ac_marker": "", "ac_text": "",
            }
        if embedded == SKIPPED:
            return {"status": QUESTION_SKIPPED, "reason": "用户选择跳过，按原文生成。",
                    "answer": "", "ac_marker": "", "ac_text": ""}
        return {
            "status": QUESTION_PENDING,
            "reason": ("回答未通过业务相关性校验（" + embedded + "）："
                       + str(question.get("validation_reason") or "")[:300]),
            "answer": str(question.get("answer") or ""),
            "ac_marker": "", "ac_text": "",
        }
    if answer_entry:
        validation = answer_entry.get("validation") or {}
        validation_status = str(validation.get("status") or "").upper()
        if validation_status and validation_status != ANSWERED_VALID:
            return {
                "status": QUESTION_PENDING,
                "reason": ("回答未通过业务相关性校验（" + validation_status + "）："
                           + str(validation.get("reason") or "")[:300]),
                "answer": answer_entry["answer"],
                "ac_marker": "", "ac_text": "",
            }
        return {
            "status": QUESTION_ANSWERED,
            "reason": ("回答已通过业务相关性校验。"
                       if validation_status else
                       "与本 Run 已提交的人工澄清回答匹配（按问题原文/原文引用核对）。"),
            "answer": answer_entry["answer"],
            "ac_marker": "",
            "ac_text": "",
        }
    if default_status == QUESTION_SKIPPED:
        return {"status": QUESTION_SKIPPED, "reason": "用户选择跳过，按原文生成。",
                "answer": "", "ac_marker": "", "ac_text": ""}

    # 模型在同一个 Preflight 调用里给出的语义分类优先于任何文本启发式。
    # Python 只负责把已校验字段映射成 UI 状态，不重新做关键词判断。
    classification = str(question.get("classification") or "").strip().upper()
    if classification in _MODEL_QUESTION_CLASSIFICATIONS:
        answered_facts = str(question.get("answered_facts") or "").strip()[:600]
        unanswered_facts = str(question.get("unanswered_facts") or "").strip()[:600]
        reason = str(question.get("classification_reason")
                     or question.get("reason") or "").strip()[:600]
        ac_ref = str(question.get("ac_ref") or "").strip()
        ac_text = str(question.get("ac_text") or "").strip()
        marker_match = re.search(r"(\d{1,3})", ac_ref)
        ac_marker = marker_match.group(1) if marker_match else ""
        result = {"answer": "", "ac_marker": ac_marker, "ac_text": ac_text,
                  "answered_facts": answered_facts,
                  "unanswered_facts": unanswered_facts,
                  "classification": classification}
        if classification == "ANSWERED_BY_AC":
            result.update(status=QUESTION_ANSWERED_BY_AC,
                          reason=reason or "Requirement/AC 已明确回答该问题的核心事实。")
            return result
        if classification == "PARTIALLY_ANSWERED":
            result.update(
                status=QUESTION_PARTIAL,
                reason=("已回答：" + (answered_facts or "（未说明）")
                        + "；尚未回答：" + (unanswered_facts or "（未说明）")
                        + ("；" + reason if reason else "")))
            return result
        if classification == "OPTIONAL_RISK_SUGGESTION":
            result.update(status=QUESTION_OPTIONAL,
                          reason=reason or "现有 Requirement/AC 已可生成客观测试，"
                                           "该问题仅为可选风险/实现细节建议。")
            return result
        if classification == "DEFERRED":
            result.update(status=QUESTION_DEFERRED,
                          reason=reason or "语义分类未能可靠判断，保留为未验证状态。")
            return result
        result.update(status=QUESTION_PENDING,
                      reason=(reason or "缺少形成客观预期结果所需的重要业务事实。"))
        if unanswered_facts:
            result["reason"] = ("缺少：" + unanswered_facts
                                + ("；" + result["reason"] if reason else ""))
        return result

    acs = ac_index.get(rid) or []
    compact_quote = _compact(quote)
    matched_ac = None
    for ac in acs:
        compact_ac = _compact(ac["text"])
        if compact_quote and (compact_quote == compact_ac
                              or compact_quote in compact_ac
                              or compact_ac in compact_quote):
            matched_ac = ac
            break
    if matched_ac is not None:
        if _OPTIONAL_TOPIC.search(gap_type):
            return {
                "status": QUESTION_OPTIONAL,
                "reason": ("AC 原文已给出核心结论；问题问的是呈现/队列等展示细节，"
                           "不影响可测结论，按可选建议处理。"),
                "answer": "", "ac_marker": matched_ac["marker"],
                "ac_text": matched_ac["text"],
            }
        if _NUMERIC_DETAIL.search(text):
            return {
                "status": QUESTION_PENDING,
                "reason": "AC 只给出结论，未给出具体数值/时限，仍需业务确认。",
                "answer": "", "ac_marker": matched_ac["marker"],
                "ac_text": matched_ac["text"],
            }
        # Only the gap's core subject (from gap_type) must be answered by the
        # AC. Extra wording in the question ("通过什么渠道") is presentation
        # detail and must not turn an answered outcome into a blocking gap.
        concepts = [(cjk, words) for cjk, words in _CONCEPT_AC_WORDS
                    if cjk in gap_type]
        if not concepts:
            concepts = [(cjk, words) for cjk, words in _CONCEPT_AC_WORDS
                        if cjk in (gap_type + text)]
        ac_text_casefold = matched_ac["text"].casefold()
        covered = [any(word in ac_text_casefold for word in words)
                   for _, words in concepts]
        if concepts and all(covered):
            return {
                "status": QUESTION_ANSWERED_BY_AC,
                "reason": ("问题可直接由 AC 原文回答（AC 已写明同一业务结果），"
                           "不再重复向用户索要。"),
                "answer": "", "ac_marker": matched_ac["marker"],
                "ac_text": matched_ac["text"],
            }
    return {"status": QUESTION_PENDING,
            "reason": "原文/AC/已批准澄清均未回答该问题，需要业务确认。",
            "answer": "", "ac_marker": "", "ac_text": ""}


def classify_questions(questions, *, requirements, approved_answers,
                       decision="answered") -> dict:
    """Classify every question and surface answers outside the current list."""
    answers_index = _answers_index(approved_answers)
    ac_index = _ac_index(requirements)
    default_status = QUESTION_SKIPPED if str(decision) == "skipped" else ""
    classified = []
    for question in questions or []:
        if not isinstance(question, dict):
            continue
        result = classify_question(question, answers_index=answers_index,
                                   ac_index=ac_index, default_status=default_status)
        entry = dict(question)
        entry.update(result)
        entry["question_id"] = str(question.get("gap_id")
                                   or question.get("question_id") or "")
        classified.append(entry)
    matched_identities = {_compact(item.get("question"))
                          for item in questions or [] if isinstance(item, dict)}
    matched_identities |= {_compact(item.get("source_quote"))
                           for item in questions or [] if isinstance(item, dict)}
    matched_identities.discard("")
    supplements = []
    seen_supplements = set()
    source = approved_answers if isinstance(approved_answers, dict) else {}
    by_requirement = source.get("by_requirement")
    if not isinstance(by_requirement, dict):
        by_requirement = {}
    for requirement_id, answers in by_requirement.items():
        for answer in answers or []:
            if not isinstance(answer, dict):
                continue
            text = str(answer.get("answer") or "").strip()
            if not text:
                continue
            if (_compact(answer.get("question")) in matched_identities
                    or _compact(answer.get("source_quote")) in matched_identities):
                continue
            key = (str(requirement_id or ""), _compact(answer.get("question")), text)
            if key in seen_supplements:
                continue
            seen_supplements.add(key)
            supplements.append({
                "requirement_id": str(requirement_id or ""),
                "question": str(answer.get("question") or ""),
                "answer": text,
                "source_quote": str(answer.get("source_quote") or ""),
                "status": QUESTION_SUPPLEMENT,
            })
    counts = {}
    for status in (QUESTION_ANSWERED, QUESTION_SKIPPED, QUESTION_PENDING,
                   QUESTION_ANSWERED_BY_AC, QUESTION_OPTIONAL,
                   QUESTION_PARTIAL, QUESTION_DEFERRED):
        counts[status] = sum(1 for item in classified if item["status"] == status)
    counts[QUESTION_SUPPLEMENT] = len(supplements)
    return {"questions": classified, "supplements": supplements, "counts": counts}


# ---------------------------------------------------------------------------
# Semantic validation of human answers (one batch call, Python-enforced gate)
# ---------------------------------------------------------------------------

_ANSWER_VALIDATION_RULES = (
    "你是银行 UAT 需求澄清审核器。用户对生成前的问题给出了回答。"
    "你的唯一任务：判断回答是否真的提供了与当前问题直接相关的业务事实，"
    "并判断它是否足以解决该问题。不要改写回答，不要替用户补答案，"
    "不要因为需求里没写就编造银行规则。\n"
    "分类只能取以下四个值之一：\n"
    "- ANSWERED_VALID：回答给出了与问题直接相关的具体业务事实"
    "（例如字段、判定条件、时限、状态、渠道、金额规则等），足以消除该疑问；中英文均可。\n"
    "- ANSWER_INSUFFICIENT：与问题相关，但缺少关键事实、过于笼统或自相矛盾，"
    "仍无法形成可测试结论。\n"
    "- ANSWER_IRRELEVANT：答非所问、闲聊、辱骂、情绪表达、无业务含义、只是重复问题，"
    "或与当前 Requirement / 问题主题无关。"
    "如果回答没有提供任何与该问题主题相关的业务事实，必须判 ANSWER_IRRELEVANT，"
    "不要判 ANSWER_INSUFFICIENT；INSUFFICIENT 只用于“确实在谈该业务主题但信息不够”的回答。\n"
    "- DEFERRED：信息不足或你无法可靠判断。\n"
    "判定只看语义相关性与是否解决问题：不得因为回答长、语气礼貌、"
    "或包含问题里的词就判 ANSWERED_VALID；也不得依赖固定关键词或长度阈值。\n"
    "reason 用与回答相同的语言；同时返回 reason_zh（中文）和 reason_en（英文），"
    "两者必须表达同一个判定依据，不得增加或改变业务判断；无法可靠翻译时留空字符串。\n"
    "每个 question_id 返回一条；只返回 JSON。"
)


def _requirement_context(requirement) -> tuple[str, list[str]]:
    requirement = requirement if isinstance(requirement, dict) else {}
    text = str(requirement.get("description") or "").strip()
    acs = requirement.get("acceptance_criteria") or []
    if not isinstance(acs, list):
        acs = []
    return text[:1600], [str(ac).strip()[:500] for ac in acs if str(ac).strip()][:10]


def build_answer_validation_items(questions, requirements) -> list[dict]:
    """One item per non-empty human answer, with enough requirement context."""
    by_id = {}
    for requirement in requirements or []:
        if isinstance(requirement, dict):
            rid = str(requirement.get("requirement_id") or "").strip()
            if rid:
                by_id[rid] = requirement
    items = []
    for index, question in enumerate(questions or []):
        if not isinstance(question, dict):
            continue
        answer = str(question.get("answer") or "").strip()
        if not answer:
            continue
        rid = str(question.get("requirement_id") or "").strip()
        text, acs = _requirement_context(by_id.get(rid, {}))
        items.append({
            "question_id": str(question.get("gap_id")
                               or question.get("question_id")
                               or f"__question_{index}"),
            "requirement_id": rid,
            "requirement_text": text,
            "acceptance_criteria": acs,
            "question": str(question.get("question") or "").strip(),
            "source_quote": str(question.get("source_quote") or "").strip(),
            "answer": answer[:3000],
            # Trace the authority of the answer: a mandatory blocking gap vs a
            # user-selected optional risk suggestion. Both still need the same
            # semantic validation before they can reach generation.
            "origin": str(question.get("origin") or "MANDATORY_GAP"),
            "gap_kind": str(question.get("gap_kind") or "").strip().upper(),
            "target_formal_ac_id": str(
                question.get("target_formal_ac_id") or "").strip(),
        })
    return items


def _validation_result(items, status, *, model_error="", reason="",
                       reason_en="") -> dict:
    rows = []
    reason_zh = reason or "未完成业务相关性校验，不得作为正式业务事实。"
    reason_en = reason_en or "Semantic validation did not complete; this answer is not a formal business fact."
    for item in items:
        rows.append({
            "question_id": item["question_id"],
            "requirement_id": item["requirement_id"],
            "question": item["question"],
            "answer": item["answer"],
            "source_quote": item.get("source_quote", ""),
            "status": DEFERRED,
            "reason": reason_zh,
            "reason_zh": reason_zh,
            "reason_en": reason_en,
            "business_fact": "",
        })
    counts = {name: 0 for name in ANSWER_STATUSES}
    counts[DEFERRED] = len(rows)
    return {
        "schema_version": ANSWER_VALIDATION_SCHEMA_VERSION,
        "status": status,
        "model_error": str(model_error or "")[:300],
        "items": rows,
        "counts": counts,
    }


def validate_answers(questions, requirements, *, client=None) -> dict:
    """Validate all submitted answers in ONE model call; never trust structure.

    ``questions`` carries ``gap_id/question/answer/requirement_id``.
    Returns a dict with overall status + one row per answered question.  Any
    missing/invalid model result becomes DEFERRED, never ANSWERED_VALID.
    """
    items = build_answer_validation_items(questions, requirements)
    if not items:
        return {
            "schema_version": ANSWER_VALIDATION_SCHEMA_VERSION,
            "status": "COMPLETED", "model_error": "", "items": [],
            "counts": {name: 0 for name in ANSWER_STATUSES},
        }
    if client is None:
        return _validation_result(
            items, "UNAVAILABLE",
            reason="语义校验模型不可用，回答已保留为待确认，未进入正式需求。",
            reason_en="The semantic validation model is unavailable; the answer is kept for review and was not added to the formal requirements.")
    prompt = (
        _ANSWER_VALIDATION_RULES
        + "\n\n待审核回答（JSON）：\n"
        + json.dumps(items, ensure_ascii=False)
    )
    try:
        payload = client.generate_structured(prompt, ANSWER_VALIDATION_SCHEMA)
    except Exception as exc:  # noqa: BLE001 - degrade, never auto-approve
        return _validation_result(
            items, "UNAVAILABLE",
            model_error=f"{type(exc).__name__}: {exc}",
            reason="语义校验调用失败，回答已保留为待确认，未进入正式需求。",
            reason_en="Semantic validation failed; the answer is kept for review and was not added to the formal requirements.")
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        return _validation_result(
            items, "INVALID_STRUCTURE",
            reason="语义校验返回结构无效，回答已保留为待确认，未进入正式需求。",
            reason_en="Semantic validation returned an invalid structure; the answer is kept for review and was not added to the formal requirements.")
    rows_by_id = {}
    duplicates = set()
    usable = 0
    for row in payload.get("results") or []:
        if not isinstance(row, dict):
            continue
        qid = str(row.get("question_id") or "").strip()
        status = str(row.get("status") or "").strip().upper()
        reason = str(row.get("reason") or "").strip()[:300]
        reason_zh = str(row.get("reason_zh") or "").strip()[:300]
        reason_en = str(row.get("reason_en") or "").strip()[:300]
        fact = str(row.get("business_fact") or "").strip()[:600]
        if not qid or status not in ANSWER_STATUSES or not reason:
            continue
        if status == SKIPPED:       # only the user may skip; the model may not.
            status = DEFERRED
        if qid in rows_by_id:
            duplicates.add(qid)
            continue
        rows_by_id[qid] = {"status": status, "reason": reason,
                           "reason_zh": reason_zh, "reason_en": reason_en,
                           "business_fact": fact}
        usable += 1
    if usable == 0:
        return _validation_result(
            items, "INVALID_STRUCTURE",
            reason="语义校验没有返回任何可用判断，回答已保留为待确认。",
            reason_en="Semantic validation returned no usable decision; the answer is kept for review.")
    results = []
    counts = {name: 0 for name in ANSWER_STATUSES}
    for item in items:
        found = rows_by_id.get(item["question_id"])
        if item["question_id"] in duplicates or found is None:
            status = DEFERRED
            reason = "模型未给出该回答的有效判断，保留待确认。"
            reason_zh = reason
            reason_en = "The model did not return a usable decision for this answer; it remains pending review."
            fact = ""
        else:
            status = found["status"]
            reason = found["reason"]
            reason_zh = found.get("reason_zh") or ""
            reason_en = found.get("reason_en") or ""
            fact = found["business_fact"]
        counts[status] += 1
        results.append({
            "question_id": item["question_id"],
            "requirement_id": item["requirement_id"],
            "question": item["question"],
            "answer": item["answer"],
            "source_quote": item.get("source_quote", ""),
            "origin": str(item.get("origin") or "MANDATORY_GAP"),
            "gap_kind": str(item.get("gap_kind") or ""),
            "target_formal_ac_id": str(
                item.get("target_formal_ac_id") or ""),
            "status": status,
            "reason": reason,
            "reason_zh": reason_zh,
            "reason_en": reason_en,
            "business_fact": fact,
        })
    return {
        "schema_version": ANSWER_VALIDATION_SCHEMA_VERSION,
        "status": "COMPLETED",
        "model_error": "",
        "items": results,
        "counts": counts,
    }


def _formal_ac_index(requirements) -> dict:
    """(requirement_id, normalized AC text) -> Formal AC ID."""
    index = {}
    for req in (requirements or []):
        if not isinstance(req, dict):
            continue
        rid = str(req.get("requirement_id") or "")
        for position, ac in enumerate(
                req.get("acceptance_criteria") or [], start=1):
            text = re.sub(r"^\s*\d+[\.\)]\s*", "", str(ac or "")).strip()
            if rid and text:
                index.setdefault((rid, text.casefold()),
                                 f"{rid}::AC:{position}")
    return index


def build_validated_clarification_payload(validation, *, input_sha256,
                                          input_file_name, backend, model,
                                          user_confirmed=True,
                                          requirements=None,
                                          run_id="") -> dict:
    """Apply ONLY ANSWERED_VALID rows; keep every answer in the audit list."""
    validation = validation if isinstance(validation, dict) else {}
    items = [item for item in (validation.get("items") or [])
             if isinstance(item, dict)]
    by_requirement = {}
    audit = []
    validated_at = _iso(_now())
    formal_ac_index = _formal_ac_index(requirements)
    for item in items:
        status = str(item.get("status") or DEFERRED).upper()
        if status not in ANSWER_STATUSES:
            status = DEFERRED
        applied = status == ANSWERED_VALID
        _rid = str(item.get("requirement_id") or "")
        _quote_key = re.sub(
            r"^\s*\d+[\.\)]\s*",
            "", str(item.get("source_quote") or "")).strip().casefold()
        _formal_ac_id = formal_ac_index.get((_rid, _quote_key), "")
        _gap_kind = str(item.get("gap_kind") or "").strip().upper()
        if _gap_kind == "MISSING_AC":
            _action, _target = "ADD_NEW_AC", ""
        elif _gap_kind == "INCOMPLETE_EXISTING_AC":
            _action, _target = "SUPPLEMENT_EXISTING_AC", _formal_ac_id
            if applied and not _target:
                applied = False
        elif _gap_kind == "NO_GAP":
            _action, _target = "", ""
            applied = False
        elif _gap_kind:
            _action, _target = "", ""
            applied = False
        else:
            _action, _target = "SUPPLEMENT_EXISTING_AC", _formal_ac_id
        entry = {
            "requirement_id": _rid,
            "question_id": str(item.get("question_id") or ""),
            "formal_ac_id": _formal_ac_id,
            "ac_link_status": ("AC_LINKED" if _formal_ac_id
                               else "AC_LINK_UNRESOLVED"),
            "clarification_action": _action,
            "target_formal_ac_id": _target,
            "question": str(item.get("question") or ""),
            "answer": str(item.get("answer") or ""),
            "source_quote": str(item.get("source_quote") or ""),
            "origin": str(item.get("origin") or "MANDATORY_GAP"),
            "status": status,
            "reason": str(item.get("reason") or "")[:300],
            "reason_zh": str(item.get("reason_zh") or "")[:300],
            "reason_en": str(item.get("reason_en") or "")[:300],
            "approved": applied,
            "applied": applied,
            # Only a user-submitted, dual-validated answer is authoritative.
            # Everything else stays an AI suggestion with no registry authority.
            "authority": ("VALIDATED_HUMAN_SUPPLEMENT" if applied
                          else "SUGGESTION_ONLY"),
            "validation": {
                "schema_version": ANSWER_VALIDATION_SCHEMA_VERSION,
                "status": status,
                "reason": str(item.get("reason") or "")[:300],
                "model": str(model or ""),
                "backend": str(backend or ""),
                "validated_at": validated_at,
            },
        }
        audit.append(entry)
        if not applied:
            continue
        by_requirement.setdefault(entry["requirement_id"], []).append({
            "question_id": str(item.get("question_id") or ""),
            "question": entry["question"],
            "answer": entry["answer"],
            "source_quote": entry["source_quote"],
            "origin": entry["origin"],
            "approved": True,
            "authority": "VALIDATED_HUMAN_SUPPLEMENT",
            "formal_ac_id": entry.get("formal_ac_id", ""),
            "ac_link_status": entry.get("ac_link_status",
                                        "AC_LINK_UNRESOLVED"),
            "clarification_action": entry.get("clarification_action",
                                              "SUPPLEMENT_EXISTING_AC"),
            "target_formal_ac_id": entry.get("target_formal_ac_id", ""),
            "validation": dict(entry["validation"],
                               business_fact=str(item.get("business_fact") or "")[:600]),
        })
    validation_counts = {name: 0 for name in ANSWER_STATUSES}
    for item in items:
        status = str(item.get("status") or DEFERRED).upper()
        validation_counts[status if status in ANSWER_STATUSES else DEFERRED] += 1
    return {
        "authority": "HUMAN_APPROVED_CLARIFICATION",
        "source_requirement_modified": False,
        "user_confirmed": bool(user_confirmed),
        # File-level approval is true only when at least one answer passed the
        # semantic gate; it is never evidence that the user's click validated it.
        "approved": bool(by_requirement),
        "input_sha256": str(input_sha256 or ""),
        "run_id": str(run_id or "").strip(),
        "input_file_name": str(input_file_name or ""),
        "requirement_ids": sorted(by_requirement),
        "created_at": validated_at,
        "by_requirement": by_requirement,
        "answers_audit": audit,
        "validation": {
            "schema_version": ANSWER_VALIDATION_SCHEMA_VERSION,
            "status": str(validation.get("status") or "UNAVAILABLE"),
            "model_error": str(validation.get("model_error") or "")[:300],
            "backend": str(backend or ""),
            "model": str(model or ""),
            "validated_at": validated_at,
            "counts": validation_counts,
        },
    }


