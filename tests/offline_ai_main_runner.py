# -*- coding: utf-8 -*-
"""Offline launcher for the real ai_main.py pipeline.

This process installs a hard network guard and a schema-aware fake LLM, then
executes the real production script via runpy.  It is intentionally a launcher,
not a second pipeline.
"""
from __future__ import annotations

import os
import json
import shutil
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent / "concurrency_harness"))
from barrier import record_test_request, test_request_barrier  # noqa: E402

# A hard network guard: any real socket connection fails the offline run.
def _blocked(*args, **kwargs):
    raise RuntimeError("OFFLINE_NETWORK_BLOCKED")


socket.socket.connect = _blocked
socket.create_connection = _blocked

# Test-only fault injection: force a Generation success-checkpoint write to
# fail for one batch id (used by the checkpoint-failure integration test).
_FAIL_CHECKPOINT_BATCH = os.getenv("UAT_TEST_FAIL_CHECKPOINT_BATCH", "").strip()
if _FAIL_CHECKPOINT_BATCH:
    _real_path_open = Path.open

    def _checkpoint_failing_open(self, *args, **kwargs):
        if (self.name == _FAIL_CHECKPOINT_BATCH + "_success.json"
                and self.parent.name == "generation_batches"):
            raise OSError(
                "injected generation success checkpoint write failure")
        return _real_path_open(self, *args, **kwargs)

    Path.open = _checkpoint_failing_open

_FAIL_GOVERNED_ROUND = os.getenv(
    "UAT_TEST_FAIL_GOVERNED_ROUND", "").strip()
if _FAIL_GOVERNED_ROUND:
    import bank_uat.governed_repair as _governed_repair
    _real_write_round_record = _governed_repair.write_round_record

    def _failing_write_round_record(run_dir, run_id, round_number, record):
        if str(round_number) == _FAIL_GOVERNED_ROUND:
            raise RuntimeError(
                "CHECKPOINT_WRITE_FAILED: injected governed repair round "
                + str(round_number))
        return _real_write_round_record(run_dir, run_id, round_number, record)

    _governed_repair.write_round_record = _failing_write_round_record

from src.llm import client_factory  # noqa: E402


class _FakeResponse:
    def __init__(self, content, tool_calls=None, finish_reason="stop"):
        self.model = "deepseek-v4.1-flash"
        self.usage = type("Usage", (), {
            "prompt_tokens": 1, "completion_tokens": 1})()
        self.choices = [type("Choice", (), {
            "finish_reason": finish_reason,
            "message": type("Message", (), {
                "content": content, "tool_calls": tool_calls,
                "reasoning_content": None})(),
        })()]


class _FakeToolCall:
    def __init__(self, name, arguments):
        self.id = "call_offline_1"
        self.type = "function"
        self.function = type("Function", (), {
            "name": name, "arguments": arguments})()


