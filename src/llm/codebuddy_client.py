import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


class CodeBuddyNetworkError(RuntimeError):
    """CodeBuddy HTTPS/TLS/502 connectivity failure (not a model/Schema failure)."""
    error_category = "NETWORK_ERROR"


class CodeBuddyClient:
    """
    CodeBuddy AI 调用客户端。

    使用 CodeBuddy 无头模式：
        codebuddy -p

    使用 JSON Schema 获取结构化结果。

    同时加载项目级配置和 Skills：
        .codebuddy/skills/

    额外记录每次真实 CodeBuddy 调用的 usage / cost 元数据：
    - 调用序号
    - 调用来源（Requirement Extraction / Generator / Reviewer / Selective Repair Batch）
    - session_id
    - usage
    - total_cost_usd（如果 CodeBuddy CLI 返回）
    - duration / api duration（如果返回）

    注意：
    这里记录的是 CodeBuddy CLI 返回的模型调用元数据。
    它用于确认实际 AI 调用及分析调用规模，
    不保证与 CodeBuddy 网页中的“积分扣减”一一对应。

    上下文控制（本修复版本）：
    - 所有 Agent 实际统一 --setting-sources project；记录原始 requested_setting_sources。
    - 这可能改变原本 user/local 的上下文；为保证对比公平，请勿把它混入旧实验组。
    - 默认 --output-format json 保持原 Schema 路径；流式审计需显式开启。

    超时保护：
    - 默认单次 CodeBuddy 调用最多等待 300 秒（5 分钟）
    - Windows 超时后使用 taskkill /PID /T /F
      强制结束 CodeBuddy 及其整个子进程树
    - 避免仅结束外层 codebuddy.cmd 后，
      Node / CodeBuddy 子进程仍占用 stdout/stderr 导致程序继续卡住
    """

    _global_call_counter = 0
    _global_attempt_counter = 0

    def __init__(
        self,
        model: str | None = None,
        timeout: int = 300,
        setting_sources: str = "project",
        system_prompt: str | None = None,
        request_budget_guard=None,
    ) -> None:

        self.request_budget_guard = request_budget_guard

        # Respect the explicitly selected model. For the generation web page,
        # the child process receives its selection via UAT_CODEBUDDY_MODEL.
        # Without either, leave model unset and let CodeBuddy choose its default.
        selected_model = str(model).strip() if model is not None else ""
        self.model = selected_model or os.environ.get("UAT_CODEBUDDY_MODEL", "").strip() or None
        self.timeout = timeout
        # Audit-only per-client identity. Evaluation sets this on its own scorer
        # instances; generation inherits its pre-existing UAT_RUN_ID.
        self.audit_run_id = os.environ.get("UAT_RUN_ID", "").strip()
        # 保留调用方原始选择用于审计。实际 CLI 配置统一 project。
        # 这样即使 ai_main / evaluation_app 仍传 local/user，也不会再分叉。
        self.requested_setting_sources = self._validate_setting_sources(setting_sources)
        self.setting_sources = "project"
        # 安全默认：保持官方结构化 JSON 模式与原生成/评分路径不变。
        # 仅完成一轮真实 CLI --json-schema 兼容性冒烟测试后，
        # 才可设 UAT_CODEBUDDY_SKILL_AUDIT_STREAM_JSON=1 开启流式审计。
        self.output_format = (
            "stream-json"
            if os.environ.get("UAT_CODEBUDDY_SKILL_AUDIT_STREAM_JSON", "").strip() == "1"
            else "json"
        )
        self.system_prompt = (
            str(system_prompt).strip()
            if system_prompt
            else None
        )

        # Windows 下自动查找 CodeBuddy CLI
        self.executable = (
            shutil.which("codebuddy")
            or shutil.which("codebuddy.cmd")
            or shutil.which("cbc")
        )

        if self.executable is None:
            raise RuntimeError(
                "没有找到 CodeBuddy CLI。"
                "请确认终端可以执行 codebuddy"
            )

        # 项目根目录：
        # src/llm/codebuddy_client.py -> 项目根目录
        self.project_root = (
            Path(__file__)
            .resolve()
            .parents[2]
        )

        # 长期保存每一次真实 CodeBuddy 调用的 usage/cost 记录
        self.usage_log_file = (
            self.project_root
            / "data"
            / "output"
            / "codebuddy_usage.jsonl"
        )

        # Skills 审计仅观察既有 CLI 结果及 CodeBuddy 会话记录，
        # 不向模型传入任何新增指令，也不改变 Structured Output。
        self.skill_audit_file = (
            self.project_root
            / "data"
            / "output"
            / "skill_usage.jsonl"
        )

    # =====================================================
    # Setting Sources
    # =====================================================

    @staticmethod
    def _validate_setting_sources(
        setting_sources: str
    ) -> str:
        """
        校验 CodeBuddy CLI --setting-sources。

        支持：
        - user
        - project
        - local
        - 以上值的逗号组合

        本项目约定：
        - Requirement Extraction Agent -> user
        - Generator / Reviewer -> project
        """

        raw = str(
            setting_sources
            or ""
        ).strip()

        if not raw:
            raise ValueError(
                "setting_sources 不能为空。"
                "请显式指定 user / project / local。"
            )

        allowed = {
            "user",
            "project",
            "local",
        }

        parts = [
            item.strip()
            for item in raw.split(",")
            if item.strip()
        ]

        invalid = [
            item
            for item in parts
            if item not in allowed
        ]

        if invalid:
            raise ValueError(
                "setting_sources 包含不支持的值："
                + ", ".join(invalid)
            )

        # 去重并保持顺序
        normalized_parts = []
        for item in parts:
            if item not in normalized_parts:
                normalized_parts.append(item)

        return ",".join(
            normalized_parts
        )

    @staticmethod
    def _normalize_setting_sources(setting_sources: str) -> str:
        """兼容旧调用点；无论旧配置如何，实际统一为 project。"""
        CodeBuddyClient._validate_setting_sources(setting_sources)
        return "project"

    # =====================================================
    # Usage / Cost 辅助
    # =====================================================

    @staticmethod
    def _detect_call_source() -> str:
        """
        自动判断本次调用来自：
        - Requirement Extraction Agent
        - Generator Agent
        - Reviewer Agent
        - Generator Agent 的 Selective Repair Batch / Regenerate

        不需要修改各 Agent 现有调用方式。
        """

        try:
            for frame_info in inspect.stack()[2:]:

                file_name = (
                    Path(frame_info.filename)
                    .name
                    .lower()
                )

                function_name = (
                    frame_info.function
                    .lower()
                )

                if "ai_requirement_extractor" in file_name:
                    return "Requirement Extraction Agent"

                if "ai_test_case_reviewer" in file_name:
                    return "Reviewer Agent"

                if (
                    "uat_workflow" in file_name
                    and
                    (
                        "repair_test_case_batch" in function_name
                        or
                        "selective_repair" in function_name
                    )
                ):
                    return (
                        "Generator Agent "
                        "(Selective Repair Batch)"
                    )

                if "ai_test_case_generator" in file_name:

                    if (
                        "regenerate" in function_name
                        or
                        "rewrite" in function_name
                    ):
                        return (
                            "Generator Agent "
                            "(Selective Rewrite / Regenerate)"
                        )

                    return "Generator Agent"

        except Exception:
            pass

        return "CodeBuddy Client"

    @staticmethod
    def _find_first_value(
        data: Any,
        keys: tuple[str, ...]
    ) -> Any:
        """
        在 dict / list 中递归寻找指定字段的第一个值。
        """

        if isinstance(data, dict):

            for key in keys:

                if (
                    key in data
                    and
                    data[key] is not None
                ):
                    return data[key]

            for value in data.values():

                found = (
                    CodeBuddyClient
                    ._find_first_value(
                        value,
                        keys
                    )
                )

                if found is not None:
                    return found

        elif isinstance(data, list):

            # 最终结果通常位于数组后面，倒序更容易先找到最终 metadata
            for item in reversed(data):

                found = (
                    CodeBuddyClient
                    ._find_first_value(
                        item,
                        keys
                    )
                )

                if found is not None:
                    return found

        return None

    @staticmethod
    def _find_usage_block(
        data: Any
    ) -> Any:
        """
        查找 CodeBuddy JSON 返回中的 usage 块。
        兼容 dict / list / metadata 嵌套结构。
        """

        if isinstance(data, dict):

            usage = data.get(
                "usage"
            )

            if isinstance(
                usage,
                (dict, list)
            ):
                return usage

            metadata = data.get(
                "metadata"
            )

            if isinstance(
                metadata,
                dict
            ):

                metadata_usage = (
                    metadata.get(
                        "usage"
                    )
                )

                if isinstance(
                    metadata_usage,
                    (dict, list)
                ):
                    return metadata_usage

            for value in data.values():

                found = (
                    CodeBuddyClient
                    ._find_usage_block(
                        value
                    )
                )

                if found is not None:
                    return found

        elif isinstance(data, list):

            for item in reversed(data):

                found = (
                    CodeBuddyClient
                    ._find_usage_block(
                        item
                    )
                )

                if found is not None:
                    return found

        return None

    def _log_usage(
        self,
        response: Any
    ) -> None:
        """
        记录一次真实 CodeBuddy Headless 调用。

        记录位置：
        1. stdout
           -> ai_main.py / Streamlit 实时日志能看到

        2. data/output/codebuddy_usage.jsonl
           -> 长期保留，方便之后统计

        Usage 日志写入失败不会影响主业务流程。
        """

        CodeBuddyClient._global_call_counter += 1

        call_number = (
            CodeBuddyClient
            ._global_call_counter
        )

        source = (
            self._detect_call_source()
        )

        session_id = (
            self._find_first_value(
                response,
                (
                    "session_id",
                    "sessionId"
                )
            )
        )

        total_cost_usd = (
            self._find_first_value(
                response,
                (
                    "total_cost_usd",
                    "totalCostUsd"
                )
            )
        )

        duration_ms = (
            self._find_first_value(
                response,
                (
                    "duration_ms",
                    "total_duration_ms",
                    "durationMs",
                    "totalDurationMs"
                )
            )
        )

        api_duration_ms = (
            self._find_first_value(
                response,
                (
                    "duration_api_ms",
                    "total_api_duration_ms",
                    "api_duration_ms",
                    "durationApiMs",
                    "totalApiDurationMs"
                )
            )
        )

        usage = (
            self._find_usage_block(
                response
            )
        )

        # -------------------------------------------------
        # 控制台 / Streamlit 日志显示
        # -------------------------------------------------

        print()
        print(
            "========== CodeBuddy Usage =========="
        )

        print(
            f"[CodeBuddy Usage] Call #{call_number}"
        )

        print(
            f"[CodeBuddy Usage] Source: {source}"
        )

        print(
            "[CodeBuddy Usage] "
            f"Setting Sources: {self.setting_sources}"
        )

        if session_id is not None:
            print(
                "[CodeBuddy Usage] "
                f"Session ID: {session_id}"
            )

        if usage is not None:

            try:
                usage_text = json.dumps(
                    usage,
                    ensure_ascii=False,
                    separators=(",", ":")
                )

            except TypeError:
                usage_text = str(
                    usage
                )

            print(
                "[CodeBuddy Usage] "
                f"Usage: {usage_text}"
            )

        else:
            print(
                "[CodeBuddy Usage] "
                "Usage: 当前 CLI 返回中未找到 usage 字段"
            )

        if total_cost_usd is not None:
            print(
                "[CodeBuddy Usage] "
                f"Total Cost USD: {total_cost_usd}"
            )
        else:
            print(
                "[CodeBuddy Usage] "
                "Total Cost USD: 当前 CLI 返回中未找到该字段"
            )

        if duration_ms is not None:
            print(
                "[CodeBuddy Usage] "
                f"Duration ms: {duration_ms}"
            )

        if api_duration_ms is not None:
            print(
                "[CodeBuddy Usage] "
                f"API Duration ms: {api_duration_ms}"
            )

        print(
            "====================================="
        )
        print()

        # -------------------------------------------------
        # 保存到 JSONL
        # -------------------------------------------------

        log_record = {
            "timestamp": (
                datetime.now()
                .astimezone()
                .isoformat()
            ),
            "call_number": call_number,
            "run_id": self.audit_run_id or self._audit_run_id(),
            "source": source,
            "setting_sources": self.setting_sources,
            "requested_setting_sources": self.requested_setting_sources,
            "output_format": self.output_format,
            "custom_system_prompt": bool(
                self.system_prompt
            ),
            "system_prompt_chars": (
                len(self.system_prompt)
                if self.system_prompt
                else 0
            ),
            "session_id": session_id,
            "model_argument": self.model,
            "usage": usage,
            "total_cost_usd": total_cost_usd,
            "duration_ms": duration_ms,
            "api_duration_ms": api_duration_ms,
        }

        # 仅为用量日志追加人民币 API 参考价格估算；不修改 CodeBuddy 返回的
        # total_cost_usd（包括其原样返回的 0），也不改变模型调用与业务结果。
        # run 快照会原样复制本记录到 codebuddy_usage_run.jsonl。
        try:
            from src.utils.experiment_logging import estimate_api_cost_cny
            log_record["estimated_api_cost_cny"] = estimate_api_cost_cny(
                [log_record], default_model=self.model
            )
        except Exception:
            # 费用估算失败不能阻断原有日志保存及业务流程。
            log_record["estimated_api_cost_cny"] = {
                "status": "UNAVAILABLE",
                "currency": "CNY",
                "estimated_min_cny": None,
                "estimated_max_cny": None,
                "display": None,
            }

        try:

            self.usage_log_file.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            with self.usage_log_file.open(
                "a",
                encoding="utf-8"
            ) as file:

                file.write(
                    json.dumps(
                        log_record,
                        ensure_ascii=False,
                        default=str
                    )
                    + "\n"
                )

        except OSError as exc:

            print(
                "[CodeBuddy Usage] "
                "警告：usage 日志文件写入失败："
                f"{exc}"
            )

    # =====================================================
    # 流式结果 / Skills 证据的安全解析（只读）
    # =====================================================

    @classmethod
    def _parse_stream_json(cls, raw_stdout: str) -> dict[str, Any]:
        """逐行解析真正的 JSONL；错误行不能参与 Skill 确认。

        不对损坏的 JSON / 中文内容进行猜测性修复；只从合法事件提取
        会话 ID、最后一条 result 与 assistant Skill tool_use。
        """
        session_ids: set[str] = set()
        evidence: list[dict[str, Any]] = []
        seen_ids: set[tuple[str, str]] = set()
        last_result: dict[str, Any] | None = None
        invalid_lines = 0
        valid_lines = 0
        for line_number, line in enumerate(str(raw_stdout or "").lstrip("\ufeff").splitlines(), 1):
            line = line.strip().lstrip("\ufeff")
            if not line:
                continue
            try:
                item = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                invalid_lines += 1
                continue
            if not isinstance(item, dict):
                invalid_lines += 1
                continue
            # 只接受 CodeBuddy JSONL 外层真实事件类型。
            event_type = str(item.get("type", ""))
            if event_type not in {"system", "assistant", "user", "result"}:
                invalid_lines += 1
                continue
            valid_lines += 1
            sid = cls._audit_session_id(item)
            if sid:
                session_ids.add(sid)
            if event_type == "result":
                last_result = item
            elif event_type == "assistant":
                for event in cls._skill_tool_events(item.get("message", {})):
                    call_id = event["tool_use_id"]
                    # Tool use id 可去重；无 id 时按合法事件的行号区分。
                    unique_key = (sid, call_id or f"line:{line_number}")
                    if unique_key in seen_ids:
                        continue
                    seen_ids.add(unique_key)
                    evidence.append({
                        **event,
                        "evidence_source": "cli_stream_json",
                        "line_number": line_number,
                    })
        # 多个 session ID 时，不混用不同会话的证据。
        consistent_session = len(session_ids) == 1
        if not consistent_session:
            evidence = []
        return {
            "session_id": next(iter(session_ids)) if consistent_session else "",
            "last_result": last_result if consistent_session else None,
            "evidence": evidence,
            "valid_lines": valid_lines,
            "invalid_lines": invalid_lines,
            "status": (
                "SESSION_ID_MISMATCH" if len(session_ids) > 1 else
                "SESSION_ID_UNAVAILABLE" if not session_ids else
                "STREAM_JSON_PARSED"
            ),
        }

    @classmethod
    def _recover_structured_from_stream_json(
        cls, raw_stdout: str, schema: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """兼容验证：必须同时具有最终 result 和匹配 Schema 的输出。

        绝不因为看到 Skill 事件就判定结构化生成成功。
        """
        parsed = cls._parse_stream_json(raw_stdout)
        result = parsed["last_result"]
        if not isinstance(result, dict):
            return None
        if result.get("is_error") is True or result.get("subtype") in ("error", "failed"):
            return None
        structured = cls._extract_structured_candidate(result, schema)
        if structured is None:
            return None
        return structured, result

    # =====================================================
    # Skills Actual Invocation Audit (read-only, best-effort)
    # =====================================================

    @staticmethod
    def _skill_name_from_tool_input(value: Any) -> str | None:
        """只接受 Skill 工具的明确参数，不从普通文字猜测调用。"""
        if isinstance(value, dict):
            for key in ("skill", "skill_name", "skillName", "command", "name"):
                item = value.get(key)
                if isinstance(item, str) and item.strip():
                    value = item
                    break
            else:
                return None
        if not isinstance(value, str):
            return None
        value = value.strip()
        if value.startswith("/"):
            value = value[1:].split(maxsplit=1)[0]
        # 保守识别项目 skill 名称；不把自然语言或路径当工具参数。
        if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,99}", value):
            return value
        return None

    @classmethod
    def _skill_tool_events(cls, node: Any) -> list[dict[str, Any]]:
        """识别明确的 assistant Skill tool_use / tool_calls 事件。"""
        found: list[dict[str, Any]] = []

        def walk(value: Any, depth: int = 0) -> None:
            if depth > 16:
                return
            if isinstance(value, list):
                for child in value:
                    walk(child, depth + 1)
                return
            if not isinstance(value, dict):
                return

            kind = str(value.get("type", "")).lower()
            role = str(value.get("role", "")).lower()
            if kind in ("user", "tool_result") or role in ("user", "tool"):
                return

            tool_name = value.get("name")
            arguments = value.get("input")
            if kind in ("tool_use", "tool_call", "function_call"):
                fn = value.get("function")
                if isinstance(fn, dict):
                    tool_name = fn.get("name", tool_name)
                    arguments = fn.get("arguments", arguments)
                if isinstance(tool_name, str) and tool_name.split(".")[-1].lower() == "skill":
                    if isinstance(arguments, str) and arguments.lstrip().startswith("{"):
                        try:
                            arguments = json.loads(arguments)
                        except (ValueError, TypeError):
                            pass
                    name = cls._skill_name_from_tool_input(arguments)
                    if name:
                        found.append({
                            "skill_name": name,
                            "tool_use_id": str(value.get("id", "") or ""),
                            "event_type": kind,
                        })
                return  # 不解析 tool input 内部出现的伪事件。

            # 只追踪 CLI 会话/消息结构；绝不解析模型生成的业务内容。
            for key in (
                "message", "messages", "content", "events", "tool_calls",
                "function_call", "event", "delta", "item", "conversation",
            ):
                if key in value:
                    walk(value[key], depth + 1)

        walk(node)
        return found

    @staticmethod
    def _audit_session_id(response: Any) -> str:
        """仅从 CLI 顶层/metadata 取 session ID，避免误用生成内容。"""
        if not isinstance(response, dict):
            return ""
        value = response.get("session_id") or response.get("sessionId")
        if not value and isinstance(response.get("metadata"), dict):
            meta = response["metadata"]
            value = meta.get("session_id") or meta.get("sessionId")
        value = str(value or "").strip()
        return value if re.fullmatch(r"[a-zA-Z0-9_-]{8,128}", value) else ""

    @staticmethod
    def _audit_run_id() -> str:
        """尽量关联 ai_main 当前 Run，不更改其参数或执行流程。"""
        from_env = os.environ.get("UAT_RUN_ID", "").strip()
        if from_env:
            return from_env
        try:
            for frame in inspect.stack(context=0)[2:]:
                if Path(frame.filename).name == "ai_main.py":
                    value = frame.frame.f_globals.get("run_id", "")
                    if isinstance(value, str):
                        return value
        except Exception:
            pass
        return ""

    @classmethod
    def _read_skill_session_evidence(
        cls, session_id: str
    ) -> tuple[list[dict[str, Any]], str, str]:
        """只读本次 session_id 的原始 JSONL，不遍历无关会话正文。"""
        root = Path.home() / ".codebuddy" / "projects"
        if not session_id:
            return [], "", "SESSION_ID_UNAVAILABLE"
        if not root.is_dir():
            return [], "", "TRANSCRIPT_DIRECTORY_NOT_FOUND"
        try:
            # 官方路径为 ~/.codebuddy/projects/{project}/{sessionId}.jsonl。
            paths = list(root.rglob(session_id + ".jsonl"))
            if not paths:
                return [], "", "SESSION_TRANSCRIPT_NOT_FOUND"
            if len(paths) != 1:
                return [], "", "AMBIGUOUS_SESSION_TRANSCRIPT"
            path = paths[0]
            events: list[dict[str, Any]] = []
            total_bytes = 0
            with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
                for line_no, line in enumerate(fh, 1):
                    total_bytes += len(line.encode("utf-8", errors="replace"))
                    if total_bytes > 30_000_000:
                        return events, str(path), "TRANSCRIPT_SCAN_LIMIT"
                    try:
                        item = json.loads(line)
                    except (json.JSONDecodeError, ValueError):
                        continue
                    for match in cls._skill_tool_events(item):
                        events.append({
                            **match,
                            "evidence_source": "session_transcript",
                            "line_number": line_no,
                        })
            return events, str(path), "SESSION_TRANSCRIPT_CHECKED"
        except OSError:
            return [], "", "SESSION_TRANSCRIPT_READ_ERROR"

    def _audit_skill_use(
        self,
        *,
        response: Any = None,
        raw_stdout: str = "",
        attempt_number: int,
        call_source: str,
        outcome: str,
    ) -> None:
        """旁路审计；没有真正的 Skill tool_use 就只能记 UNVERIFIED。"""
        try:
            parsed_stream = None
            if raw_stdout:
                if self.output_format == "stream-json":
                    parsed_stream = self._parse_stream_json(raw_stdout)
                elif response is None:
                    try:
                        response = json.loads(raw_stdout.lstrip("\ufeff"))
                    except (json.JSONDecodeError, ValueError):
                        response = None
            session_id = self._audit_session_id(response)
            if parsed_stream is not None:
                session_id = parsed_stream["session_id"] or session_id

            # 已有本次 CLI 明确的 Skill 工具事件时，无须再扫描庞大的会话历史。
            # 否则才尝试通过已验证的 Session ID 补充证据。
            if parsed_stream is not None and parsed_stream["evidence"]:
                transcript_events, transcript_path, check = [], "", "CLI_TOOL_USE_OBSERVED"
            elif parsed_stream is not None and parsed_stream["status"] == "SESSION_ID_MISMATCH":
                transcript_events, transcript_path, check = [], "", "SESSION_ID_MISMATCH"
            else:
                transcript_events, transcript_path, check = (
                    self._read_skill_session_evidence(session_id)
                )
            wrapper_events = []
            if isinstance(response, dict):
                for key in ("messages", "events", "conversation"):
                    if key in response:
                        wrapper_events.extend(self._skill_tool_events(response[key]))
            cli_evidence = []
            if parsed_stream is not None:
                cli_evidence = parsed_stream["evidence"]
            elif wrapper_events:
                cli_evidence = [
                    {**event, "evidence_source": "cli_event"}
                    for event in wrapper_events
                ]
            # 避免 transcript 和 CLI 重复计数；优先 CLI 的本次会话事件。
            evidence = cli_evidence or transcript_events
            if parsed_stream is not None and parsed_stream["status"] == "SESSION_ID_MISMATCH":
                evidence = []
            record = {
                "timestamp": datetime.now().astimezone().isoformat(),
                "audit_id": uuid4().hex,
                "run_id": self.audit_run_id or self._audit_run_id(),
                "attempt_number": attempt_number,
                "agent": call_source,
                "model": self.model,
                "setting_sources": self.setting_sources,
                "requested_setting_sources": self.requested_setting_sources,
                "output_format": self.output_format,
                "session_id": session_id or None,
                "call_outcome": outcome,
                "status": "CONFIRMED" if evidence else "UNVERIFIED",
                "skill_names": sorted({x["skill_name"] for x in evidence}),
                "invocation_count": len(evidence),
                "transcript_path": transcript_path or None,
                "transcript_check": check,
                "stream_json_status": parsed_stream["status"] if parsed_stream else None,
                "stream_json_invalid_lines": parsed_stream["invalid_lines"] if parsed_stream else 0,
                "evidence": evidence,
                "note": (
                    "Explicit assistant Skill tool_use event was captured."
                    if evidence else
                    "No verified Skill invocation evidence; this does NOT prove Skills were unused."
                ),
            }
            self.skill_audit_file.parent.mkdir(parents=True, exist_ok=True)
            with self.skill_audit_file.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            print(
                "[Skill Audit] "
                f"{record['status']} | Agent={call_source} | "
                f"Skills={','.join(record['skill_names']) or '-'} | "
                f"Evidence={len(evidence)} | Transcript={check}"
            )
        except Exception as exc:
            print(f"[Skill Audit] 审计不可用（不影响模型结果）：{exc}")

    # =====================================================
    # Process Timeout / Cleanup
    # =====================================================

    @staticmethod
    def _terminate_process_tree(
        process: subprocess.Popen
    ) -> None:
        """
        尽可能终止 CodeBuddy 的整个进程树。

        Windows：
            taskkill /PID <pid> /T /F

        其他平台：
            尝试终止新建的 process group。

        清理失败不会覆盖原始 Timeout 错误。
        """

        if process.poll() is not None:
            return

        if os.name == "nt":

            try:
                subprocess.run(
                    [
                        "taskkill",
                        "/PID",
                        str(process.pid),
                        "/T",
                        "/F",
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            except Exception:
                pass

            # taskkill 失败时，再尝试直接 kill 外层进程
            if process.poll() is None:
                try:
                    process.kill()
                except Exception:
                    pass

        else:

            try:
                import signal

                os.killpg(
                    os.getpgid(process.pid),
                    signal.SIGKILL,
                )
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass

        # 尽量回收进程，避免僵尸进程或管道残留。
        try:
            process.wait(
                timeout=5
            )
        except Exception:
            pass

    @staticmethod
    def _is_network_failure_text(value: str) -> bool:
        """仅识别明确的连接、TLS、代理及 HTTP 502 故障。"""
        text = str(value or "").lower()
        markers = (
            "client network socket disconnected",
            "before secure tls connection",
            "tls handshake", "ssl handshake", "ssl_connect",
            "certificate verify failed", "unable to verify the first certificate",
            "econnreset", "econnrefused", "enotfound", "ehostunreach",
            "socket hang up", "connection reset", "连接建立失败",
            "安全连接建立失败", "代理拦截", "proxy connection failed",
            "proxy tunnel", "https connection failed",
        )
        return any(marker in text for marker in markers) or bool(
            re.search(r"(?<!\d)502(?!\d)", text)
        )

    @classmethod
    def _raise_if_network_failure(cls, stdout: str = "", stderr: str = "") -> None:
        diagnostic = "\n".join((str(stdout or ""), str(stderr or "")))
        if cls._is_network_failure_text(diagnostic):
            raise CodeBuddyNetworkError(
                "NETWORK_ERROR: CodeBuddy HTTPS/TLS/502 连接失败。"
                "请检查网络、代理或 CodeBuddy 服务。\n"
                + cls._truncate_diagnostic_text(diagnostic)
            )

    # =====================================================
    # Structured Output Compatibility Helpers
    # =====================================================

    @staticmethod
    def _value_matches_schema_type(
        value: Any,
        expected_type: Any
    ) -> bool:
        """
        轻量检查 JSON Schema 的常见 type。
        只用于识别 structured output 候选，不替代正式 Schema 校验。
        """

        if isinstance(
            expected_type,
            list
        ):
            return any(
                CodeBuddyClient
                ._value_matches_schema_type(
                    value,
                    item
                )
                for item in expected_type
            )

        if expected_type == "object":
            return isinstance(
                value,
                dict
            )

        if expected_type == "array":
            return isinstance(
                value,
                list
            )

        if expected_type == "string":
            return isinstance(
                value,
                str
            )

        if expected_type == "integer":
            return (
                isinstance(
                    value,
                    int
                )
                and not isinstance(
                    value,
                    bool
                )
            )

        if expected_type == "number":
            return (
                isinstance(
                    value,
                    (int, float)
                )
                and not isinstance(
                    value,
                    bool
                )
            )

        if expected_type == "boolean":
            return isinstance(
                value,
                bool
            )

        if expected_type == "null":
            return value is None

        # 未知 / 未声明 type 时不在这里拒绝。
        return True

    @classmethod
    def _normalize_candidate_to_schema(
        cls,
        candidate: Any,
        schema: dict[str, Any]
    ) -> Any:
        """
        在正式顶层形状判断前做轻量级“可恢复”归一化。

        重点处理 CodeBuddy StructuredOutput 常见兼容问题：
        - Schema 要求 array，但模型把 array JSON 序列化成 string；
        - Schema 要求 object，但模型把 object JSON 序列化成 string；
        - 字段值被 Markdown JSON code fence / 多层 JSON string 包裹。

        这里只做能被当前 Schema 明确证明安全的转换，
        不猜测业务字段，不修改评分内容。
        """

        if (
            not isinstance(candidate, dict)
            or not isinstance(schema, dict)
        ):
            return candidate

        properties = schema.get(
            "properties"
        )

        if not isinstance(
            properties,
            dict
        ):
            return candidate

        normalized = dict(
            candidate
        )

        for key, property_schema in properties.items():

            if (
                key not in normalized
                or not isinstance(
                    property_schema,
                    dict
                )
            ):
                continue

            expected_type = (
                property_schema.get(
                    "type"
                )
            )

            current_value = normalized[
                key
            ]

            if (
                expected_type is None
                or cls._value_matches_schema_type(
                    current_value,
                    expected_type
                )
            ):
                continue

            if not isinstance(
                current_value,
                str
            ):
                continue

            for parsed in (
                cls
                ._decode_json_candidates_from_text(
                    current_value
                )
            ):

                if cls._value_matches_schema_type(
                    parsed,
                    expected_type
                ):
                    normalized[
                        key
                    ] = parsed
                    break

                # 兼容：
                # {"results": "{\"results\": [...]}"} 这类二次 wrapper。
                if (
                    isinstance(parsed, dict)
                    and key in parsed
                    and cls._value_matches_schema_type(
                        parsed[key],
                        expected_type
                    )
                ):
                    normalized[
                        key
                    ] = parsed[key]
                    break

        return normalized

    @classmethod
    def _candidate_matches_schema(
        cls,
        candidate: Any,
        schema: dict[str, Any]
    ) -> bool:
        """
        对候选结构做轻量级顶层 Schema 形状校验。

        目标：
        - 避免把 metadata / usage / message wrapper 误当结果
        - 允许 structured output 直接位于最外层
        - 不引入额外 jsonschema 依赖
        """

        if not isinstance(
            candidate,
            dict
        ):
            return False

        if not isinstance(
            schema,
            dict
        ):
            return True

        schema_type = schema.get(
            "type"
        )

        if (
            schema_type is not None
            and not cls._value_matches_schema_type(
                candidate,
                schema_type
            )
        ):
            return False

        required = schema.get(
            "required",
            []
        )

        if not isinstance(
            required,
            list
        ):
            required = []

        for key in required:

            if (
                isinstance(key, str)
                and key not in candidate
            ):
                return False

        properties = schema.get(
            "properties"
        )

        if isinstance(
            properties,
            dict
        ):

            # 对已经存在于 candidate 的顶层字段做常见 type 检查。
            for key, property_schema in properties.items():

                if key not in candidate:
                    continue

                if not isinstance(
                    property_schema,
                    dict
                ):
                    continue

                expected_type = (
                    property_schema.get(
                        "type"
                    )
                )

                if (
                    expected_type is not None
                    and not cls._value_matches_schema_type(
                        candidate[key],
                        expected_type
                    )
                ):
                    return False

            # 如果没有 required，则至少命中一个定义字段，
            # 防止 metadata wrapper 被误识别。
            if (
                not required
                and properties
                and not any(
                    key in candidate
                    for key in properties
                )
            ):
                return False

        return True

    @staticmethod
    def _strip_json_code_fence(
        text: str
    ) -> str:
        """
        去掉常见 Markdown JSON code fence。
        同时兼容字符串中保留为字面量的 \\n / \\r\\n。
        """

        value = str(
            text
            or ""
        ).strip()

        # 某些 wrapper 可能把 code-fence 中的换行保留成字面量 "\\n"。
        if (
            value.startswith(
                "```"
            )
            and "\\n" in value
            and "\n" not in value
        ):
            value = (
                value
                .replace(
                    "\\r\\n",
                    "\n"
                )
                .replace(
                    "\\n",
                    "\n"
                )
            )

        if not value.startswith(
            "```"
        ):
            return value

        lines = value.splitlines()

        if not lines:
            return value

        first_line = (
            lines[0]
            .strip()
            .lower()
        )

        if (
            first_line == "```"
            or first_line.startswith(
                "```json"
            )
            or first_line.startswith(
                "```javascript"
            )
        ):
            lines = lines[1:]

        if (
            lines
            and lines[-1].strip() == "```"
        ):
            lines = lines[:-1]

        return "\n".join(
            lines
        ).strip()

    @classmethod
    def _decode_json_candidates_from_text(
        cls,
        value: str
    ) -> list[Any]:
        """
        从字符串中尽可能提取 JSON 候选。

        兼容：
        - 直接 JSON 字符串
        - 多层 / double-encoded JSON string
        - ```json ... ``` code fence
        - 前后夹杂说明文字的 JSON object / array
        """

        text = cls._strip_json_code_fence(
            value
        )

        if not text:
            return []

        candidates: list[Any] = []
        current: Any = text

        # 最多连续解码 4 层，兼容 result 中再次包 JSON 字符串。
        for _ in range(4):

            if not isinstance(
                current,
                str
            ):
                break

            current_text = (
                cls
                ._strip_json_code_fence(
                    current
                )
            )

            if not current_text:
                break

            try:
                parsed = json.loads(
                    current_text
                )

            except json.JSONDecodeError:
                break

            candidates.append(
                parsed
            )

            if not isinstance(
                parsed,
                str
            ):
                break

            if parsed == current:
                break

            current = parsed

        # 如果整体并非纯 JSON，尝试在说明文字中寻找 JSON object / array。
        decoder = json.JSONDecoder()

        for index, char in enumerate(
            text
        ):

            if char not in (
                "{",
                "[",
            ):
                continue

            try:
                parsed, _ = decoder.raw_decode(
                    text[index:]
                )

                candidates.append(
                    parsed
                )

            except json.JSONDecodeError:
                continue

        return candidates

    @classmethod
    def _extract_structured_candidate(
        cls,
        value: Any,
        schema: dict[str, Any],
        visited: set[int] | None = None
    ) -> dict[str, Any] | None:
        """
        递归从 CodeBuddy 各种 JSON 包装结构中提取真正 structured output。

        兼容：
        - structured_output / structuredOutput
        - result / output / final_output / response
        - data / payload / body
        - message / content / text / value
        - tool/function arguments 中的 JSON string
        - 顶层直接就是 Schema object
        - 顶层或嵌套 event list
        - Markdown fenced JSON
        - 多层 / double-encoded JSON
        - 未知未来 wrapper 名称（递归遍历其他字段）
        """

        if visited is None:
            visited = set()

        if isinstance(
            value,
            (dict, list)
        ):
            object_id = id(
                value
            )

            if object_id in visited:
                return None

            visited.add(
                object_id
            )

        if isinstance(
            value,
            dict
        ):

            # 先做 Schema-directed 本地恢复。
            # 例如：
            # {"results": "[{...}]"}
            # 会被安全归一化为：
            # {"results": [{...}]}
            normalized_value = (
                cls
                ._normalize_candidate_to_schema(
                    value,
                    schema
                )
            )

            # 再看当前 dict 本身是否就是最终 Schema 对象。
            if cls._candidate_matches_schema(
                normalized_value,
                schema
            ):
                return normalized_value

            preferred_keys = (
                "structured_output",
                "structuredOutput",
                "result",
                "output",
                "final_output",
                "finalOutput",
                "response",
                "data",
                "payload",
                "body",
                "content",
                "message",
                "text",
                "value",
                "arguments",
                "json",
            )

            for key in preferred_keys:

                if key not in value:
                    continue

                found = (
                    cls
                    ._extract_structured_candidate(
                        value[key],
                        schema,
                        visited
                    )
                )

                if found is not None:
                    return found

            # 未知 wrapper 名称也递归检查，增强未来版本兼容性。
            for key, child in value.items():

                if key in preferred_keys:
                    continue

                found = (
                    cls
                    ._extract_structured_candidate(
                        child,
                        schema,
                        visited
                    )
                )

                if found is not None:
                    return found

            return None

        if isinstance(
            value,
            list
        ):

            # 保持原逻辑：event array 的最终结果通常位于后面。
            for item in reversed(
                value
            ):

                found = (
                    cls
                    ._extract_structured_candidate(
                        item,
                        schema,
                        visited
                    )
                )

                if found is not None:
                    return found

            return None

        if isinstance(
            value,
            str
        ):

            for parsed in (
                cls
                ._decode_json_candidates_from_text(
                    value
                )
            ):

                found = (
                    cls
                    ._extract_structured_candidate(
                        parsed,
                        schema,
                        visited
                    )
                )

                if found is not None:
                    return found

            return None

        return None

    @classmethod
    def _recover_structured_from_raw_text(
        cls,
        raw_text: str,
        schema: dict[str, Any]
    ) -> dict[str, Any] | None:
        """
        从 stdout 原始文本中尽量恢复 structured output。

        用于：
        - 进程超时但 stdout 已经写出完整评分；
        - CLI 非 0 退出但 stdout 中已有合法结果；
        - stdout 前后夹杂说明文字或多段 JSON。

        恢复成功时优先保留已有模型结果，避免无意义地再次调用模型。
        """

        text = str(
            raw_text
            or ""
        ).strip()

        if not text:
            return None

        stream_result = cls._recover_structured_from_stream_json(text, schema)
        if stream_result is not None:
            return stream_result[0]

        try:
            parsed = json.loads(
                text
            )

            found = cls._extract_structured_candidate(
                parsed,
                schema
            )

            if found is not None:
                return found

        except json.JSONDecodeError:
            pass

        for parsed in (
            cls
            ._decode_json_candidates_from_text(
                text
            )
        ):

            found = cls._extract_structured_candidate(
                parsed,
                schema
            )

            if found is not None:
                return found

        return None

    @staticmethod
    def _truncate_diagnostic_text(
        text: str,
        limit: int = 12000
    ) -> str:
        """
        防止异常日志把整段大型 CodeBuddy event transcript 全部打印出来，
        造成 Streamlit / 控制台日志再次膨胀。
        """

        value = str(
            text
            or ""
        )

        if len(value) <= limit:
            return value

        remaining = (
            len(value)
            - limit
        )

        return (
            value[:limit]
            + "\n... [truncated "
            + str(remaining)
            + " chars] ..."
        )

    def generate_structured(
        self,
        prompt: str,
        schema: dict[str, Any]
    ) -> dict[str, Any]:

        # =================================================
        # 1. JSON Schema 转字符串
        # =================================================

        schema_text = json.dumps(
            schema,
            ensure_ascii=False
        )

        # =================================================
        # 2. 构建 CodeBuddy 命令
        # =================================================

        command = [
            self.executable,

            # 无头模式
            "-p",

            # JSON 输出
            "--output-format",
            self.output_format,

            # 强制结构化输出
            "--json-schema",
            schema_text,

            # 显式控制配置来源。
            # Requirement Extraction 使用 user，
            # Generator / Reviewer 使用 project。
            "--setting-sources",
            self.setting_sources,

            # 输出更多运行信息，方便排错
            "--verbose"
        ]

        # 使用专用 System Prompt 时，替换 CodeBuddy 通用 Coding Agent
        # 的默认系统提示，减少与当前结构化语义任务无关的上下文。
        # Windows .cmd 的命令行长度有限：长 Prompt 改为 UTF-8 文件传递，
        # 与 --system-prompt 一样是替换默认提示词，不更改提示词正文。
        prompt_file_context = None
        if self.system_prompt:
            estimated_command = command + [
                "--system-prompt", self.system_prompt
            ]
            if self.model:
                estimated_command += ["--model", self.model]

            if (
                os.name == "nt"
                and len(subprocess.list2cmdline(estimated_command)) > 7000
            ):
                prompt_file_context = tempfile.TemporaryDirectory(
                    prefix="uat_codebuddy_prompt_"
                )
                try:
                    prompt_file_path = (
                        Path(prompt_file_context.name) / "system_prompt.txt"
                    )
                    prompt_file_path.write_bytes(
                        self.system_prompt.encode("utf-8")
                    )
                except BaseException:
                    prompt_file_context.cleanup()
                    raise
                command.extend([
                    "--system-prompt-file", str(prompt_file_path)
                ])
                print("[CodeBuddy] Long System Prompt -> file mode")
            else:
                command.extend([
                    "--system-prompt",
                    self.system_prompt
                ])

        # 如果指定模型，则添加 --model
        if self.model:
            command.extend([
                "--model",
                self.model
            ])

        # =================================================
        # 3. 环境变量
        # =================================================

        env = os.environ.copy()

        # Windows 下不检查 Git Bash
        env[
            "CODEBUDDY_SKIP_GIT_BASH_CHECK"
        ] = "1"

        # =================================================
        # 4. 调用 CodeBuddy
        #
        # 不再使用 subprocess.run(timeout=...)。
        #
        # Windows 下 CodeBuddy CLI 可能通过 .cmd / Node
        # 再启动子进程。只终止最外层进程时，子进程仍可能
        # 持有 stdout / stderr 管道，导致 Python 看起来
        # “超过 timeout 仍然卡住”。
        #
        # 这里改为：
        #   Popen
        #   -> communicate(timeout)
        #   -> 超时后强制结束整个进程树
        # =================================================

        popen_kwargs: dict[str, Any] = {
            # --setting-sources project resolves the project from the working
            # directory, so the CLI must run at the repository root or the four
            # .codebuddy/skills cannot be found.
            "cwd": str(self.project_root),
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }

        if os.name == "nt":

            # 建立独立进程组；
            # 超时时再用 taskkill /T /F 清理整棵子进程树。
            popen_kwargs[
                "creationflags"
            ] = (
                subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.CREATE_NO_WINDOW
            )
            # Hide .cmd launchers even when Windows Terminal is the default host.
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
            popen_kwargs["startupinfo"] = startupinfo

        else:

            # 非 Windows 平台建立独立 process group，
            # 便于超时时整组终止。
            popen_kwargs[
                "start_new_session"
            ] = True

        CodeBuddyClient._global_attempt_counter += 1

        attempt_number = (
            CodeBuddyClient
            ._global_attempt_counter
        )

        attempt_source = (
            self._detect_call_source()
        )

        if self.request_budget_guard is not None:
            self.request_budget_guard(
                "repair_or_reviewer",
                f"codebuddy-attempt-{attempt_number}")

        try:
            process = subprocess.Popen(
                command,
                **popen_kwargs
            )
            _registry = os.environ.get("UAT_PROCESS_REGISTRY", "").strip()
            if _registry:
                try:
                    from uat_services.process_identity import record_process
                    record_process(_registry, "codebuddy_cli", process.pid,
                                   attempt=os.environ.get("UAT_APP_RUN_ID", ""),
                                   run_id=os.environ.get("UAT_APP_RUN_ID", ""))
                except Exception:
                    pass
        except BaseException:
            if prompt_file_context is not None:
                prompt_file_context.cleanup()
            raise

        print(
            "[CodeBuddy] "
            f"Call Attempt #{attempt_number} "
            f"| Source: {attempt_source}"
        )

        print(
            "[CodeBuddy] "
            f"调用已启动，PID={process.pid}，"
            f"Hard Timeout={self.timeout} 秒"
        )

        print(
            "[CodeBuddy] "
            f"Prompt Chars={len(prompt)}, "
            f"Schema Chars={len(schema_text)}, "
            f"Setting Sources={self.setting_sources}, "
            f"Custom System Prompt={'YES' if self.system_prompt else 'NO'}"
        )

        try:

            stdout_text, stderr_text = (
                process.communicate(
                    input=prompt,
                    timeout=self.timeout
                )
            )

        except subprocess.TimeoutExpired as exc:

            print(
                "[CodeBuddy] "
                f"调用超过 {self.timeout} 秒，"
                "正在强制结束整个 CodeBuddy 进程树..."
            )

            self._terminate_process_tree(
                process
            )

            # 进程树结束后尽量收回剩余输出，
            # 但绝不再无限等待。
            try:
                stdout_text, stderr_text = (
                    process.communicate(
                        timeout=5
                    )
                )
            except Exception:
                stdout_text = ""
                stderr_text = ""

            # 超时不等于一定“没有结果”。
            # 某些 CLI / 网关会在模型已经写出完整 StructuredOutput 后，
            # 因尾部流未正常结束而继续挂住。这里先尝试本地恢复，
            # 恢复成功则直接使用，避免再次调用模型。
            recovered_result = (
                self
                ._recover_structured_from_raw_text(
                    stdout_text,
                    schema
                )
            )

            if recovered_result is not None:
                print(
                    "[CodeBuddy] "
                    "调用虽触发 Hard Timeout，但已从 stdout "
                    "成功恢复 Structured Output；不再重复调用模型。"
                )
                self._audit_skill_use(
                    raw_stdout=stdout_text, attempt_number=attempt_number,
                    call_source=attempt_source, outcome="timeout_recovered",
                )
                return recovered_result

            self._audit_skill_use(
                raw_stdout=stdout_text, attempt_number=attempt_number,
                call_source=attempt_source, outcome="timeout_no_result",
            )
            raise RuntimeError(
                "CodeBuddy 调用超时。"
                f"单次调用已超过 {self.timeout} 秒，"
                "系统已尝试强制结束 CodeBuddy 及其子进程树。"
            ) from exc

        finally:
            if prompt_file_context is not None:
                prompt_file_context.cleanup()

        return_code = (
            process.returncode
        )

        stdout_text = (
            stdout_text
            or ""
        )

        stderr_text = (
            stderr_text
            or ""
        )

        # =================================================
        # 5. 检查 CodeBuddy 是否执行成功
        # =================================================

        if return_code != 0:

            recovered_result = (
                self
                ._recover_structured_from_raw_text(
                    stdout_text,
                    schema
                )
            )

            if recovered_result is not None:
                print(
                    "[CodeBuddy] "
                    f"进程返回非 0（{return_code}），"
                    "但 stdout 中存在可恢复 Structured Output；"
                    "本次结果继续使用。"
                )
                self._audit_skill_use(
                    raw_stdout=stdout_text, attempt_number=attempt_number,
                    call_source=attempt_source, outcome="nonzero_exit_recovered",
                )
                return recovered_result

            self._audit_skill_use(
                raw_stdout=stdout_text, attempt_number=attempt_number,
                call_source=attempt_source, outcome="nonzero_exit_no_result",
            )
            self._raise_if_network_failure(stdout_text, stderr_text)
            raise RuntimeError(
                "CodeBuddy 调用失败。\n"
                f"Return Code: {return_code}\n"
                "STDOUT:\n"
                + self._truncate_diagnostic_text(
                    stdout_text
                )
                + "\nSTDERR:\n"
                + self._truncate_diagnostic_text(
                    stderr_text
                )
            )

        output = (
            stdout_text.strip()
        )

        if not output:
            self._audit_skill_use(
                attempt_number=attempt_number,
                call_source=attempt_source, outcome="empty_output",
            )
            self._raise_if_network_failure(stdout_text, stderr_text)
            raise RuntimeError(
                "CodeBuddy 没有返回内容。\n"
                f"STDERR:\n{stderr_text}"
            )

        # 流式取证必须由显式开关启用；完整的 Structured Output
        # 通过 Schema 验证后才继续返回，禁止仅凭 tool_use 视为成功。
        if self.output_format == "stream-json":
            stream_result = self._recover_structured_from_stream_json(output, schema)
            if stream_result is None:
                self._audit_skill_use(
                    raw_stdout=output, attempt_number=attempt_number,
                    call_source=attempt_source, outcome="stream_schema_incompatible",
                )
                raise RuntimeError(
                    "CodeBuddy stream-json 未返回可验证的最终 Structured Output。"
                    "为保护正式实验，请关闭 UAT_CODEBUDDY_SKILL_AUDIT_STREAM_JSON，"
                    "继续使用原 json 模式；不自动重试或切换模型。"
                )
            structured_result, response = stream_result
            self._log_usage(response)
            self._audit_skill_use(
                response=response, raw_stdout=output,
                attempt_number=attempt_number,
                call_source=attempt_source, outcome="cli_stream_json_returned",
            )
            return structured_result

        # =================================================
        # 6. 解析 JSON
        # =================================================

        try:
            response = json.loads(
                output
            )

        except json.JSONDecodeError as exc:

            recovered_result = (
                self
                ._recover_structured_from_raw_text(
                    output,
                    schema
                )
            )

            if recovered_result is not None:
                print(
                    "[CodeBuddy] "
                    "stdout 不是单一合法 JSON，但已从混合输出中"
                    "成功恢复 Structured Output。"
                )
                self._audit_skill_use(
                    raw_stdout=output, attempt_number=attempt_number,
                    call_source=attempt_source, outcome="mixed_json_recovered",
                )
                return recovered_result

            self._audit_skill_use(
                raw_stdout=output, attempt_number=attempt_number,
                call_source=attempt_source, outcome="invalid_json_no_result",
            )
            self._raise_if_network_failure(output, stderr_text)
            raise RuntimeError(
                "CodeBuddy 返回的不是合法 JSON。\n"
                "原始输出：\n"
                + self._truncate_diagnostic_text(
                    output
                )
                + "\nSTDERR：\n"
                + self._truncate_diagnostic_text(
                    stderr_text
                )
            ) from exc

        # =================================================
        # 6.1 记录本次真实模型调用 usage / cost
        #
        # 必须在 return structured_output 之前记录，
        # 否则 CodeBuddy 返回中的 metadata 会丢失。
        # =================================================

        self._log_usage(
            response
        )

        # 仅旁路追加 Skills 调用审计，不改变原调用和返回值。
        self._audit_skill_use(
            response=response, attempt_number=attempt_number,
            call_source=attempt_source, outcome="cli_json_returned",
        )

        # =================================================
        # 7. 兼容提取 Structured Output
        #
        # 只修改返回 JSON 的解析兼容性。
        # 调用命令、usage、timeout、进程管理均保持不变。
        # =================================================

        structured_result = (
            self._extract_structured_candidate(
                response,
                schema
            )
        )

        if structured_result is not None:
            return structured_result

        # =================================================
        # 8. 没找到符合当前 Schema 的结构化结果
        # =================================================

        self._raise_if_network_failure(
            json.dumps(response, ensure_ascii=False, default=str), stderr_text
        )
        raise RuntimeError(
            "CodeBuddy 已返回合法 JSON，"
            "但没有找到符合当前 JSON Schema 顶层结构的结果。\n"
            "已尝试兼容 structured_output / structuredOutput / result / "
            "output / final_output / response / data / payload / body / "
            "content / message / text / value / arguments / json、"
            "顶层直接结果、嵌套事件数组、JSON 字符串、"
            "Markdown JSON code fence 和多层编码 JSON。\n"
            "完整返回（超长内容会截断）：\n"
            + self._truncate_diagnostic_text(
                json.dumps(
                    response,
                    ensure_ascii=False,
                    indent=2,
                    default=str
                )
            )
        )