class _FakeOpenAI:
    calls = []
    react_calls = 0

    def __init__(self, **kwargs):
        self.chat = type("Chat", (), {
            "completions": type("Completions", (), {
                "create": self._create})()})()

    def _create(self, **params):
        type(self).calls.append(1)
        _stop_after = int(os.environ.get("UAT_TEST_GRACEFUL_AFTER_CALLS", "0") or 0)
        if _stop_after and len(type(self).calls) == _stop_after:
            _marker = os.environ.get("UAT_TASK_GRACEFUL_STOP_FILE", "").strip()
            if _marker:
                Path(_marker).write_text(
                    '{"run_id":"offline","mode":"graceful"}', encoding="utf-8")
        messages = params.get("messages") or []
        prompt = "\n".join(str(m.get("content") or "")
                           for m in messages if isinstance(m, dict))
        marker = "REQUIRED_OUTPUT_JSON_SCHEMA=\n"
        schema = {}
        if marker in prompt:
            raw = prompt.split(marker, 1)[1]
            try:
                schema, _ = json.JSONDecoder().raw_decode(raw)
            except ValueError:
                schema = {}
        _log = os.environ.get("UAT_OFFLINE_PROMPT_LOG", "").strip()
        if _log:
            try:
                with open(_log, "a", encoding="utf-8") as _fh:
                    import hashlib as _hl
                    _h = _hl.sha256(prompt.encode("utf-8")).hexdigest()[:16]
                    _fh.write("SHA16=" + _h + "\n" + prompt
                             + "\n<<<END_PROMPT>>>\n")
            except OSError:
                pass
        data = FakeLLM().generate_structured(prompt, schema)
        # The real DirectAPIClient validates the raw JSON against the UAT
        # schema, so the fake response must satisfy every required property.
        if isinstance(data, dict) and isinstance(schema, dict):
            _req_schema = (((schema.get("properties") or {}).get("requirements")
                            or {}).get("items") or {})
            _required = _req_schema.get("required") or []
            _props = _req_schema.get("properties") or {}
            _allow_extra = _req_schema.get("additionalProperties", True)
            for _req in (data.get("requirements") or []):
                if not isinstance(_req, dict):
                    continue
                if not _allow_extra and _props:
                    for _k in list(_req):
                        if _k not in _props:
                            _req.pop(_k, None)
                for _key in _required:
                    if _req.get(_key) not in (None, "", [], {}):
                        continue
                    _type = str((_props.get(_key) or {}).get("type") or "string")
                    _req[_key] = {"array": [], "object": {},
                                  "integer": 0, "number": 0,
                                  "boolean": False}.get(_type, "")
        if "evidence-first banking UAT risk planner" in prompt:
            type(self).react_calls += 1
            _stage = os.environ.get(
                "UAT_TEST_GRACEFUL_ON_STAGE", "").strip().lower()
            if _stage == "react":
                _target_round = os.environ.get(
                    "UAT_TEST_GRACEFUL_REACT_ROUND", "").strip()
                _round_marker = (
                    f'"round": {_target_round}' if _target_round else "")
                if not _target_round or _round_marker in prompt:
                    _marker = os.environ.get(
                        "UAT_TASK_GRACEFUL_STOP_FILE", "").strip()
                    if _marker and not Path(_marker).exists():
                        Path(_marker).write_text(
                            '{"run_id":"offline","mode":"graceful",'
                            '"stage":"react"}', encoding="utf-8")
            has_tool_result = any(
                isinstance(item, dict) and item.get("role") == "tool"
                for item in messages)
            if not has_tool_result:
                import re as _re
                _target = _re.search(
                    r'"requirement_id"\s*:\s*"(REQ-\d+)"', prompt)
                _requirement_id = (_target.group(1) if _target else "REQ-001")
                call = _FakeToolCall(
                    "read_requirement",
                    json.dumps({"requirement_id": _requirement_id}))
                return _FakeResponse("", [call], "tool_calls")
            return _FakeResponse(
                "Evidence reviewed from the uploaded requirement.")
        return _FakeResponse(json.dumps(data, ensure_ascii=False))

    def close(self):
        return None


class FakeLLM:
    timeout = 1
    review_calls = 0
    repair_calls = 0

    def generate_structured(self, prompt, schema):
        props = (schema or {}).get("properties") or {}
        required = (schema or {}).get("required") or []
        test_request_barrier("llm")
        record_test_request(event="request_start", prompt_chars=len(str(prompt)),
                            schema_keys=sorted(props))
        _stage = os.environ.get("UAT_TEST_GRACEFUL_ON_STAGE", "").strip().lower()
        if _stage == "generator" and "test_cases" in props:
            _marker = os.environ.get("UAT_TASK_GRACEFUL_STOP_FILE", "").strip()
            if _marker and not Path(_marker).exists():
                Path(_marker).write_text(
                    '{"run_id":"offline","mode":"graceful","stage":"generator"}',
                    encoding="utf-8")
        if _stage == "enhancement" and "requirements" in props:
            _marker = os.environ.get("UAT_TASK_GRACEFUL_STOP_FILE", "").strip()
            if _marker and not Path(_marker).exists():
                Path(_marker).write_text(
                    '{"run_id":"offline","mode":"graceful","stage":"enhancement"}',
                    encoding="utf-8")
        if _stage == "react" and "evidence-first banking UAT risk planner" in prompt:
            _target_round = os.environ.get(
                "UAT_TEST_GRACEFUL_REACT_ROUND", "").strip()
            _round_marker = f'"round": {_target_round}' if _target_round else ""
            if not _target_round or _round_marker in prompt:
                _marker = os.environ.get("UAT_TASK_GRACEFUL_STOP_FILE", "").strip()
                if _marker and not Path(_marker).exists():
                    Path(_marker).write_text(
                        '{"run_id":"offline","mode":"graceful","stage":"react"}',
                        encoding="utf-8")
        if _stage == "repair" and "repaired_test_cases" in props:
            _target_variant = os.environ.get(
                "UAT_TEST_GRACEFUL_REPAIR_VARIANT", "").strip()
            _variant = FakeLLM.repair_calls + 1
            if not _target_variant or str(_variant) == _target_variant:
                _marker = os.environ.get("UAT_TASK_GRACEFUL_STOP_FILE", "").strip()
                if _marker and not Path(_marker).exists():
                    Path(_marker).write_text(
                        '{"run_id":"offline","mode":"graceful","stage":"repair"}',
                        encoding="utf-8")
        if "requirements" in props:
            # Test-only: a captured REAL Enhanced snapshot can stand in for the
            # AI enhancement call, so the production Guard/Generator run on the
            # exact historical failure shape.
            fixture_path = (
                os.environ.get("UAT_OFFLINE_ENHANCED_FIXTURE", "")
                or os.environ.get("UAT_OFFLINE_BASE_FIXTURE", ""))
            if fixture_path:
                import json as _json
                try:
                    fixture = _json.loads(Path(fixture_path).read_text(
                        encoding="utf-8"))
                    allowed = (((props.get("requirements") or {}).get(
                        "items") or {}).get("properties") or {})
                    mapped = []
                    for item in fixture.get("requirements") or []:
                        row = {}
                        for key in allowed:
                            if key in ("source_id", "requirement_id", "id"):
                                row[key] = item.get("requirement_id")
                            elif key == "acceptance_criteria":
                                row[key] = item.get("acceptance_criteria") or []
                            elif key in item:
                                row[key] = item.get(key)
                        mapped.append(row)
                    return {"requirements": mapped}
                except (OSError, ValueError):
                    return {"requirements": []}
            return {"requirements": [{
                "requirement_id": "R1",
                "title": "Valid request acceptance",
                "description": "The system accepts a valid request.",
                "acceptance_criteria": [
                    "1. Given a valid request, when submitted, then accepted."],
                "business_rules": [],
                "source": "offline fixture",
            }]}
        if "repaired_test_cases" in props:
            import re as _re
            FakeLLM.repair_calls += 1
            repair_variant = FakeLLM.repair_calls
            marker = "# 本 Batch 待修复 Test Cases + Reviewer Issues"
            repaired = []
            items = []
            try:
                cursor = 0
                decoder = json.JSONDecoder()
                while True:
                    idx = str(prompt).find('"test_case"', cursor)
                    if idx < 0:
                        break
                    # The outer Repair item starts before the nested
                    # "test_case" key, so decode the whole item to obtain the
                    # Python-issued repair_authorization as well.
                    start = str(prompt).rfind("{", 0, idx)
                    if start < 0:
                        break
                    obj, end = decoder.raw_decode(str(prompt)[start:])
                    items.append({
                        "test_case": obj.get("test_case", obj),
                        "repair_authorization": obj.get(
                            "repair_authorization") or {},
                    })
                    cursor = start + end
            except (ValueError, TypeError):
                items = []
            for entry in items if isinstance(items, list) else []:
                tc = (entry or {}).get("test_case") or {}
                if not isinstance(tc, dict):
                    continue
                auth = (entry or {}).get("repair_authorization") or {}
                allowed = auth.get("allowed_fields")
                allowed = [str(item) for item in allowed] if isinstance(
                    allowed, list) else []

                def _can(field):
                    return not allowed or field in allowed

                controller_repair = bool(
                    len(items) == 1
                    and any(
                        "submit invalid request" in str(step).lower()
                        for step in (tc.get("test_steps") or [])))
                is_extra = repair_variant > 2 or controller_repair
                test_data = dict(tc.get("test_data") or {})
                test_steps = list(tc.get("test_steps") or [])
                scenario = str(tc.get("scenario") or "")
                expected_result = str(tc.get("expected_result") or "")
                if is_extra:
                    test_steps = [
                        ("open the request entry page"
                         if controller_repair else
                         f"open the repaired request entry page #{repair_variant}"),
                        "enter the valid request identifier",
                        "submit the request with all required fields",
                        "confirm the success message",
                        "verify the request status is accepted",
                    ] if _can("test_steps") else test_steps
                else:
                    if _can("test_data"):
                        test_data["offline_repair"] = "normalized"
                    if _can("test_steps"):
                        test_steps = [
                            f"open the repaired request entry page #{repair_variant}",
                            *test_steps[1:]]
                    if _can("scenario"):
                        scenario = (
                            f"repaired scenario #{repair_variant}: {scenario}")
                    if (_can("expected_result") and _can("test_data")
                            and "offline_repair" not in test_data):
                        expected_result = expected_result + " [offline repaired]"
                if ((os.environ.get("UAT_OFFLINE_REPAIR_INVALID") == "1"
                        or str(tc.get("test_case_id") or "")
                        == os.environ.get(
                            "UAT_OFFLINE_REPAIR_INVALID_CASE", "")
                        or str(repair_variant) == os.environ.get(
                            "UAT_OFFLINE_REPAIR_INVALID_VARIANT", ""))):
                    # Test-only: a repaired candidate that fails the Python
                    # Validator on the selected round/variant.
                    test_steps = [f"invalid offline repair step {repair_variant}"]
                if os.environ.get("UAT_OFFLINE_REPAIR_OVERSCOPE") == "1":
                    # Test-only: the model changes an unauthorized field;
                    # Python must reject the whole candidate.
                    scenario = "unauthorized overscope scenario change"
                repaired.append({
                    "test_case_id": str(tc.get("test_case_id") or ""),
                    "repair_status": "repaired",
                    "requirement_id": str(tc.get("requirement_id") or ""),
                    "scenario": scenario,
                    "preconditions": list(tc.get("preconditions") or []),
                    "test_data": test_data,
                    "test_steps": test_steps,
                    "expected_result": expected_result,
                    "test_type": str(tc.get("test_type") or "Positive"),
                    "priority": str(tc.get("priority") or "High"),
                    "ac_ref": str(tc.get("ac_ref") or ""),
                    "ac_reason": str(tc.get("ac_reason") or ""),
                    "ac_intent_changed": False,
                })
            if not repaired:
                import json as _json
                acs_by_req = {}
                try:
                    fixture = _json.loads(Path(
                        os.environ.get("UAT_OFFLINE_BASE_FIXTURE", "")
                    ).read_text(encoding="utf-8"))
                    acs_by_req = {
                        str(item.get("requirement_id")): list(
                            item.get("acceptance_criteria") or [])
                        for item in fixture.get("requirements") or []}
                except (OSError, ValueError):
                    acs_by_req = {}
                pairs = list(dict.fromkeys(_re.findall(
                    r'"test_case_id"\s*:\s*"([^"]+)"[\s\S]*?'
                    r'"requirement_id"\s*:\s*"([^"]+)"', str(prompt))))
                repaired = [{
                    "test_case_id": test_case_id,
                    "repair_status": "repaired",
                    "requirement_id": requirement_id,
                    "scenario": "formal AC scenario",
                    "preconditions": ["active account"],
                    "test_data": {"id": "1"},
                    "test_steps": [
                        "open the repaired request entry page "
                        f"#{repair_variant}",
                        "enter the valid request identifier",
                        "submit the request with all required fields",
                        "confirm the success message",
                        "verify the request status is accepted"],
                    "expected_result": (
                        (acs_by_req.get(requirement_id) or [
                            "1. Given a valid request, when submitted, then accepted."
                        ])[0]),
                    "test_type": "Positive", "priority": "High",
                    "ac_ref": "原文第01条", "ac_reason": "AC1",
                    "ac_intent_changed": True,
                } for test_case_id, requirement_id in pairs]
            return {"repaired_test_cases": repaired}
        if "test_cases" in props:
            fixture_path = os.environ.get("UAT_OFFLINE_BASE_FIXTURE", "")
            formal = {}
            if fixture_path:
                import json as _json
                try:
                    fixture = _json.loads(Path(fixture_path).read_text(
                        encoding="utf-8"))
                    formal = {
                        str(item.get("requirement_id")): list(
                            item.get("acceptance_criteria") or [])
                        for item in fixture.get("requirements") or []}
                except (OSError, ValueError):
                    formal = {}
            ids = (((props.get("test_cases") or {}).get("items") or {})
                   .get("properties", {}).get("requirement_id", {})
                   .get("enum") or [])
            if not ids:
                import re as _re
                match = _re.search(
                    r"TARGET_REQUIREMENT_IDS=(\[[^\]]*\])", str(prompt))
                if match:
                    try:
                        ids = list(__import__("json").loads(
                            match.group(1)))
                    except ValueError:
                        ids = []
            ids = [str(item) for item in ids] or ["R1"]
            cases = []
            case_ordinal = 0
            for requirement_id in ids:
                acs = formal.get(requirement_id) or [
                    "1. Given a valid request, when submitted, then accepted."]
                for ac_index, ac_text in enumerate(acs, start=1):
                    case_ordinal += 1
                    bad = os.environ.get(
                        "UAT_OFFLINE_BAD_MAPPING") == "1"
                    wrong_content = os.environ.get(
                        "UAT_OFFLINE_WRONG_CONTENT") == "1"
                    invalid_generation = (
                        os.environ.get(
                            "UAT_OFFLINE_GENERATOR_INVALID") == "1"
                        or str(case_ordinal) == os.environ.get(
                            "UAT_OFFLINE_GENERATOR_INVALID_CASE", ""))
                    cases.append({
                        "requirement_id": requirement_id,
                        "scenario": (
                            f"AC{ac_index}: {ac_text[:120]}"),
                        "preconditions": [
                            "customer account is active",
                            "request payload contains required fields"],
                        "test_data": {
                            "request_id": requirement_id,
                            "customer_id": "CUST-001",
                            "value": "100.00"},
                        "test_steps": (
                            ["invalid initial generation step"]
                            if invalid_generation
                            else [
                                "open the request entry page",
                                "enter the valid request identifier",
                                "submit the request with all required fields",
                                "confirm the success message",
                                "verify the request status is accepted"]),
                        "expected_result": (
                            "unrelated response with no formal source quote"
                            if bad or wrong_content else
                            f"{ac_text} The system records the result and "
                            "returns the documented response."),
                        "test_type": "Positive",
                        "priority": "High",
                        "ac_ref": "原文第999条" if bad else f"原文第{ac_index}条",
                        "ac_reason": f"covers AC{ac_index}",
                    })
            return {
                "test_cases": cases,
                "requirement_gaps": [],
            }
        if "passed" in props:
            if os.environ.get("UAT_OFFLINE_REVIEW_FAIL") == "1":
                FakeLLM.review_calls += 1
                fail_until = int(os.environ.get(
                    "UAT_OFFLINE_REVIEW_FAIL_UNTIL", "999"))
                if FakeLLM.review_calls > fail_until:
                    return {
                        "passed": True,
                        "issues": [],
                        "uncovered_requirement_ids": [],
                        "summary": "offline reviewer pass after repair",
                        "case_semantics": [],
                    }
                import re as _re
                _batch_ids = []
                for _marker in (
                        "# 本批完整 Test Cases",
                        "本轮修改后的 Test Cases（完整内容）"):
                    _pos = str(prompt).find(_marker)
                    if _pos < 0:
                        continue
                    _arr_start = str(prompt).find("[", _pos)
                    if _arr_start < 0:
                        continue
                    try:
                        _arr, _ = json.JSONDecoder().raw_decode(
                            str(prompt)[_arr_start:])
                    except ValueError:
                        _arr = []
                    _batch_ids = [
                        str(item.get("test_case_id") or "")
                        for item in _arr if isinstance(item, dict)]
                    if _batch_ids:
                        break
                case_ids = list(dict.fromkeys(_batch_ids)) or list(
                    dict.fromkeys(_re.findall(r"AI-TC-\d+", str(prompt))))
                req_ids = list(dict.fromkeys(
                    _re.findall(r"REQ-\d+", str(prompt))))
                no_uncertainty = os.environ.get(
                    "UAT_OFFLINE_REVIEW_NO_UNCERTAINTY") == "1"
                bad_scope = os.environ.get(
                    "UAT_OFFLINE_REVIEW_BAD_SCOPE") == "1"
                human_required = os.environ.get(
                    "UAT_OFFLINE_REVIEW_HUMAN") == "1"
                human_rewrite = os.environ.get(
                    "UAT_OFFLINE_REVIEW_HUMAN_REWRITE") == "1"
                human_required = human_required or human_rewrite
                multi_issue = os.environ.get(
                    "UAT_OFFLINE_REVIEW_MULTI_ISSUE") == "1"
                all_issues = os.environ.get(
                    "UAT_OFFLINE_REVIEW_ALL") == "1"
                delete_duplicate = os.environ.get(
                    "UAT_OFFLINE_REVIEW_DELETE_DUPLICATE") == "1"
                delete_rewrite = os.environ.get(
                    "UAT_OFFLINE_REVIEW_DELETE_REWRITE") == "1"
                issue_case_ids = (
                    case_ids if all_issues
                    else case_ids[:2] if multi_issue
                    else case_ids[:1])
                issue_req_ids = (
                    [req_ids[min(index, len(req_ids) - 1)]
                     for index in range(len(issue_case_ids))]
                    if req_ids else [])
                issues = []
                case_req_pairs = dict(_re.findall(
                    r'"test_case_id"\s*:\s*"([^"]+)"[\s\S]{0,600}?'
                    r'"requirement_id"\s*:\s*"([^"]+)"', str(prompt)))
                for _index, _case_id in enumerate(
                        issue_case_ids or ["AI-TC-001"]):
                    _issue = {
                        "requirement_id": (
                            case_req_pairs.get(_case_id)
                            or (issue_req_ids[_index]
                                if _index < len(issue_req_ids)
                                else (req_ids[0] if req_ids else "R1"))),
                        "test_case_id": _case_id,
                        "issue_type": "Vague Test Design",
                        "description": "offline controlled reviewer failure",
                        "suggestion": "repair the steps",
                        "recommended_action": (
                            "manual_review"
                            if human_required and not human_rewrite
                            else "rewrite"),
                        "target_fields": (
                            ["not_a_case_schema_field"] if bad_scope
                            else ["test_steps"]),
                        "uncertainty_kind": (
                            "NONE" if no_uncertainty
                            else "FORMAL_CONSTRAINT_INTERPRETATION"),
                        "case_version": "",
                        "concrete_error": (
                            "offline controlled concrete step error"),
                        "ac_refs": [],
                        "evidence_refs": [],
                        "evidence_sources": [],
                        "missing_business_information": (
                            ["offline missing business fact"]
                            if human_required else []),
                        "requires_investigation": (not no_uncertainty),
                        "requires_human_confirmation": human_required,
                        "repair_basis": "",
                        "repair_direction": "repair the steps",
                    }
                    if (delete_duplicate or delete_rewrite) and _index == 0:
                        _issue.update({
                            "issue_type": "Duplicate Scenario",
                            "description": (
                                "offline controlled duplicate scenario"),
                            "suggestion": (
                                "Rewrite this duplicate to a distinct "
                                "source-supported objective."
                                if delete_rewrite
                                else "Delete this duplicate case."),
                            "recommended_action": "delete",
                            "target_fields": (
                                ["scenario", "expected_result"]
                                if delete_rewrite else []),
                            "requires_investigation": False,
                            "requires_human_confirmation": False,
                            "repair_basis": (
                                "same business outcome is covered elsewhere"),
                            "repair_direction": (
                                "rewrite to a distinct source-supported objective"
                                if delete_rewrite else ""),
                        })
                    issues.append(_issue)
                return {
                    "passed": False,
                    "issues": issues,
                    "uncovered_requirement_ids": [],
                    "summary": "offline reviewer fail",
                    "case_semantics": [],
                }
            return {
                "passed": True,
                "issues": [],
                "uncovered_requirement_ids": [],
                "summary": "offline reviewer pass",
                "case_semantics": [],
            }
        # Conservative generic object for other structured nodes.
        out = {}
        for key in required:
            value = props.get(key, {})
            typ = value.get("type") if isinstance(value, dict) else None
            out[key] = ([] if typ == "array" else {} if typ == "object"
                        else "" if typ == "string" else 0)
        return out


def fake_create_llm_client(*args, **kwargs):
    return FakeLLM()


class _FakePopen:
    calls = []

    def __init__(self, *args, **kwargs):
        type(self).calls.append(1)
        self.pid = 424242
        self.returncode = 0
        self.schema = {}
        argv = list(args[0]) if args and isinstance(args[0], (list, tuple)) else []
        for index, item in enumerate(argv):
            if item == "--json-schema" and index + 1 < len(argv):
                try:
                    self.schema = json.loads(argv[index + 1])
                except (TypeError, ValueError):
                    self.schema = {}

    def communicate(self, input=None, timeout=None):
        data = FakeLLM().generate_structured(
            str(input or ""), self.schema)
        return json.dumps({"result": data}, ensure_ascii=False), ""

    def poll(self):
        return 0


if os.environ.get("UAT_OFFLINE_REAL_DIRECT") == "1":
    import openai
    openai.OpenAI = _FakeOpenAI
elif os.environ.get("UAT_OFFLINE_REAL_CODEBUDDY") == "1":
    import subprocess
    shutil.which = lambda *args, **kwargs: "fake-codebuddy"
    subprocess.Popen = _FakePopen
    # The governed ReAct route uses the OpenAI SDK independently of the
    # pipeline backend.  CodeBuddy offline tests may opt into the same Fake
    # transport so the CodeBuddy CLI + ReAct combination stays offline.
    if os.environ.get("UAT_OFFLINE_CODEBUDDY_FAKE_REACT") == "1":
        import openai
        openai.OpenAI = _FakeOpenAI
else:
        if os.environ.get("UAT_OFFLINE_REAL_FACTORY", "") != "1":
            client_factory.create_llm_client = fake_create_llm_client

if os.environ.get("UAT_OFFLINE_DEBUG_CANDIDATE") == "1":
    import bank_uat.candidate_validation as _candidate_validation

    _original_candidate_validation = (
        _candidate_validation.validate_candidate_with_evidence)

    def _debug_candidate_validation(candidate, requirements):
        result = _original_candidate_validation(candidate, requirements)
        print("CANDIDATE_VALIDATION_INPUT", {
            "case_id": getattr(candidate, "test_case_id", ""),
            "requirement_id": getattr(candidate, "requirement_id", ""),
            "ac_ref": getattr(candidate, "ac_ref", ""),
            "expected_result": getattr(candidate, "expected_result", ""),
            "test_steps": getattr(candidate, "test_steps", []),
        }, flush=True)
        print("CANDIDATE_VALIDATION_RESULT", result, flush=True)
        return result

    _candidate_validation.validate_candidate_with_evidence = (
        _debug_candidate_validation)

if __name__ == "__main__":
    # Use runpy so ai_main's module-level pipeline runs exactly once.
    import runpy
    import datetime
    before = set(
        path.name for path in (ROOT / "data/output/runs").iterdir()
        if path.is_dir()) if (ROOT / "data/output/runs").is_dir() else set()
    docx = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
    if docx is None or not docx.is_file():
        raise SystemExit("fixture docx missing")
    sys.argv = ["ai_main.py", str(docx), *sys.argv[2:]]
    try:
        runpy.run_path(str(ROOT / "ai_main.py"), run_name="__main__")
    except SystemExit as exc:
        print("AI_MAIN_SYSTEM_EXIT", exc.code)
    after = sorted(
        (ROOT / "data/output/runs").iterdir(),
        key=lambda p: p.stat().st_mtime)
    new_dirs = [p for p in after if p.is_dir() and p.name not in before]
    print("NEW_RUN_DIRS", [str(p) for p in new_dirs])
    print("REAL_DIRECT_HTTP_REQUESTS", len(_FakeOpenAI.calls))
    print("REAL_CODEBUDDY_CLI_CALLS", len(_FakePopen.calls))
