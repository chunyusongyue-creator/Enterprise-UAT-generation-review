import copy
import hashlib
import json
import os
import sys
import threading
from datetime import datetime
from pathlib import Path

try:
    from dotenv import load_dotenv as _uat_load_dotenv
    _uat_load_dotenv(Path(__file__).resolve().parent / '.env', override=False)
except (ImportError, OSError):
    pass

# Shared clients are per-process; this lock prevents two Runs from temporarily
# installing different Issue budgets on the same underlying client.
_ISSUE_CLIENT_GUARD_LOCK = threading.Lock()


def _bind_formal_case_evidence(records, requirements):
    """Bind a case to a formal Base AC only when its expected result contains
    that exact AC text.  This is deterministic Python content verification, not
    a model claim and not a fabricated post-hoc PASS.
    """
    import re as _evidence_re
    reqs = requirements.get('requirements') if isinstance(
        requirements, dict) else requirements
    by_id = {}
    for requirement in reqs or []:
        if isinstance(requirement, dict):
            rid = str(requirement.get('requirement_id') or '')
            acs = requirement.get('acceptance_criteria') or (
                requirement.get('Acceptance Criteria') or [])
        else:
            rid = str(getattr(requirement, 'requirement_id', '') or '')
            acs = getattr(requirement, 'acceptance_criteria', []) or []
        by_id[rid] = (requirement, acs)
    for record in records or []:
        if not isinstance(record, dict):
            continue
        rid = str(record.get('requirement_id') or '')
        requirement, acs = by_id.get(rid, (None, []))
        if isinstance(acs, dict):
            acs = [acs]
        ref = str(record.get('ac_ref') or '').strip()
        match = _evidence_re.search(r'第\s*(\d+)\s*条', ref)
        if not match:
            continue
        index = int(match.group(1)) - 1
        if not (0 <= index < len(acs)):
            continue
        ac = acs[index]
        if isinstance(ac, dict):
            ac_text = str(ac.get('text') or ac.get('description') or '')
        else:
            ac_text = str(ac or '')
        expected = str(record.get('expected_result') or '')
        if not ac_text.strip() or ac_text.strip() not in expected:
            continue
        record['evidence_quote'] = ac_text.strip()
        record['evidence_stage'] = 'DETERMINISTIC_CASE_CONTENT_MATCH'
        record['acceptance_criterion_id'] = f'{rid}|AC|{index + 1}'
    return records

# =========================================================
# Windows UTF-8 输出兼容
# =========================================================

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(
        encoding="utf-8",
        errors="replace"
    )

if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(
        encoding="utf-8",
        errors="replace"
    )

from bank_uat.coverage_feedback import run_coverage_feedback
from bank_uat.repair_history import (
    build_case_repair_history,
    case_fingerprint,
)
from bank_uat.issue_controller import (
    evaluate_escalation_eligibility,
    evaluate_second_repair_eligibility,
)
from bank_uat.issue_budget import IssueRequestBudget
from bank_uat.formal_evidence import (
    build_formal_evidence_registry,
    refs_from_tool_trace,
    verify_formal_evidence_refs,
)
from bank_uat.final_gate import (
    evaluate_final_gate,
    write_final_gate,
)
from src.document.document_parser import (
    DocumentParser,
    DocumentParseError
)
from src.requirements.requirement_extractor import (
    RequirementExtractor
)
from src.requirements.ai_requirement_extractor import (
    AIRequirementExtractor
)
from src.requirements.validator import (
    RequirementValidator
)
from src.llm.client_factory import create_llm_client, normalize_backend
from src.llm.model_registry import get_api_model_config
from src.llm.runtime_timeout_manager import (
    RuntimeTimeoutManager
)
from src.generation.ai_test_case_generator import (
    AITestCaseGenerator
)
from src.generation.ai_test_case_generator_h1_Hy4 import (
    AITestCaseGeneratorH1
)
from src.generation.ai_test_case_generator_h2_Hy4 import (
    AITestCaseGeneratorH2
)
from src.generation.ai_test_case_generator_h3_Hy4 import (
    AITestCaseGeneratorH3
)
# GLM's former H4 and DeepSeek's former H2 are now stored in their H1 files.
# Allow either the original class names or renamed H1 class names in those files.
from src.generation import ai_test_case_generator_h1_DeepSeek as _deepseek_h1_module
from src.generation import ai_test_case_generator_h1_GLM53 as _glm_h1_module
from src.generation.ai_test_case_generator_h2_GLM53 import (
    AITestCaseGeneratorH2GLM53
)
from src.generation.ai_test_case_generator_h3_GLM53 import (
    AITestCaseGeneratorH3GLM53
)
from src.review.ai_test_case_reviewer import (
    AITestCaseReviewer
)
from src.graph.uat_workflow import (
    _normalize_ac_batch_references,
    build_final_ac_coverage,
    merge_gap_report_with_generator_gaps,
    normalize_generator_requirement_gaps,
    build_uat_workflow,
    run_requirement_extraction_with_timeout
)
from src.analysis.coverage_analyzer import (
    CoverageAnalyzer
)
from src.analysis.traceability_builder import (
    TraceabilityBuilder
)
from src.export.excel_exporter import (
    ExcelExporter
)
from src.models.requirement import (
    Requirement
)

# Passive experiment capture: no changes to Agent prompts or the workflow.
from src.utils.experiment_logging import (
    now as _exp_now, log_offsets as _exp_log_offsets,
    save_json as _exp_save_json, code_fingerprints as _exp_fingerprints,
    save_generation_metrics as _exp_save_generation_metrics,
    digest_file as _exp_digest_file,
)


# =========================================================
# 配置
# =========================================================

DEFAULT_FILE_PATH = (
    "data/input/"
    "01_GPT生成的原始业务需求_个人消费贷款申请系统.docx"
)

resume_run_id = ""

if "--resume-run" in sys.argv:
    try:
        resume_index = sys.argv.index("--resume-run")
        resume_run_id = str(
            sys.argv[resume_index + 1]
        ).strip()
    except (ValueError, IndexError):
        resume_run_id = ""


def _cli_option_value(
    option_name
):
    """读取简单的命令行 option value，不改变现有 CLI 行为。"""
    try:
        option_index = sys.argv.index(
            option_name
        )
    except ValueError:
        return ""

    value_index = option_index + 1

    if value_index >= len(sys.argv):
        return ""

    value = str(
        sys.argv[value_index]
    ).strip()

    if not value or value.startswith("--"):
        return ""

    return value


# 正式生成固定执行 AI 语义增强，禁止外部 Enhanced / Base Direct 绕过。
if "--enhanced-requirements" in sys.argv or "--use-base-requirements" in sys.argv:
    raise RuntimeError("正式生成必须执行 AI Requirement Enhancement；不支持外部 Enhanced 或 Base Direct 参数。")

generator_prompt_version = (
    _cli_option_value(
        "--generator-version"
    )
    or "H0"
).strip().upper()

if generator_prompt_version not in {
    "H0",
    "H1",
    "H2",
    "H3",
    "H4",
}:
    raise RuntimeError(
        "--generator-version 仅支持 H0、H1、H2、H3 或 H4，"
        f"当前值：{generator_prompt_version}"
    )

# Choose prompt family by the actual model forwarded from the web UI.
# Never apply an HY4-specific prompt to another generation model.
# The old CLI environment variable remains a supported fallback.
selected_llm_backend = normalize_backend(os.environ.get("UAT_LLM_BACKEND"))
selected_generation_model = (
    os.environ.get("UAT_MODEL_FAMILY")
    or os.environ.get("UAT_CODEBUDDY_MODEL", "")
).strip().lower()
if selected_llm_backend == "direct_api":
    get_api_model_config(selected_generation_model)  # Fail early for unknown models.

# BANK_V1 is a separate opt-in run configuration, not a replacement for H0-H4.
bank_v1_enabled = os.environ.get("UAT_BANK_V1_ENABLED", "0") == "1"
bank_v1_react_enabled = (bank_v1_enabled and os.environ.get("UAT_BANK_V1_REACT_ENABLED", "0") == "1")
if bank_v1_enabled and not (selected_llm_backend == "direct_api" and selected_generation_model in
                            {"hy4-preview", "glm-5.3", "deepseek-v4.1-flash"}):
    raise RuntimeError("BANK_V1 仅支持本项目已配置的三种 Direct API 模型，CLI 原线路不变。")
if bank_v1_react_enabled and selected_generation_model not in {"hy4-preview", "glm-5.3", "deepseek-v4.1-flash"}:
    raise RuntimeError("BANK_V1 ReAct 只能使用本次选择的三种 Direct API 模型，不允许跨模型替代。")
if selected_generation_model == "deepseek-v4.1-flash":
    if generator_prompt_version not in {"H0", "H1", "H2"}:
        raise RuntimeError("DeepSeek supports only H0, H1 and H2 generator prompts")
    if generator_prompt_version == "H2":
        from src.generation.ai_test_case_generator_h2_DeepSeek import (
            AITestCaseGeneratorH2DeepSeek as GeneratorClass
        )
    elif generator_prompt_version == "H1":
        GeneratorClass = (
            getattr(_deepseek_h1_module, "AITestCaseGeneratorH1DeepSeek", None)
            or getattr(_deepseek_h1_module, "AITestCaseGeneratorH2DeepSeek", None)
        )
        if GeneratorClass is None:
            raise RuntimeError("DeepSeek H1 file is missing its Generator class")
    else:
        GeneratorClass = AITestCaseGenerator
elif selected_generation_model == "glm-5.3":
    if generator_prompt_version not in {"H0", "H1", "H2", "H3"}:
        raise RuntimeError("GLM-5.3 supports only H0, H1, H2 and H3 generator prompts")
    if generator_prompt_version == "H3":
        GeneratorClass = AITestCaseGeneratorH3GLM53
    elif generator_prompt_version == "H2":
        GeneratorClass = AITestCaseGeneratorH2GLM53
    elif generator_prompt_version == "H1":
        GeneratorClass = (
            getattr(_glm_h1_module, "AITestCaseGeneratorH1GLM53", None)
            or getattr(_glm_h1_module, "AITestCaseGeneratorH4GLM53", None)
        )
        if GeneratorClass is None:
            raise RuntimeError("GLM-5.3 H1 file is missing its Generator class")
    else:
        GeneratorClass = AITestCaseGenerator
else:
    # HY4 keeps H0-H4; H4 is loaded from its existing H4 module only when selected.
    if generator_prompt_version == "H4":
        from src.generation.ai_test_case_generator_h4_Hy4 import (
            AITestCaseGeneratorH4 as GeneratorClass
        )
    elif generator_prompt_version == "H3":
        GeneratorClass = AITestCaseGeneratorH3
    elif generator_prompt_version == "H2":
        GeneratorClass = AITestCaseGeneratorH2
    elif generator_prompt_version == "H1":
        GeneratorClass = AITestCaseGeneratorH1
    else:
        GeneratorClass = AITestCaseGenerator

# =========================================================
# 路由一致性校验（fail closed）
#
# 网站选择的「模型 + H 版本」必须与 src/llm/model_registry.py 的路由表
# 完全一致；不一致就直接报错，绝不静默用错模型或错误的 Generator。
# =========================================================
try:
    from src.llm.model_registry import (
        get_generator_prompt_class_name,
        get_api_model_config,
    )

    _expected_class_name = get_generator_prompt_class_name(
        selected_generation_model, generator_prompt_version)
    _actual_class_name = str(getattr(GeneratorClass, "__name__", ""))
    if _actual_class_name != _expected_class_name:
        raise RuntimeError(
            "模型/Prompt 路由不一致，已阻止生成："
            f"选择 {selected_generation_model} + {generator_prompt_version} "
            f"应使用 {_expected_class_name}，实际加载的是 {_actual_class_name}。"
            "请检查 ai_main.py 的分支与 model_registry.py 的路由表。"
        )
    _route_config = get_api_model_config(selected_generation_model)
    print(
        f"[Route] backend={selected_llm_backend} | model={selected_generation_model} "
        f"| prompt={generator_prompt_version} | class={_actual_class_name} "
        f"| provider={_route_config.provider} | endpoint={_route_config.base_url}"
        + (f" | fallback={_route_config.fallback_base_url}"
           if _route_config.fallback_base_url else " | fallback=NONE"),
        flush=True,
    )
except ValueError as _route_error:
    # 路由表未声明的版本（例如 HY4 的 H4）沿用原有行为，但留下日志。
    print(f"[Route] 未在路由表中声明，按原逻辑继续：{_route_error}", flush=True)

requirement_source_mode = "AUTO_ENHANCED"

file_arguments = []
skip_next = False

for argument in sys.argv[1:]:
    if skip_next:
        skip_next = False
        continue

    if argument in {
        "--resume-run",
        "--generator-version",
    }:
        skip_next = True
        continue

    if argument == "--use-base-requirements":
        continue

    file_arguments.append(
        argument
    )

file_path = (
    file_arguments[0]
    if file_arguments
    else DEFAULT_FILE_PATH
)

file_path = str(
    Path(file_path)
)

print(
    "本次输入文件：",
    file_path
)

print(
    "Requirement Source Mode：",
    requirement_source_mode
)

print(
    "Generator Prompt Version：",
    generator_prompt_version
)
print("[BANK_V1] Mode:", "ENABLED" if bank_v1_enabled else "DISABLED", flush=True)
print(f"[Pipeline Model Route] backend={selected_llm_backend} | model={selected_generation_model} "
      f"| generator_prompt={generator_prompt_version} | class={GeneratorClass.__name__}", flush=True)
print("[BANK_V1] Bounded ReAct:", "REQUESTED" if bank_v1_react_enabled else "DISABLED", flush=True)

# =========================================================
# 每次运行建立独立结果目录
#
# 示例：
# data/output/runs/20260913_142105/
# ├─ Requirements_Base.json
# ├─ Requirements_Enhanced.json
# ├─ generation_plan.json
# ├─ generation_batches/
# ├─ UAT_Initial.xlsx
# └─ UAT_Final.xlsx
#
# 这样不同实验运行不会互相覆盖。
# =========================================================

run_id = (
    resume_run_id
    or os.environ.get("UAT_APP_RUN_ID", "").strip()
    or datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )
)

run_output_dir = (
    Path("data")
    / "output"
    / "runs"
    / run_id
)

if resume_run_id and not (run_output_dir / "experiment_config.json").is_file():
    raise RuntimeError(
        f"Resume Run ID 不存在：{resume_run_id}；拒绝恢复其他 Run。")

run_output_dir.mkdir(
    parents=True,
    exist_ok=True
)

# Resume must use the same experiment mode as the original completed Batches.
# Check BEFORE logging's best-effort try/except so it cannot be suppressed.
if resume_run_id:
    _bank_resume_manifest = run_output_dir / "experiment_config.json"
    if not _bank_resume_manifest.is_file():
        raise RuntimeError(
            f"Resume Run ID 不存在或缺少 experiment_config：{resume_run_id}；"
            "拒绝恢复其他 Run。")
    if _bank_resume_manifest.is_file():
        _bank_resume_config = json.loads(_bank_resume_manifest.read_text(encoding="utf-8-sig"))
        _resume_actual = (
            str(_bank_resume_config.get("model") or "").lower(),
            str(_bank_resume_config.get("llm_backend") or "codebuddy_cli"),
            str(_bank_resume_config.get("generator_prompt_version") or "").upper(),
            bool(_bank_resume_config.get("bank_v1_enabled", False)),
            bool(_bank_resume_config.get("bank_v1_react_enabled", False)),
        )
        _resume_requested = (selected_generation_model, selected_llm_backend,
                             generator_prompt_version, bank_v1_enabled, bank_v1_react_enabled)
        if _resume_actual != _resume_requested:
            raise RuntimeError("续跑的模型 / Backend / Prompt 版本 / BANK_V1 / ReAct 与原 Run 不同；拒绝混用 Batch checkpoint。")
        _resume_input_digest = str(
            _bank_resume_config.get("input_sha256") or "").strip()
        _current_input_digest = str(_exp_digest_file(file_path) or "").strip()
        if _resume_input_digest and _current_input_digest != _resume_input_digest:
            raise RuntimeError(
                "续跑输入文档指纹与原 Run 不一致；拒绝复用 Batch checkpoint。")

# Audit-only Run ID: lets CodeBuddy Skills evidence identify the exact generation Run.
os.environ["UAT_RUN_ID"] = run_id

initial_output_path = (
    run_output_dir
    / "UAT_Initial.xlsx"
)

final_output_path = (
    run_output_dir
    / "UAT_Final.xlsx"
)

# Initial/Final are immutable baselines.  A Run ID with either baseline already
# present must not be silently regenerated or resumed into the same files.
# A terminal TECHNICAL_FAILURE/EXECUTION_FAILED run without an Excel baseline
# may be explicitly resumed after user action.  Completed Runs and Runs with
# exported baselines remain immutable.
_resume_failed_run = False
if resume_run_id and str(resume_run_id) == str(run_id):
    _resume_status_path = run_output_dir / "final_pipeline_status.json"
    if _resume_status_path.is_file() and not (
            initial_output_path.exists() or final_output_path.exists()):
        try:
            _resume_status = json.loads(
                _resume_status_path.read_text(encoding="utf-8-sig"))
            _resume_failed_run = str(
                _resume_status.get("pipeline_status") or "") in {
                    "TECHNICAL_FAILURE", "EXECUTION_FAILED",
                    "PAUSED_RESUMABLE"}
        except (OSError, ValueError, TypeError):
            _resume_failed_run = False

_protected_existing = [] if _resume_failed_run else [
    path for path in (
        initial_output_path,
        final_output_path,
        run_output_dir / "final_pipeline_status.json",
        run_output_dir / "excel_baseline_manifest.json",
        run_output_dir / "bank_v1" / "final_ac_coverage.json",
        run_output_dir / "enhancement_integrity" / "final_ac_coverage.json",
        run_output_dir / "bank_v1" / "enhancement_integrity_report.json",
        run_output_dir / "enhancement_integrity"
        / "enhancement_integrity_report.json",
        run_output_dir / "bank_v1" / "ac_identity_check.json",
    )
    if path.exists()
]
if _protected_existing:
    raise RuntimeError(
        f"Run ID 已存在受保护的历史产物：{run_id}；"
        f"拒绝覆盖（{', '.join(path.name for path in _protected_existing)}）。"
        "请使用新的 Run ID 或人工修订版本。")

base_requirements_output_path = (
    run_output_dir
    / "Requirements_Base.json"
)

enhanced_requirements_output_path = (
    run_output_dir
    / "Requirements_Enhanced.json"
)

print(
    "本次运行 ID：",
    run_id
)

if resume_run_id:
    print(
        "[Pipeline Resume] 继续已有 Run，成功 Batch 将读取 checkpoint 并跳过：",
        resume_run_id,
    )

print(
    "本次结果目录：",
    run_output_dir
)

# Per-run experiment manifest is immutable on resume (existing run ID).


_exp_started_at = _exp_now()
_exp_log_start = _exp_log_offsets()
_exp_pipeline_completed = False
_exp_error = ""
try:
    _exp_manifest_path = run_output_dir / "experiment_config.json"
    if not _exp_manifest_path.exists():
        import inspect as _exp_inspect
        _exp_prompt_source = _exp_inspect.getfile(GeneratorClass)
        # Snapshot the actual input document: uploaded filenames can be reused later.
        _exp_input_snapshot = None
        try:
            import shutil as _exp_shutil
            _exp_input_original = Path(file_path)
            if _exp_input_original.is_file():
                _exp_input_snapshot_dir = run_output_dir / "input_document"
                _exp_input_snapshot_dir.mkdir(parents=True, exist_ok=True)
                _exp_input_dest = _exp_input_snapshot_dir / _exp_input_original.name
                if not _exp_input_dest.exists():
                    _exp_shutil.copy2(_exp_input_original, _exp_input_dest)
                _exp_input_snapshot = str(_exp_input_dest)
        except OSError as _exp_copy_exc:
            print("[Experiment Logging] original input copy unavailable:", _exp_copy_exc)
        _exp_save_json(_exp_manifest_path, {
            "run_id": run_id, "started_at": _exp_started_at,
            "model": selected_generation_model or None,
            "model_identity_source": "UAT_MODEL_FAMILY" if selected_llm_backend == "direct_api" else "UAT_CODEBUDDY_MODEL",
            "llm_backend": selected_llm_backend,
            "api_model_id": (get_api_model_config(selected_generation_model).api_model
                             if selected_llm_backend == "direct_api" else None),
            "generator_prompt_version": generator_prompt_version,
            "bank_v1_enabled": bank_v1_enabled,
            "bank_v1_react_enabled": bank_v1_react_enabled,
            "generator_class": GeneratorClass.__name__,
            "generator_prompt_sha256": __import__("hashlib").sha256(
                str(GeneratorClass.SYSTEM_PROMPT).encode("utf-8")
            ).hexdigest(),
            "generator_source_file": str(Path(_exp_prompt_source).resolve().relative_to(Path(__file__).resolve().parent))
            if Path(_exp_prompt_source).resolve().is_relative_to(Path(__file__).resolve().parent)
            else str(_exp_prompt_source),
            "generator_source_sha256": _exp_digest_file(_exp_prompt_source),
            "source_requirement_mode": requirement_source_mode,
            "generator_setting_sources": "local", "reviewer_setting_sources": "project",
            "enhancement_setting_sources": "user",
            "input_file_name": Path(file_path).name,
            "input_document_snapshot": _exp_input_snapshot,
            "input_sha256": _exp_digest_file(file_path),
            "code_and_skill_fingerprints": _exp_fingerprints(),
            "note": "Request model and prompt identity are recorded; Skills execution requires separate audit evidence.",
        })
except Exception as _exp_exc:
    print("[Experiment Logging] config snapshot unavailable:", _exp_exc)

# Actual source/prompt identities shown in the existing live pipeline logs.
# These are provenance labels, never fabricated claims that the CLI loaded a Skill.
def _bank_v1_file_provenance(stage, obj):
    import hashlib
    import inspect
    try:
        source = Path(inspect.getfile(obj)).resolve()
        relative = str(source.relative_to(Path(__file__).resolve().parent)) if source.is_relative_to(Path(__file__).resolve().parent) else str(source)
        fingerprint = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
        print(f"[Pipeline Files] {stage} (configured source): {relative} | sha256[:16]={fingerprint}", flush=True)
    except (OSError, TypeError, ValueError) as exc:
        print(f"[Pipeline Files] {stage}: unable to determine source ({type(exc).__name__})", flush=True)


def _bank_v1_prompt_provenance(stage, cls, *, version=None):
    import hashlib
    value = getattr(cls, "SYSTEM_PROMPT", None)
    if isinstance(value, str) and value:
        fingerprint = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
        print(f"[Pipeline Prompts] {stage}: {version or 'class SYSTEM_PROMPT'} | sha256[:16]={fingerprint} | length={len(value)}", flush=True)
    else:
        print(f"[Pipeline Prompts] {stage}: built by its own implementation (no class SYSTEM_PROMPT exposed)", flush=True)


class _PipelinePromptAuditClient:
    """Only hashes the actual structured request; forwards untouched bytes/Schema.

    Used for the original non-BANK_V1 baseline too. No extra API calls.
    """
    def __init__(self, client, stage):
        self._client, self.stage = client, stage

    @property
    def timeout(self):
        return self._client.timeout

    @timeout.setter
    def timeout(self, value):
        self._client.timeout = value

    def generate_structured(self, prompt, schema):
        import hashlib
        raw = str(prompt)
        print(f"[Pipeline Prompts] {self.stage} actual request "
              f"| model={selected_generation_model} | prompt_version={generator_prompt_version if self.stage == 'Generator' else 'dynamic'} "
              f"| sha256[:16]={hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]} "
              f"| chars={len(raw)} | forwarded_unchanged=True", flush=True)
        return self._client.generate_structured(prompt, schema)

    def __getattr__(self, name):
        return getattr(self._client, name)


print("[Pipeline Files] Document:", file_path, flush=True)
for _label, _cls in (("Parser", DocumentParser),
                     ("Python Requirement Extraction", RequirementExtractor),
                     ("AI Requirement Enhancement", AIRequirementExtractor),
                     ("Requirement Validator", RequirementValidator),
                     ("Adaptive Timeout", RuntimeTimeoutManager),
                     ("Generator", GeneratorClass),
                     ("LangGraph Orchestrator", build_uat_workflow),
                     ("Reviewer", AITestCaseReviewer),
                     ("Coverage Analyzer", CoverageAnalyzer),
                     ("Traceability Builder", TraceabilityBuilder),
                     ("Excel Exporter", ExcelExporter),
                     ("Experiment Logging", _exp_save_generation_metrics),
                     ("Model Config", get_api_model_config)):
    _bank_v1_file_provenance(_label, _cls)
for _label, _cls, _ver in (("AI Requirement Enhancement", AIRequirementExtractor, None),
                            ("Generator", GeneratorClass, generator_prompt_version),
                            ("Reviewer", AITestCaseReviewer, None)):
    _bank_v1_prompt_provenance(_label, _cls, version=_ver)
if selected_llm_backend == "direct_api":
    from src.llm.direct_api_client import DirectAPIClient
    _bank_v1_file_provenance("LLM API Client", DirectAPIClient)
else:
    from src.llm.codebuddy_client import CodeBuddyClient
    _bank_v1_file_provenance("LLM CLI Client", CodeBuddyClient)
if bank_v1_enabled:
    from bank_uat.integration import prepare_bank_v1, BankV1GeneratorClient, BankV1ReviewerClient
    from bank_uat.knowledge import load_knowledge
    from bank_uat.react import BoundedBankReAct, is_resumable_react_trace
    from bank_uat.validation import validate_cases, audit_case_evidence
    from bank_uat.integration import bank_v1_case_records, BankV1AuditClient
    import bank_uat.knowledge as _bank_knowledge
    import bank_uat.planner as _bank_planner
    import bank_uat.validation as _bank_validator
    import bank_uat.react as _bank_react
    import bank_uat.integration as _bank_integration
    for _label, _module in (("BANK_V1 synthetic knowledge", _bank_knowledge),
                             ("BANK_V1 Scenario Planner", _bank_planner),
                             ("BANK_V1 Validator", _bank_validator),
                             ("BANK_V1 ReAct", _bank_react),
                             ("BANK_V1 Generator/Reviewer adapter", _bank_integration)):
        _bank_v1_file_provenance(_label, _module)
    print("[Pipeline Files] BANK_V1 synthetic catalogue:",
          str((Path(_bank_knowledge.__file__).resolve().parent / 'data' / 'synthetic_boc_knowledge.json')),
          '| authority=RISK_HINT_ONLY; not official BOC policy', flush=True)
    print("[Pipeline Prompts] BANK_V1 context: bank_uat/planner.py::render_generator_context",
          '| requirement evidence overrides all synthetic data', flush=True)
    print("[Pipeline Prompts] BANK_V1 ReAct system/user prompts: bank_uat/react.py::BoundedBankReAct.run",
          '| used only when ReAct is requested; actual API calls separately logged', flush=True)

from bank_uat.integration import save_bank_v1_json

# =========================================================
# 指定本次测试的 Requirement
#
# None = 处理全部有效 Requirement
#
# Adaptive Batch 模式下如果指定部分 Requirement，
# LangGraph 仍只 invoke 一次；Generator 会根据这些 Requirement
# 的复杂度自动规划初始 Batch，并在失败时递归缩小。
# =========================================================

TEST_REQUIREMENT_IDS = None


# 整批自动重生成关闭
MAX_RETRY = 0

# Reviewer Agent 发现问题时，
# 最多执行 2 轮 Selective Repair：
# rewrite / delete / manual_review
MAX_SELECTIVE_RETRY = 3

# AI Agent 如果因为真正的 TIMEOUT 失败，
# 允许当前调用自动重试 1 次。
#
# 正常历史 timeout：
#   相似成功历史耗时中位数 × 1.3
#
# TIMEOUT 后：
#   失败历史继续记录，但不抬高下一次新 Pipeline 的 baseline；
#   仅对当前调用临时使用 current timeout × 1.5 重试 1 次。
#
# 同一 Batch 的可恢复失败会先提高 timeout 后重试：
# - TIMEOUT / Schema / Empty Output / Model Output：
#   先提高 timeout 原失败 Batch 重试；仍失败再递归缩小
# - 已成功 Batch 通过 checkpoint/resume 跳过，不重复调用
# - 认证 / 权限 / CLI 配置等 Fatal Error：不无限重试
MAX_TIMEOUT_RETRY = 1


# =========================================================
# 基于历史记录的自适应 Timeout
#
# 历史文件：
# data/output/agent_timing_history.jsonl
#
# - Requirement Extraction / Generator：
#   按 Requirement 数量 + 文本长度 + 语义字段 +
#   Business Rules + Exception Scenarios + Cross-Requirement
#   引用等计算 complexity_units，再结合成功历史估算
#
# - Reviewer：
#   主要按当前 Test Case 数量估算
#
# - Selective Repair：
#   每次真实 CodeBuddy 调用只重写 1 条 Test Case，
#   单次历史记录 rewrite_count=1；仍保留原有机制。
#
# 历史不足时不会退回一个过小的固定值，
# 而是使用 RuntimeTimeoutManager 内置的规模 fallback。
#
# Timing Profile：
# 当前 Prompt / Skills / Workflow 升级后使用新的 profile，
# 旧 agent_timing_history.jsonl 仍保留用于审计，但不会参与
# 新版本 SUCCESS baseline，避免旧版耗时把新版本 timeout 压低。
# =========================================================

TIMING_PROFILE_VERSION = "2026-10-prompt-aware-resilient-v5"

timeout_manager = RuntimeTimeoutManager(
    timing_profile_version=TIMING_PROFILE_VERSION
)


def requirement_to_snapshot_dict(
    requirement
):
    """
    将 Requirement 对象保存为稳定、可复用的 JSON 结构。

    只保存 Requirement 的业务字段，不保存 Python 内部状态。
    """
    fields = (
        "requirement_id",
        "title",
        "description",
        "requirement_type",
        "user_roles",
        "preconditions",
        "business_process",
        "business_rules",
        "inputs",
        "outputs",
        "normal_scenarios",
        "exception_scenarios",
        "acceptance_criteria",
        "source_section",
    )

    return {
        field: getattr(
            requirement,
            field,
            None,
        )
        for field in fields
    }


def save_run_json(path, payload):
    """Atomically save a run audit artifact without touching source files."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + ".tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_requirement_snapshot(
    requirements,
    output_path,
    stage
):
    """
    保存本次 run 使用的 Requirement 快照。
    """
    payload = {
        "run_id": run_id,
        "stage": stage,
        "count": len(
            requirements
        ),
        "requirements": [
            requirement_to_snapshot_dict(
                requirement
            )
            for requirement in requirements
        ],
    }

    with Path(
        output_path
    ).open(
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            payload,
            file,
            ensure_ascii=False,
            indent=2,
            default=str,
        )

    print(
        f"✅ Requirement 快照已保存：{output_path}"
    )


def _uat_requirement_languages(requirements):
    """Per-requirement language from the authoritative Base text."""
    try:
        from src.uat_chat.prompts import requirement_languages
        items = []
        for item in requirements or []:
            if isinstance(item, dict):
                items.append(item)
            else:
                items.append({
                    "requirement_id": getattr(item, "requirement_id", ""),
                    "description": getattr(item, "description", ""),
                })
        return requirement_languages(items)
    except Exception as exc:  # noqa: BLE001 - never block generation
        print("[Language] requirement_languages unavailable:", exc, flush=True)
        return {}


def _skills_for_agent(agent: str):
    from src.llm.skill_loader import skills_for_agent
    return skills_for_agent(agent)


def _uat_merge_clarifications_into_requirements(requirements, by_requirement):
    """Apply approved human clarifications to the Clarified AC set.

    ADD_NEW_AC appends a real Acceptance Criterion; SUPPLEMENT_EXISTING_AC
    merges the payload into the target AC's effective text while keeping the
    Base AC identity. Requirements_Base.json is written before this runs, so the
    Base file is never modified.
    """
    merged = 0
    for requirement in requirements or []:
        rid = str(getattr(requirement, "requirement_id", "") or "")
        answers = (by_requirement or {}).get(rid) or []
        if not answers:
            continue
        block = "\n\n【业务澄清（人工确认，来自本 Run 的补充问答）】"
        for answer in answers:
            if not isinstance(answer, dict):
                continue
            text = str(answer.get("answer") or "").strip()
            if text:
                block += "\n- " + text
            action = str(answer.get("clarification_action")
                         or "SUPPLEMENT_EXISTING_AC")
            target = str(answer.get("target_formal_ac_id")
                         or answer.get("formal_ac_id") or "")
            acs = list(getattr(requirement, "acceptance_criteria", []) or [])
            if text and action == "ADD_NEW_AC":
                acs.append(text)
                setattr(requirement, "acceptance_criteria", acs)
            elif text and action == "SUPPLEMENT_EXISTING_AC" and target:
                try:
                    index = int(target.rsplit("::AC:", 1)[1])
                except (IndexError, ValueError):
                    index = 0
                if 1 <= index <= len(acs):
                    acs[index - 1] = str(acs[index - 1]) + " [" + text + "]"
                    setattr(requirement, "acceptance_criteria", acs)
        setattr(requirement, "description",
                (str(getattr(requirement, "description", "") or "")
                 + block).strip())
        merged += 1
    return merged


def load_external_enhanced_requirements(
    base_requirements,
    json_path
):
    """
    读取用户可选上传的 Requirements_Enhanced.json。

    公平性原则：
    - Requirement ID / title / description / source_section 仍以
      当前业务需求文档经 Python 提取出的 Base Requirement 为准；
    - 上传的 Enhanced 文件只提供语义增强字段作为生成参考；
    - Requirement 数量与 ID 必须与当前 Base Requirement 完全一致。
    """
    enhanced_path = Path(
        json_path
    )

    if not enhanced_path.exists():
        raise RuntimeError(
            "找不到上传的 Requirements_Enhanced.json："
            f"{enhanced_path}"
        )

    with enhanced_path.open(
        "r",
        encoding="utf-8-sig",
    ) as file:
        payload = json.load(
            file
        )

    if isinstance(payload, list):
        enhanced_items = payload
    elif isinstance(payload, dict):
        enhanced_items = payload.get(
            "requirements"
        )
    else:
        enhanced_items = None

    if not isinstance(
        enhanced_items,
        list,
    ):
        raise RuntimeError(
            "Requirements_Enhanced.json 缺少 requirements list。"
        )

    enhanced_by_id = {}

    for item in enhanced_items:
        if not isinstance(item, dict):
            continue

        requirement_id = str(
            item.get(
                "requirement_id",
                "",
            )
            or ""
        ).strip()

        if not requirement_id:
            continue

        if requirement_id in enhanced_by_id:
            raise RuntimeError(
                "Requirements_Enhanced.json 存在重复 Requirement ID："
                f"{requirement_id}"
            )

        enhanced_by_id[
            requirement_id
        ] = item

    base_requirement_ids = [
        requirement.requirement_id
        for requirement in base_requirements
    ]

    enhanced_requirement_ids = list(
        enhanced_by_id.keys()
    )

    if (
        len(enhanced_requirement_ids)
        != len(base_requirement_ids)
        or set(enhanced_requirement_ids)
        != set(base_requirement_ids)
    ):
        missing_ids = sorted(
            set(base_requirement_ids)
            - set(enhanced_requirement_ids)
        )
        extra_ids = sorted(
            set(enhanced_requirement_ids)
            - set(base_requirement_ids)
        )

        raise RuntimeError(
            "上传的 Enhanced Requirement 与当前业务需求文档不一致。"
            f" Missing={missing_ids}; Extra={extra_ids}"
        )

    merged_requirements = []

    for base in base_requirements:
        item = enhanced_by_id[
            base.requirement_id
        ]

        def _list_value(
            field_name,
            fallback
        ):
            value = item.get(
                field_name,
                fallback,
            )
            return (
                list(value)
                if isinstance(value, list)
                else list(fallback or [])
            )

        merged_requirements.append(
            Requirement(
                requirement_id=(
                    base.requirement_id
                ),
                title=base.title,
                description=base.description,
                requirement_type=(
                    str(
                        item.get(
                            "requirement_type",
                            "",
                        )
                        or ""
                    ).strip()
                    or base.requirement_type
                ),
                user_roles=_list_value(
                    "user_roles",
                    base.user_roles,
                ),
                preconditions=_list_value(
                    "preconditions",
                    base.preconditions,
                ),
                business_process=_list_value(
                    "business_process",
                    base.business_process,
                ),
                business_rules=_list_value(
                    "business_rules",
                    base.business_rules,
                ),
                inputs=_list_value(
                    "inputs",
                    base.inputs,
                ),
                outputs=_list_value(
                    "outputs",
                    base.outputs,
                ),
                normal_scenarios=_list_value(
                    "normal_scenarios",
                    base.normal_scenarios,
                ),
                exception_scenarios=_list_value(
                    "exception_scenarios",
                    base.exception_scenarios,
                ),
                acceptance_criteria=_list_value(
                    "acceptance_criteria",
                    base.acceptance_criteria,
                ),
                source_section=(
                    base.source_section
                ),
            )
        )

    return merged_requirements


try:

    # =====================================================
    # 1. Document Parsing
    # =====================================================

    print(
        "===== LangGraph Batch AI UAT Generation Pipeline ====="
    )

    parser = DocumentParser()

    text = parser.parse(
        file_path
    )

    print(
        "文档解析成功：",
        parser.get_document_name(
            file_path
        )
    )

    # =====================================================
    # 2. Python Requirement Extraction
    #
    # 先由 Python 进行确定性的 Requirement 初步识别，
    # 负责建立基础 Requirement 结构和 Requirement ID。
    # =====================================================

    base_requirements = (
        RequirementExtractor.extract(
            text,
            allow_ai_fallback=False,
        )
    )

    print(
        "Python 初步提取 Requirement 数量：",
        len(base_requirements)
    )

    if not base_requirements:

        raise RuntimeError(
            "未从文档中识别到任何 Requirement，"
            "请检查文档内容或 RequirementExtractor。"
        )

    save_requirement_snapshot(
        requirements=base_requirements,
        output_path=base_requirements_output_path,
        stage="python_base",
    )
    # ---- Requirement language map (authoritative Base text only) ----
    # Persisted once for this Run; Resume reads it back. Never UI-derived.
    _REQ_LANGS = {}
    try:
        _lang_cfg_path = run_output_dir / "experiment_config.json"
        if _lang_cfg_path.is_file():
            _lang_cfg = json.loads(_lang_cfg_path.read_text(encoding="utf-8"))
            if isinstance(_lang_cfg, dict):
                _REQ_LANGS = dict(_lang_cfg.get("requirement_languages") or {})
    except Exception as _lang_exc:  # noqa: BLE001
        print("[Language] read saved map failed:",
              type(_lang_exc).__name__, flush=True)
    if not _REQ_LANGS:
        try:
            from src.uat_chat.prompts import requirement_languages as _rl
            _REQ_LANGS = _rl([
                {"requirement_id": str(getattr(item, "requirement_id", "") or ""),
                 "description": str(getattr(item, "description", "") or "")}
                for item in (base_requirements or [])])
        except Exception as _lang_exc:  # noqa: BLE001
            print("[Language] detect failed:",
                  type(_lang_exc).__name__, flush=True)
            _REQ_LANGS = {}
    print("[Language] requirement_languages =", _REQ_LANGS, flush=True)
    if _REQ_LANGS:
        try:
            _lang_cfg_path = run_output_dir / "experiment_config.json"
            if _lang_cfg_path.is_file():
                _lang_cfg = json.loads(_lang_cfg_path.read_text(encoding="utf-8"))
                if (isinstance(_lang_cfg, dict)
                        and _lang_cfg.get("requirement_languages") != _REQ_LANGS):
                    _lang_cfg["requirement_languages"] = dict(_REQ_LANGS)
                    _lang_cfg_path.write_text(
                        json.dumps(_lang_cfg, ensure_ascii=False, indent=2),
                        encoding="utf-8")
                    print("[Language] requirement_languages saved", flush=True)
        except Exception as _lang_exc:  # noqa: BLE001
            print("[Language] persist failed:",
                  type(_lang_exc).__name__, flush=True)


    # =====================================================
    # 2.4 人工补充的业务澄清（先问后生成）
    #
    # 用户在工作台补充的答复在这里并入“本次增强/生成用的需求上下文”：
    # 原始 Requirements_Base.json 已在上方保存，不会被改写。
    # =====================================================
    _clar_merged = 0
    _clar_by_requirement = {}
    _clar_report = {"accepted": 0, "rejected": 0, "reasons": []}
    _clarifications_env = os.environ.get("UAT_CLARIFICATIONS_PATH", "").strip()
    if _clarifications_env:
        _clar_path = Path(_clarifications_env)
        _clar_payload = {}
        if _clar_path.is_file():
            try:
                _clar_payload = json.loads(_clar_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeError):
                _clar_payload = {}
        # 数据安全：只接受与本份需求同一指纹、同一 Requirement 集合的澄清。
        from bank_uat.clarifications import filter_clarifications
        try:
            _current_sha = _exp_digest_file(file_path)
        except (OSError, ValueError, TypeError):
            _current_sha = ""
        _clar_by_requirement, _clar_report = filter_clarifications(
            _clar_payload,
            input_sha256=_current_sha,
            requirement_ids=[str(getattr(item, "requirement_id", "") or "")
                             for item in base_requirements],
            run_id=os.environ.get("UAT_APP_RUN_ID", "").strip())
        if _clar_report["rejected"] or _clar_report["reasons"]:
            print("[Clarification] 安全过滤：", _clar_report,
                  "| doc_sha256=" + str(_current_sha)[:16], flush=True)
        _clar_merged += _uat_merge_clarifications_into_requirements(
            base_requirements, _clar_by_requirement)
        print(f"[Clarification] 已并入人工补充的需求数：{_clar_merged}",
              "| source=" + str(_clar_path), flush=True)
        if _clar_merged:
            # 合并后的需求单独存为本 Run 的新文件；原始 Requirements_Base.json 保持不变。
            _merged_path = run_output_dir / "Requirements_With_Clarifications.json"
            save_requirement_snapshot(
                requirements=base_requirements,
                output_path=_merged_path,
                stage="python_base_with_clarifications",
            )
            _clar_copy = run_output_dir / "bank_v1" / "clarifications_applied.json"
            _clar_copy.parent.mkdir(parents=True, exist_ok=True)
            _clar_copy.write_text(
                json.dumps(_clar_payload, ensure_ascii=False, indent=2),
                encoding="utf-8")
            print("[Clarification] 新需求文件：" + str(_merged_path.name),
                  "| 原始文件未修改：Requirements_Base.json", flush=True)

    # “问了什么/答了什么/选了什么”随 Run 归档，供 02 页面展示（只读）。
    _preflight_record_env = os.environ.get("UAT_PREFLIGHT_RECORD_PATH", "").strip()
    if _preflight_record_env:
        _record_source = Path(_preflight_record_env)
        _record_data = {"decision": "UNKNOWN", "questions": [], "answers": {}}
        if _record_source.is_file():
            try:
                _loaded = json.loads(_record_source.read_text(encoding="utf-8"))
                if isinstance(_loaded, dict):
                    _record_data = _loaded
            except (OSError, ValueError, UnicodeError):
                pass
        _record_data["applied_to_requirement"] = bool(_clar_merged)
        _record_data["clarification_filter"] = _clar_report
        _record_data["input_sha256_matched"] = bool(
            _clar_report.get("reasons") == [] and _clar_merged >= 0)
        _record_target = run_output_dir / "bank_v1" / "preflight_clarifications.json"
        _record_target.parent.mkdir(parents=True, exist_ok=True)
        _record_target.write_text(
            json.dumps(_record_data, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[Clarification] 记录已归档：bank_v1/preflight_clarifications.json"
              f" | decision={_record_data.get('decision')}"
              f" | applied={_record_data['applied_to_requirement']}", flush=True)

    # =====================================================
    # 2.5 Requirement Gap Analyzer（确定性，只提问题）
    #
    # 判断“测试人员能否写出确定的 Expected Result”。只产生有原文依据的澄清
    # 问题，不生成业务答案、不改原文、不阻断其他 Requirement。
    # =====================================================
    try:
        from bank_uat.gap_analyzer import analyze_requirements
        from bank_uat.clarifications import ClarificationStore

        _gap_report = analyze_requirements(
            {"requirements": [requirement_to_snapshot_dict(_req)
                              for _req in base_requirements]}
        )
        # 生成后复检与生成前使用同一套「业务事实身份」：
        # 先按 gap_id（Requirement + 缺口类型 + 原文依据）匹配已回答问题，
        # 再用问题文本兜底，避免同义提问被重复提出。
        try:
            import re as _re
            _answered_ids, _answered_questions = set(), set()
            _preflight_path = run_output_dir / "bank_v1" / "preflight_clarifications.json"
            if _preflight_path.is_file():
                _preflight = json.loads(_preflight_path.read_text(encoding="utf-8")) or {}
                _preflight_answers = _preflight.get("answers") or {}
                for _question in _preflight.get("questions") or []:
                    _qid = str(_question.get("gap_id") or "")
                    if _qid and str(_preflight_answers.get(_qid) or "").strip():
                        _answered_ids.add(_qid)
                        _answered_questions.add(
                            _re.sub(r"\s+", "", str(_question.get("question") or "")))
            for _require_id, _answers in (_clar_by_requirement or {}).items():
                for _answer in (_answers or []):
                    if str((_answer or {}).get("answer") or "").strip():
                        _answered_questions.add(
                            _re.sub(r"\s+", "", str(_answer.get("question") or "")))
            for _requirement in _gap_report.get("requirements", []):
                _kept = []
                for _gap in _requirement.get("gaps") or []:
                    _key = _re.sub(r"\s+", "", str(_gap.get("question") or ""))
                    _identity = str(_gap.get("gap_id") or "")
                    if _identity and _identity in _answered_ids:
                        _gap["resolved_by"] = "PREFLIGHT_ANSWERED_BY_IDENTITY"
                        _requirement.setdefault("dropped_answered", []).append(_gap)
                        continue
                    if _key and _key in _answered_questions:
                        _gap["resolved_by"] = "PREFLIGHT_ANSWERED"
                        _requirement.setdefault("dropped_answered", []).append(_gap)
                        continue
                    _kept.append(_gap)
                _requirement["gaps"] = _kept
            _gap_report["counts"]["questions"] = sum(
                len(item.get("gaps") or []) for item in _gap_report.get("requirements", []))
        except (TypeError, ValueError, AttributeError, KeyError, NameError):
            pass
        _clar_store = ClarificationStore(run_output_dir, run_id)
        _clar_store.register_questions(_gap_report)
        _clar_store.expire_unanswered()
        _gap_path = run_output_dir / "bank_v1" / "requirement_gaps_v2.json"
        _gap_path.parent.mkdir(parents=True, exist_ok=True)
        _gap_path.write_text(
            json.dumps({"gap_report": _gap_report,
                        "clarifications": _clar_store.load()},
                       ensure_ascii=False, indent=2),
            encoding="utf-8")
        print("[GAP] 可测需求:", _gap_report["counts"]["testable"],
              "| 需澄清:", _gap_report["counts"]["needs_clarification"],
              "| 问题:", _gap_report["counts"]["questions"],
              "| output=bank_v1/requirement_gaps_v2.json", flush=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as _gap_exc:
        # 缺口分析是增益环节：失败不阻断生成，也不伪造结论。
        print("[GAP] UNAVAILABLE:", type(_gap_exc).__name__,
              str(_gap_exc)[:300], "| generation continues", flush=True)

    # =====================================================
    # 3. Mandatory AI Requirement Enhancement
    # =====================================================
    print("\n===== AI Requirement Extraction =====")
    requirement_client = create_llm_client(
        skill_names=_skills_for_agent("requirement_extractor"),
        language_map=_REQ_LANGS,
        backend=selected_llm_backend,
        model=selected_generation_model if selected_llm_backend == "direct_api" else None,
        setting_sources="user"
    )

    if bank_v1_enabled:
        requirement_client = BankV1AuditClient(requirement_client, "AI Requirement Enhancement")
    else:
        requirement_client = _PipelinePromptAuditClient(requirement_client, "AI Requirement Enhancement")

    ai_requirement_extractor = (
        AIRequirementExtractor(
            client=requirement_client
        )
    )


    requirements = (
        run_requirement_extraction_with_timeout(
            extractor=ai_requirement_extractor,
            document_text=text,
            base_requirements=base_requirements,
            timeout_manager=timeout_manager,
            run_id=run_id,
            max_timeout_retry=MAX_TIMEOUT_RETRY,
            initial_batch_size=10,
            approved_clarifications=_clar_by_requirement,
        )
    )

    print(
        "AI 语义增强后 Requirement 数量：",
        len(requirements)
    )

    if (
        len(requirements)
        != len(base_requirements)
    ):

        raise RuntimeError(
            "AI Requirement Extraction 前后 Requirement "
            "数量不一致，Pipeline 已停止。"
        )

    base_requirement_ids = [
        requirement.requirement_id
        for requirement
        in base_requirements
    ]

    enhanced_requirement_ids = [
        requirement.requirement_id
        for requirement
        in requirements
    ]

    if (
        base_requirement_ids
        != enhanced_requirement_ids
    ):

        raise RuntimeError(
            "AI Requirement Extraction 前后 Requirement ID "
            "不一致，Pipeline 已停止。"
        )

    print(
        "✅ AI Requirement Extraction 完成，"
        "Requirement 数量和 ID 均保持不变。"
    )

    save_requirement_snapshot(
        requirements=requirements,
        output_path=enhanced_requirements_output_path,
        stage="ai_enhanced",
    )

    # AI Enhancement is mandatory on every formal ai_main run.  A leaf
    # fallback to Base is a visible, non-success Enhancement outcome and must
    # not reach the Guard/Generator.
    _enhancement_plan_path = run_output_dir / "requirement_enhancement_plan.json"
    if not _enhancement_plan_path.is_file():
        raise RuntimeError(
            "缺少 requirement_enhancement_plan.json；"
            "无法证明本次 Enhancement 已完成，正式 Run 已停止。")
    try:
        _enhancement_plan = json.loads(
            _enhancement_plan_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as _enh_exc:
        raise RuntimeError(
            "requirement_enhancement_plan.json 无法读取；"
            "不能进入 Generator。") from _enh_exc
    _failed_enhancement_ids = [
        str(item).strip()
        for item in (_enhancement_plan.get("failed_requirement_ids") or [])
        if str(item).strip()]
    for _leaf_failure in (_enhancement_plan.get("leaf_failures") or []):
        if isinstance(_leaf_failure, dict):
            for _failed_id in (_leaf_failure.get("requirement_ids") or []):
                _failed_id = str(_failed_id).strip()
                if _failed_id and _failed_id not in _failed_enhancement_ids:
                    _failed_enhancement_ids.append(_failed_id)
    _enhancement_audit_dir = (
        run_output_dir / "bank_v1" if bank_v1_enabled
        else run_output_dir / "enhancement_integrity")
    save_run_json(
        _enhancement_audit_dir / "enhancement_completion.json",
        {
            "status": ("BLOCKED_LEAF_FALLBACK"
                       if _failed_enhancement_ids else "COMPLETED"),
            "plan_path": "requirement_enhancement_plan.json",
            "failed_requirement_ids": _failed_enhancement_ids,
            "success_requirement_ids": list(
                _enhancement_plan.get("success_requirement_ids") or []),
            "batch_attempt_count": int(
                _enhancement_plan.get("batch_attempt_count") or 0),
            "leaf_failures": list(
                _enhancement_plan.get("leaf_failures") or []),
        })
    if _failed_enhancement_ids:
        raise RuntimeError(
            "AI Enhancement 存在 Base fallback Requirement，"
            "正式 Run 不能继续："
            + ", ".join(_failed_enhancement_ids))


    # =====================================================
    # 4. Requirement Validation
    #
    # 选定本次生成使用的 Requirement 后，再由 Python Validator
    # 执行最终确定性校验。
    # =====================================================

    valid_requirements = []

    for requirement in requirements:

        errors = (
            RequirementValidator.validate(
                requirement
            )
        )

        if errors:

            print(
                f"❌ "
                f"{requirement.requirement_id} "
                f"校验失败：{errors}"
            )

        else:

            valid_requirements.append(
                requirement
            )

    print(
        "有效 Requirement 数量：",
        len(valid_requirements)
    )

    if not valid_requirements:

        raise RuntimeError(
            "没有通过校验的 Requirement，"
            "Pipeline 无法继续。"
        )

    # =====================================================
    # 5. 选择本次需要处理的 Requirement
    # =====================================================

    if TEST_REQUIREMENT_IDS is not None:

        processing_requirements = [
            requirement
            for requirement in valid_requirements
            if requirement.requirement_id
            in TEST_REQUIREMENT_IDS
        ]

    else:

        processing_requirements = (
            valid_requirements
        )

    print(
        "本次处理 Requirement 数量：",
        len(processing_requirements)
    )

    print(
        "本次 Requirement：",
        [
            requirement.requirement_id
            for requirement
            in processing_requirements
        ]
    )

    if (
        TEST_REQUIREMENT_IDS is not None
        and
        len(processing_requirements)
        != len(TEST_REQUIREMENT_IDS)
    ):

        found_ids = {
            requirement.requirement_id
            for requirement
            in processing_requirements
        }

        missing_ids = (
            TEST_REQUIREMENT_IDS
            - found_ids
        )

        print(
            "⚠️ 未找到以下 Requirement：",
            sorted(missing_ids)
        )

    if not processing_requirements:

        raise RuntimeError(
            "本次没有可处理的 Requirement。"
        )

    # Every formal ai_main run (BANK or legacy graph branch) must pass the
    # independent Enhancement Integrity Guard.  Planner/Validator continue to
    # use Base/Clarified evidence; Generator/Reviewer use Verified Enhanced.
    from bank_uat.enhancement_integrity import (
        GUARD_VERSION,
        assert_enhancement_integrity,
        build_llm_semantic_judge,
        evaluate_enhancement_integrity,
    )
    _selected_ids = {
        str(getattr(item, "requirement_id", "") or "")
        for item in processing_requirements}
    _selected_base = [
        item for item in base_requirements
        if str(getattr(item, "requirement_id", "") or "")
        in _selected_ids]
    _selected_enhanced = [
        item for item in requirements
        if str(getattr(item, "requirement_id", "") or "")
        in _selected_ids]
    _guard_semantic_client = None

    def _guard_semantic_judge(**kwargs):
        global _guard_semantic_client
        # Risk-triggered only: Guard calls this callback only when it has
        # AI-only facts.  A client/model failure becomes NEEDS_REVIEW.
        if _guard_semantic_client is None:
            _guard_semantic_client = create_llm_client(
    skill_names=_skills_for_agent("banking_requirement_guard"),
                backend=selected_llm_backend,
                model=selected_generation_model,
                setting_sources="user")
        return build_llm_semantic_judge(
            _guard_semantic_client)(**kwargs)

    _integrity_report = evaluate_enhancement_integrity(
        _selected_base,
        _selected_enhanced,
        document_text=text,
        approved_clarifications=_clar_by_requirement,
        semantic_judge=_guard_semantic_judge,
        source_versions={
            "model": selected_generation_model,
            "backend": selected_llm_backend,
            "generator_prompt_version": generator_prompt_version,
            "enhancement_class": (
                f"{type(ai_requirement_extractor).__module__}."
                f"{type(ai_requirement_extractor).__qualname__}"),
            "guard_version": GUARD_VERSION,
            "semantic_judge": "LLM_RISK_TRIGGERED",
        },
        allow_base_fallback=True)
    _integrity_report["run_id"] = run_id
    _integrity_report["clarifications_path"] = str(
        _clarifications_env or "")
    _integrity_report_for_disk = copy.deepcopy(_integrity_report)
    _integrity_report_for_disk["verified_requirements"] = [
        requirement_to_snapshot_dict(item)
        for item in (_integrity_report.get("verified_requirements") or [])]
    _integrity_dir = (
        run_output_dir / "bank_v1" if bank_v1_enabled
        else run_output_dir / "enhancement_integrity")
    save_run_json(
        _integrity_dir / "enhancement_integrity_report.json",
        _integrity_report_for_disk)
    print(
        "[Enhancement Integrity]",
        _integrity_report.get("overall_status"),
        "| requirements=",
        [(item.get("requirement_id"), item.get("status"),
          item.get("reasons"))
         for item in _integrity_report.get("records") or []],
        "| output=" + str(
            (_integrity_dir / "enhancement_integrity_report.json")),
        flush=True)
    assert_enhancement_integrity(
        _integrity_report, allow_review_fallback=True)
    _fallback_ids = list(
        _integrity_report.get("fallback_requirement_ids") or [])
    if _fallback_ids:
        print(
            "[Enhancement Integrity] ENHANCEMENT_FALLBACK_CLARIFIED"
            " | requirements=" + ",".join(_fallback_ids)
            + " | reason=" + str(
                _integrity_report.get("overall_status") or "")
            + " | downstream=CLARIFIED_REQUIREMENT",
            flush=True)
    _verified_by_id = {
        str(getattr(item, "requirement_id", "") or ""): item
        for item in _integrity_report.get("verified_requirements") or []}
    requirements = [
        _verified_by_id.get(
            str(getattr(item, "requirement_id", "") or ""), item)
        for item in requirements]
    processing_requirements = [
        _verified_by_id.get(
            str(getattr(item, "requirement_id", "") or ""), item)
        for item in processing_requirements]
    save_requirement_snapshot(
        requirements=processing_requirements,
        output_path=run_output_dir / "Requirements_Verified_Enhanced.json",
        stage="verified_enhanced")
    _verified_attestation = {
        "status": _integrity_report.get("overall_status"),
        "guard_version": GUARD_VERSION,
        "verified_requirements_sha256": _integrity_report.get(
            "verified_requirements_sha256", ""),
        "verified_requirement_ids": list(
            _integrity_report.get("verified_requirement_ids") or []),
        "fallback_requirement_ids": list(
            _integrity_report.get("fallback_requirement_ids") or []),
        "base_fallback_verified": (
            _integrity_report.get("overall_status") in (
                "NEEDS_REVIEW", "ENHANCEMENT_FALLBACK_CLARIFIED")
            and bool(_integrity_report.get("fallback_requirement_ids"))
            and all(
                record.get("status") == "PASS"
                or record.get("fallback_to_clarified") is True
                or record.get("fallback_to_base") is True
                for record in (_integrity_report.get("records") or []))),
        "run_id": run_id,
    }

    # Attach formal AC identity for BOTH BANK and non-BANK formal runs.
    from bank_uat.ac_identity import build_formal_ac_identity as _build_formal_ac
    _integrity_ac_by_id = {
        str(item.get("requirement_id") or ""): item
        for item in (
            (_integrity_report.get("ac_identity") or {}).get("requirements")
            or [])
        if isinstance(item, dict)}
    for _verified_req in processing_requirements:
        _rid = str(getattr(_verified_req, "requirement_id", "") or "")
        try:
            setattr(
                _verified_req,
                "formal_ac_identity",
                _build_formal_ac(_integrity_ac_by_id.get(_rid) or {}))
        except (AttributeError, TypeError):
            pass

    if bank_v1_enabled:
        from bank_uat.ac_identity import (
            assert_requirement_ac_identity,
            build_formal_ac_identity,
            check_requirement_ac_identity,
        )

        # AC identity is also retained as its own run-level audit/contract.
        _selected_enhanced = [
            item for item in processing_requirements
            if str(getattr(item, "requirement_id", "") or "")
            in _selected_ids]
        _ac_identity_report = check_requirement_ac_identity(
            _selected_base,
            _selected_enhanced,
            clarification_sources=_clar_by_requirement)
        _ac_identity_report["run_id"] = run_id
        _ac_identity_report["clarifications_path"] = str(
            _clarifications_env or "")
        _ac_identity_report["clarification_merge_count"] = _clar_merged
        save_bank_v1_json(
            run_output_dir / "bank_v1" / "ac_identity_check.json",
            _ac_identity_report)
        print(
            "[BANK_V1][AC Identity]",
            _ac_identity_report.get("overall_status"),
            "| blocking=", _ac_identity_report.get("blocking"),
            "| requirements=",
            [(item.get("requirement_id"), item.get("status"),
              item.get("base_ac_count"), item.get("enhanced_ac_count"))
             for item in _ac_identity_report.get("requirements") or []],
            "| output=bank_v1/ac_identity_check.json",
            flush=True)
        assert_requirement_ac_identity(_ac_identity_report)

    # BANK_V1 Planner and Validator use the same Verified Enhanced work
    # identity as Generator/Reviewer, while Base/approved-Clarification facts
    # remain attached as explicit source evidence.
    bank_v1_plan = None
    bank_v1_source_requirements = []
    if bank_v1_enabled:
        _guard_records_by_id = {
            str(item.get("requirement_id") or ""): item
            for item in (_integrity_report.get("records") or [])
            if isinstance(item, dict)}
        _ac_identity_by_id = {
            str(item.get("requirement_id") or ""): item
            for item in (_ac_identity_report.get("requirements") or [])
            if isinstance(item, dict)}
        _base_by_id = {
            str(getattr(item, "requirement_id", "") or ""): item
            for item in _selected_base}
        _verified_by_id = {
            str(getattr(item, "requirement_id", "") or ""): item
            for item in processing_requirements}
        _enhanced_by_id = {
            str(getattr(item, "requirement_id", "") or ""):
                requirement_to_snapshot_dict(item)
            for item in processing_requirements}
        _formal_ac_by_id = {}
        for _rid, _ac_item in _ac_identity_by_id.items():
            _formal = build_formal_ac_identity(_ac_item)
            _formal_ac_by_id[_rid] = _formal
            _verified_req = _verified_by_id.get(_rid)
            if _verified_req is not None:
                try:
                    setattr(_verified_req, "requirement_version",
                            "VERIFIED_ENHANCED")
                    setattr(_verified_req, "formal_ac_identity", _formal)
                    setattr(
                        _verified_req,
                        "verified_requirements_sha256",
                        _integrity_report.get(
                            "verified_requirements_sha256") or "")
                    setattr(
                        _verified_req,
                        "base_evidence",
                        _guard_records_by_id.get(_rid, {}).get(
                            "base_evidence") or {})
                    setattr(
                        _verified_req,
                        "approved_clarifications",
                        _clar_by_requirement.get(_rid) or [])
                except (AttributeError, TypeError):
                    pass

        bank_v1_source_requirements = []
        for _verified_req in processing_requirements:
            _rid = str(getattr(_verified_req, "requirement_id", "") or "")
            _entry = requirement_to_snapshot_dict(_verified_req)
            _entry["requirement_version"] = "VERIFIED_ENHANCED"
            _entry["formal_ac_identity"] = _formal_ac_by_id.get(_rid, [])
            _entry["base_evidence"] = (
                _guard_records_by_id.get(_rid, {}).get("base_evidence") or {})
            _base_snapshot = requirement_to_snapshot_dict(_base_by_id[_rid])
            _entry["base_requirement"] = _base_snapshot
            _base_source_parts = [
                str(_base_snapshot.get("description") or "")]
            for _source_field in (
                    "user_roles", "preconditions", "business_process",
                    "business_rules", "inputs", "outputs",
                    "normal_scenarios", "exception_scenarios",
                    "acceptance_criteria"):
                _base_source_parts.extend(
                    str(_value).strip()
                    for _value in (_base_snapshot.get(_source_field) or [])
                    if str(_value).strip())
            _base_source_parts.extend(
                str(_answer.get("answer") or "").strip()
                for _answer in (_clar_by_requirement.get(_rid) or [])
                if isinstance(_answer, dict)
                and str(_answer.get("answer") or "").strip())
            # Validator evidence is deliberately Base/approved-Clarification
            # only; Verified semantics remain available in the top-level fields.
            _entry["source_text"] = "\n".join(_base_source_parts)
            _entry["approved_clarifications"] = list(
                _clar_by_requirement.get(_rid) or [])
            _entry["verified_requirements_sha256"] = (
                _integrity_report.get("verified_requirements_sha256") or "")
            _entry["enhanced_semantics"] = dict(
                _enhanced_by_id.get(_rid) or {})
            bank_v1_source_requirements.append(_entry)
        print("[BANK_V1] Source evidence: Base + Approved Clarification", flush=True)
        print("[BANK_V1] Working Requirement: Verified Enhanced "
              f"({_integrity_report.get('verified_requirements_sha256')})",
              flush=True)
        print("[BANK_V1] Knowledge: bank_uat/data/synthetic_boc_knowledge.json (non-authoritative)", flush=True)
        print(f"[BANK_V1][Execution] model={selected_generation_model} | original_prompt={generator_prompt_version} "
              f"| planner=ON | react={'ON' if bank_v1_react_enabled else 'SKIPPED'} | benchmark=EVALUATION_ONLY", flush=True)
        # Fail rather than silently use a partial or different requirement set.
        if len(bank_v1_source_requirements) != len(processing_requirements):
            raise RuntimeError("BANK_V1 Verified Enhanced ID 范围与生成范围不一致。")
        if len(_formal_ac_by_id) != len(processing_requirements):
            raise RuntimeError("BANK_V1 正式 AC 身份范围与生成范围不一致。")
        _observations = []
        _bank_react_status_path = run_output_dir / 'bank_v1' / 'react_status.json'
        if bank_v1_react_enabled:
            from bank_uat.react import get_react_model_profile
            _react_profile = get_react_model_profile(selected_generation_model)
            print(f"[BANK_V1][ReAct] STARTING | selected_model={selected_generation_model} "
                  f"| requested_thinking=enabled | maximum_supported_effort={_react_profile['reasoning_effort']} "
                  "| read_only_tools | max 3 rounds", flush=True)
            save_bank_v1_json(_bank_react_status_path, {
                'status': 'STARTED_NOT_YET_VERIFIED', 'run_id': run_id,
                'requested_model': selected_generation_model,
                'requested_effort': _react_profile['reasoning_effort'],
                'message': 'The model response and tool execution have not been verified yet.',
            })
            try:
                _react_trace_path = run_output_dir / "bank_v1" / "react_tool_trace.json"
                _saved_trace = None
                if resume_run_id and _react_trace_path.is_file():
                    try:
                        _saved_trace = json.loads(_react_trace_path.read_text(
                            encoding="utf-8-sig"))
                    except (OSError, ValueError, TypeError):
                        _saved_trace = None
                if is_resumable_react_trace(
                        _saved_trace, run_id, selected_generation_model):
                    _react_result = _saved_trace
                    print("[BANK_V1][ReAct] RESUME SUCCESS -> SKIP AI | trace=bank_v1/react_tool_trace.json")
                else:
                    if _saved_trace is not None:
                        print("[BANK_V1][ReAct] resume trace rejected; rerunning investigation")
                    _react_result = BoundedBankReAct(
                        bank_v1_source_requirements, max_tool_rounds=3).run(
                        model=selected_generation_model)
                if _react_result.get("requested_model") != selected_generation_model:
                    raise RuntimeError("ReAct 返回了其他模型的结果；拒绝混合当前 Run。")
                _react_result["run_id"] = run_id
                save_bank_v1_json(_react_trace_path, _react_result)
                _observations = _react_result.get("tool_trace", [])
                _react_turns = int(_react_result.get('model_turns_used') or 0)
                _react_actions = int(_react_result.get('tool_actions_executed') or 0)
                _react_verified = int(_react_result.get('verified_tool_observations') or 0)
                _react_engine_status = str(_react_result.get('status') or 'UNKNOWN')
                if _react_verified > 0 and _react_engine_status == 'COMPLETED':
                    _react_outcome = 'COMPLETED_WITH_VERIFIED_TOOLS'
                elif _react_verified > 0:
                    _react_outcome = 'VERIFIED_TOOLS_EXECUTED_INCOMPLETE'
                elif _react_actions > 0:
                    _react_outcome = 'TOOL_ACTIONS_WITHOUT_VERIFIED_EVIDENCE'
                elif _react_turns > 0:
                    _react_outcome = 'MODEL_RESPONDED_NO_TOOLS'
                else:
                    _react_outcome = 'NO_VERIFIED_MODEL_RESPONSE'
                save_bank_v1_json(_bank_react_status_path, {
                    'status': _react_outcome, 'run_id': run_id,
                    'requested_model': selected_generation_model,
                    'api_model': _react_result.get('api_model'),
                    'response_model': _react_result.get('response_model'),
                    'requested_effort': _react_profile['reasoning_effort'],
                    'model_turns_used': _react_turns, 'tool_actions_executed': _react_actions,
                    'verified_tool_observations': _react_verified,
                    'engine_status': _react_engine_status,
                    'trace_file': 'bank_v1/react_tool_trace.json',
                })
                _graceful_react = str(os.getenv(
                    "UAT_TASK_GRACEFUL_STOP_FILE", "")).strip()
                if _graceful_react and Path(_graceful_react).exists():
                    raise RuntimeError("UAT_GRACEFUL_STOP_REQUESTED")
                print(f"[BANK_V1][ReAct] RESULT | status={_react_outcome} "
                      f"| model={selected_generation_model} "
                      f"| api_model={_react_result.get('api_model')} "
                      f"| response_model={_react_result.get('response_model') or 'NOT_RETURNED'} "
                      f"| model_turns={_react_turns} | tool_actions={_react_actions} "
                      f"| verified_observations={_react_verified} "
                      f"| usage={_react_result.get('usage', {})}", flush=True)
            except Exception as exc:
                if "UAT_GRACEFUL_STOP_REQUESTED" in str(exc):
                    raise
                # ReAct is an enrichment tool; failure must not erase or overwrite
                # valid requirement extraction or previously completed batches.
                save_bank_v1_json(_bank_react_status_path, {
                    'status': 'FAILED_FALLBACK_TO_DETERMINISTIC_PLANNER',
                    'run_id': run_id, 'requested_model': selected_generation_model,
                    'requested_effort': _react_profile['reasoning_effort'],
                    'error_type': type(exc).__name__, 'error': str(exc)[:800],
                })
                print("[BANK_V1][ReAct] FAILED; deterministic planner continues:",
                      type(exc).__name__, str(exc)[:450], flush=True)
        else:
            save_bank_v1_json(_bank_react_status_path, {
                'status': 'SKIPPED_BY_RUN_CONFIGURATION',
                'run_id': run_id, 'requested_model': selected_generation_model,
            })
            print("[BANK_V1][ReAct] SKIPPED by configuration", flush=True)
        bank_v1_plan = prepare_bank_v1(
            bank_v1_source_requirements, run_dir=run_output_dir,
            react_observations=_observations)
        print("[BANK_V1][Planner] COMPLETED:", bank_v1_plan.get("stats", {}),
              '| output=bank_v1/scenario_plan.json', flush=True)
        for _conflict in bank_v1_plan.get("mock_conflicts", []):
            print("[BANK_V1][Requirement Wins]", _conflict.get("requirement_id"),
                  _conflict.get("parameter"),
                  '| simulated=', _conflict.get("synthetic_knowledge_value"),
                  '| requirement=', _conflict.get("requirement_value"), flush=True)

    # =====================================================
    # 6. 初始化 Generator Agent 与 Reviewer Agent
    #
    # Requirement Extraction Agent 已在 LangGraph 前完成。
    #
    # Generator Agent：
    #   负责生成 UAT Test Cases
    #
    # Reviewer Agent：
    #   负责独立审查 Generator 输出
    #
    # Generator / Reviewer 继续加载 project settings / Skills，
    # 与 Requirement Extraction Agent 的精简上下文隔离。
    #
    # 三个 Agent 都通过 CodeBuddyClient 调用 CodeBuddy LLM，
    # 但职责、Prompt、Schema 与上下文范围彼此独立。
    # =====================================================

    # Generator 使用 Complexity-aware Adaptive Orchestration：
    # - 先由 Python 计算 Requirement workload / complexity_units；
    # - 根据复杂度与历史耗时确定 timeout；
    # - Workflow 自动规划初始 Batch；
    # - Timeout / Schema / Empty Output 等失败后递归缩小；
    # - 每个 Batch 都仍能看到完整文档 Requirements，
    #   因此 Cross-Requirement 支持规则不会因为拆批丢失；
    # - 所有成功 Batch 合并后再统一进入全局 Reviewer。
    generator_complexity_profile = (
        timeout_manager
        .analyze_requirement_complexity(
            processing_requirements
        )
    )

    generator_complexity_units = int(
        generator_complexity_profile.get(
            "complexity_units",
            len(
                processing_requirements
            ),
        )
        or len(
            processing_requirements
        )
    )

    initial_target_workload_units = min(
        generator_complexity_units,
        int(
            generator_complexity_profile.get(
                "target_batch_workload_units",
                generator_complexity_units,
            )
            or generator_complexity_units
        ),
    )

    initial_context_overhead_units = (
        max(
            0,
            generator_complexity_units
            - initial_target_workload_units,
        )
        + 3
    ) // 4

    initial_generator_workload_units = (
        initial_target_workload_units
        + initial_context_overhead_units
    )

    generator_timeout_info = (
        timeout_manager.explain_timeout(
            stage=(
                RuntimeTimeoutManager
                .STAGE_GENERATOR
            ),
            requirement_count=(
                len(processing_requirements)
            ),
            complexity_units=(
                initial_generator_workload_units
            ),
        )
    )

    generator_timeout = int(
        generator_timeout_info[
            "timeout_seconds"
        ]
    )

    print(
        "[Adaptive Timeout] Generator:",
        generator_timeout,
        "秒",
        "| Source:",
        generator_timeout_info[
            "source"
        ],
        "| Requirement Count:",
        len(processing_requirements),
        "| Complexity Level:",
        generator_complexity_profile.get(
            "complexity_level",
            "UNKNOWN",
        ),
        "| Total Complexity Units:",
        generator_complexity_units,
        "| Initial Target Units:",
        initial_target_workload_units,
        "| Context Overhead Units:",
        initial_context_overhead_units,
        "| Initial Effective Workload Units:",
        initial_generator_workload_units,
        "| Estimated Initial Batches:",
        generator_complexity_profile.get(
            "estimated_initial_batch_count",
            1,
        ),
    )

    generator_client = create_llm_client(
    skill_names=_skills_for_agent("generator"),
    language_map=_REQ_LANGS,
        backend=selected_llm_backend,
        model=selected_generation_model if selected_llm_backend == "direct_api" else None,
        setting_sources="local",
        system_prompt=(
            GeneratorClass.SYSTEM_PROMPT
        ),
        timeout=generator_timeout
    )

    # Reviewer 的真实工作量更接近 Test Case 数量。
    # 在构建 Graph 时 Test Case 尚未生成，因此这里只创建 Client；
    # 每一轮 Semantic Review 开始前，
    # uat_workflow.py 会根据“当前 Test Case 数量 + 历史记录”
    # 动态更新 reviewer_client.timeout。
    #
    # 600 秒只是 Client 初始化保护值，不再是最终固定 Reviewer timeout。
    reviewer_client = create_llm_client(
    skill_names=_skills_for_agent("reviewer"),
    language_map=_REQ_LANGS,
        backend=selected_llm_backend,
        model=selected_generation_model if selected_llm_backend == "direct_api" else None,
        setting_sources="project",
        timeout=600
    )

    if bank_v1_enabled:
        generator_client = BankV1GeneratorClient(
            generator_client, bank_v1_plan, run_dir=run_output_dir)
        reviewer_client = BankV1ReviewerClient(
            reviewer_client, run_dir=run_output_dir)
        print("[BANK_V1][Generator] Active: original", generator_prompt_version,
              "+ BANK_V1 risk context (no original Prompt file edited)", flush=True)
        print("[BANK_V1][Reviewer] Active: independent Reviewer + deterministic evidence report", flush=True)
    else:
        generator_client = _PipelinePromptAuditClient(generator_client, "Generator")
        reviewer_client = _PipelinePromptAuditClient(reviewer_client, "Reviewer")

    ai_generator = (
        GeneratorClass(
            client=generator_client
        )
    )

    ai_reviewer = (
        AITestCaseReviewer(
            client=reviewer_client,
            batch_size=10,
            max_batch_retries=MAX_TIMEOUT_RETRY,
            run_id=run_id,
        )
    )

    # =====================================================
    # 7. 构建 LangGraph
    # =====================================================

    graph = build_uat_workflow(
        generator=ai_generator,
        reviewer=ai_reviewer,
        timeout_manager=timeout_manager,
        run_id=run_id,
        max_timeout_retry=MAX_TIMEOUT_RETRY,
        formal_run=True,
        verification_attestation=_verified_attestation,
    )

    print(
        "LangGraph Workflow 构建成功"
    )

    # =====================================================
    # 8. Document-Level Adaptive LangGraph Processing
    #
    # 整份 Requirement 集合仍只 invoke 一次 LangGraph。
    # Generator 节点内部根据复杂度自动分批 / 递归缩小；
    # Python Quality / Reviewer / Selective Repair 仍保持全局流程。
    # =====================================================

    print(
        "\n===== LangGraph Adaptive UAT Processing ====="
    )

    print(
        "Batch Requirement Count：",
        len(processing_requirements)
    )

    try:

        result = graph.invoke({
            "requirements": (
                processing_requirements
            ),

            "generation_plan": {},

            "generation_batches": [],

            "generation_failures": [],

            "requirement_gaps": [],

            "initial_test_cases": [],

            "test_cases": [],

            "quality_reports": [],

            "review_result": {},

            "review_history": [],

            # Governed Repair Agent: real per-round Gate/ReAct/Gate2,
            # per-Case versions and final PASS / FALSE / NEED HUMAN authority.
            "repair_agent": {},

            # 与 Reviewer 同一次批量调用的按 Case 语义结果（带内容指纹）。
            # state schema 必须声明该字段，否则 Graph 会丢弃它。
            "semantic_store": {},

            "retry_count": 0,

            "max_retry": (
                MAX_RETRY
            ),

            "selective_retry_count": 0,

            "max_selective_retry": (
                MAX_SELECTIVE_RETRY
            ),

            "deleted_test_case_ids": [],

            "manual_review_case_ids": [],

            "passed": False,

            "error": ""
        })

    except Exception as exc:

        raise RuntimeError(
            "LangGraph Batch 执行失败："
            f"{exc}"
        ) from exc

    # =====================================================
    # 9. 获取 Graph 最终状态
    # =====================================================

    initial_test_cases = list(
        result.get(
            "initial_test_cases",
            []
        )
    )

    generated_cases = list(
        result.get(
            "test_cases",
            []
        )
    )

    # generated_cases 即当前 Final 工作测试集。
    final_test_cases = generated_cases

    quality_reports = (
        result.get(
            "quality_reports",
            []
        )
    )

    review_result = (
        result.get(
            "review_result",
            {}
        )
    )

    review_history = (
        result.get(
            "review_history",
            []
        )
    )

    generation_plan = (
        result.get(
            "generation_plan",
            {}
        )
    )

    generation_batches = list(
        result.get(
            "generation_batches",
            []
        )
        or []
    )

    generation_failures = list(
        result.get(
            "generation_failures",
            []
        )
        or []
    )
    _raw_state_requirement_gaps = list(
        result.get("requirement_gaps", []) or [])
    try:
        _state_requirement_gaps = normalize_generator_requirement_gaps(
            processing_requirements,
            _raw_state_requirement_gaps,
            run_id=run_id,
            source_artifact="generation_plan.requirement_gaps",
        )
    except Exception:
        _state_requirement_gaps = _raw_state_requirement_gaps

    # Preserve the pre-generation analyzer snapshot and publish one final
    # unified Gap view for UI, AC Coverage and audit readers.
    try:
        _gap_v2_path = run_output_dir / "bank_v1" / "requirement_gaps_v2.json"
        _preflight_gap_payload = {}
        if _gap_v2_path.is_file():
            try:
                _preflight_gap_payload = json.loads(
                    _gap_v2_path.read_text(encoding="utf-8")) or {}
            except (OSError, ValueError, UnicodeError):
                _preflight_gap_payload = {}
        _preflight_report = _preflight_gap_payload.get("gap_report")
        if not isinstance(_preflight_report, dict):
            _preflight_report = locals().get("_gap_report")
        if not isinstance(_preflight_report, dict):
            _preflight_report = {
                "schema_version": "BANK_V1_GAP_ANALYZER_V1",
                "policy": "QUESTIONS_ONLY_NO_INVENTED_ANSWERS",
                "authority": "UPLOADED_REQUIREMENT",
                "counts": {},
                "requirements": [],
            }
        _final_gap_report = merge_gap_report_with_generator_gaps(
            _preflight_report,
            _state_requirement_gaps,
            run_id=run_id,
        )
        _preflight_path = (
            run_output_dir / "bank_v1" / "requirement_gaps_preflight.json")
        _preflight_path.parent.mkdir(parents=True, exist_ok=True)
        _preflight_path.write_text(
            json.dumps({
                "gap_report": _preflight_report,
                "clarifications": _preflight_gap_payload.get(
                    "clarifications") or {},
                "snapshot_stage": "PRE_GENERATION_GAP_ANALYZER",
            }, ensure_ascii=False, indent=2),
            encoding="utf-8")
        _gap_v2_path.write_text(
            json.dumps({
                "gap_report": _final_gap_report,
                "clarifications": _preflight_gap_payload.get(
                    "clarifications") or {},
                "gap_view": "FINAL_UNIFIED_PREFLIGHT_AND_GENERATOR",
                "preflight_snapshot": (
                    "bank_v1/requirement_gaps_preflight.json"),
            }, ensure_ascii=False, indent=2),
            encoding="utf-8")
        _gap_report = _final_gap_report
        print(
            "[GAP] unified generator gaps:",
            len(_state_requirement_gaps),
            "| file=bank_v1/requirement_gaps_v2.json", flush=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass

    # Initialized before Early Escalation because a successful candidate
    # commit removes committed cases from this list before final audits.
    manual_review_case_ids = list(
        result.get("manual_review_case_ids", []) or [])

    # =====================================================
    # Early Issue Escalation (Gate 1/2 only; no Repair)
    #
    # Must run before Coverage Feedback and before authoritative
    # Validator/Coverage/Traceability.  This round investigates eligible
    # semantic Issues only; final_test_cases are not modified.
    # =====================================================
    _early_issue_controller = None
    _early_issue_result = None
    _issue_request_budget = None
    _issue_request_guard = None
    try:
        from bank_uat.issue_controller import GlobalIssueController
        from bank_uat.react import investigate_issue as _shared_investigate

        _repair_history_dir = (
            run_output_dir / "bank_v1" if bank_v1_enabled
            else run_output_dir / "enhancement_integrity")
        _repair_history = build_case_repair_history(
            run_output_dir,
            run_id=run_id,
            initial_cases=initial_test_cases,
            final_cases=final_test_cases,
            review_result=review_result)
        save_run_json(
            _repair_history_dir / "repair_history.json",
            _repair_history)
        _current_cases_by_id = {
            str(getattr(case, "test_case_id", "") or ""): case
            for case in final_test_cases}
        _current_case_versions = {
            case_id: case_fingerprint(case)
            for case_id, case in _current_cases_by_id.items()}
        _formal_registry = build_formal_evidence_registry(
            run_output_dir, run_id)
        save_run_json(
            _repair_history_dir / "formal_evidence_registry.json",
            _formal_registry)
        _early_issue_controller = GlobalIssueController(
            run_output_dir, run_id,
            max_model_calls=int(os.environ.get(
                "UAT_ISSUE_MODEL_BUDGET", "2")))
        _early_request_budget = IssueRequestBudget(
            run_output_dir,
            int(os.environ.get("UAT_ISSUE_MODEL_BUDGET", "2")))
        _early_request_guard = lambda stage, request_id="": (
            _early_request_budget.guard(stage, request_id))
        _issue_request_budget = _early_request_budget
        _issue_request_guard = _early_request_guard
        _early_repair_guard = lambda stage, request_id="": (
            _early_request_budget.guard("repair", request_id))
        _early_reviewer_guard = lambda stage, request_id="": (
            _early_request_budget.guard("reviewer", request_id))
        _early_investigation_requirements = (
            bank_v1_source_requirements if bank_v1_enabled
            else processing_requirements)

        def _early_validate_candidate(candidate):
            try:
                from bank_uat.candidate_validation import (
                    validate_candidate_with_evidence,
                )
                return validate_candidate_with_evidence(
                    candidate, processing_requirements)
            except Exception as exc:  # noqa: BLE001
                return {"passed": False, "error": f"{type(exc).__name__}: {exc}"}

        def _early_quality_candidate(candidate):
            try:
                from src.analysis.test_case_quality_analyzer import (
                    TestCaseQualityAnalyzer,
                )
                return TestCaseQualityAnalyzer.analyze(candidate)
            except Exception as exc:  # noqa: BLE001
                return {"passed": False, "error": f"{type(exc).__name__}: {exc}"}

        def _budgeted_repair(item, evidence):
            with _ISSUE_CLIENT_GUARD_LOCK:
                generator_client_obj = getattr(ai_generator, "client", None)
                reviewer_client_obj = getattr(ai_reviewer, "client", None)
                generator_underlying = getattr(
                    generator_client_obj, "_client", generator_client_obj)
                reviewer_underlying = getattr(
                    reviewer_client_obj, "_client", reviewer_client_obj)
                old_g = getattr(
                    generator_underlying, "request_budget_guard", None)
                old_r = getattr(
                    reviewer_underlying, "request_budget_guard", None)
                try:
                    if generator_underlying is not None:
                        generator_underlying.request_budget_guard = (
                            _early_repair_guard)
                    if reviewer_underlying is not None:
                        reviewer_underlying.request_budget_guard = (
                            _early_reviewer_guard)
                    return graph.repair_issue_for_controller(
                        item, evidence, processing_requirements,
                        final_test_cases)
                finally:
                    if generator_underlying is not None:
                        generator_underlying.request_budget_guard = old_g
                    if reviewer_underlying is not None:
                        reviewer_underlying.request_budget_guard = old_r

        # Legacy post-batch escalation is retired.  The unified Governed Repair
        # Agent inside build_uat_workflow now owns Gate 1 / ReAct / Gate 2 /
        # batch repair / per-Case classification.  Running the old escalation
        # here would create a second gate/classification authority.
        _early_issue_result = None
        print(
            "[Issue Escalation][EARLY] RETIRED | "
            "governed_repair_agent_in_graph=True | "
            "auto_repair_outside_agent=DISABLED",
            flush=True)
    except Exception as _early_issue_exc:
        print(
            "[Issue Escalation][EARLY] UNAVAILABLE:",
            type(_early_issue_exc).__name__,
            str(_early_issue_exc)[:300],
            "| final audit unchanged",
            flush=True)

    # =====================================================
    # Coverage Feedback Loop (opt-in; deterministic, bounded)
    #
    # It does not introduce a second Generator/Reviewer/Validator.  The
    # callbacks below invoke the same objects used by this Run.  It executes
    # before Final Coverage/Final Gate and never mutates Initial cases or the
    # immutable Excel baselines.
    # =====================================================
    coverage_feedback_report = None
    if not isinstance(quality_reports, list):
        quality_reports = list(quality_reports or [])
    _coverage_feedback_enabled = (
        os.environ.get("UAT_COVERAGE_REACT_ENABLED", "0").strip() == "1")
    if _coverage_feedback_enabled:
        try:
            _feedback_baseline = build_final_ac_coverage(
                processing_requirements,
                final_test_cases,
                generation_plan=generation_plan,
                requirement_gaps=_state_requirement_gaps,
                generation_failures=generation_failures,
                run_id=run_id,
                require_formal_identity=True,
            )
            _feedback_evidence = {}
            for _rec in (_integrity_report.get("records") or []):
                if not isinstance(_rec, dict):
                    continue
                _rid = str(_rec.get("requirement_id") or "")
                _facts = []
                for _field_items in (_rec.get("base_evidence") or {}).values():
                    for _fact in _field_items or []:
                        if isinstance(_fact, dict):
                            _facts.append(str(_fact.get("fact") or ""))
                _feedback_evidence[_rid] = [x for x in _facts if x.strip()]
            _feedback_requirements = {
                str(getattr(item, "requirement_id", "") or ""): item
                for item in processing_requirements}
            _feedback_scoped = {}

            def _feedback_scoped_req(rid, targets):
                indices = {
                    int(item["original_ac_index"]) for item in targets}
                key = (rid, tuple(sorted(indices)))
                if key in _feedback_scoped:
                    return _feedback_scoped[key]
                source_req = _feedback_requirements[rid]
                scoped = copy.copy(source_req)
                scoped.acceptance_criteria = [
                    text for index, text in enumerate(
                        source_req.acceptance_criteria, start=1)
                    if index in indices]
                setattr(scoped, "formal_ac_identity", [
                    item for item in (getattr(
                        source_req, "formal_ac_identity", []) or [])
                    if int(item.get("index") or 0) in indices])
                _feedback_scoped[key] = scoped
                return scoped

            def _feedback_generate(targets):
                generated = []
                generator_calls = 0
                for rid in sorted({item["requirement_id"] for item in targets}):
                    req_targets = [
                        item for item in targets
                        if item["requirement_id"] == rid]
                    scoped = _feedback_scoped_req(rid, req_targets)
                    cases = ai_generator.generate(
                        requirements=[scoped],
                        document_requirements=processing_requirements)
                    generator_calls += 1
                    local_to_original = {
                        local: int(item["original_ac_index"])
                        for local, item in enumerate(req_targets, start=1)}
                    original_indices = list(local_to_original.values())
                    used_ids = {
                        str(getattr(item, "test_case_id", "") or "")
                        for item in final_test_cases}
                    for case in cases or []:
                        raw = {
                            "requirement_id": rid,
                            "test_case_id": str(
                                getattr(case, "test_case_id", "") or ""),
                            "ac_ref": str(getattr(case, "ac_ref", "") or ""),
                            "ac_reason": str(
                                getattr(case, "ac_reason", "") or ""),
                        }
                        norm = _normalize_ac_batch_references(
                            raw, _feedback_requirements[rid],
                            original_indices,
                            local_to_original,
                            reference_basis="LOCAL")
                        if norm.get("status") != "MAPPED":
                            norm = _normalize_ac_batch_references(
                                raw, _feedback_requirements[rid],
                                original_indices,
                                local_to_original,
                                reference_basis=None)
                        if (norm.get("status") != "MAPPED"
                                or not norm.get("coverage_eligible")):
                            continue
                        case_id = raw["test_case_id"]
                        if not case_id or case_id in used_ids:
                            case_id = (
                                f"COV-{rid}-"
                                f"{norm['original_indices'][0]}-"
                                f"{len(used_ids) + 1}")
                        used_ids.add(case_id)
                        case.test_case_id = case_id
                        case.ac_ref = norm["normalized_ac_ref"]
                        case.ac_reference_status = "MAPPED"
                        case.coverage_eligible = True
                        case.ac_reference_audit = {
                            "status": "MAPPED",
                            "source": "COVERAGE_FEEDBACK",
                            "mappings": norm.get("mappings") or [],
                        }
                        generated.append(case)
                return {
                    "cases": generated,
                    "model_calls": generator_calls,
                }

            def _feedback_review(cases, targets):
                scoped_reqs = []
                by_id = {}
                for item in targets:
                    rid = item["requirement_id"]
                    if rid not in by_id:
                        by_id[rid] = _feedback_scoped_req(
                            rid, [x for x in targets
                                  if x["requirement_id"] == rid])
                        scoped_reqs.append(by_id[rid])
                return ai_reviewer.review(
                    requirements=scoped_reqs,
                    test_cases=cases,
                    changed_test_case_ids=[
                        str(getattr(case, "test_case_id", "") or "")
                        for case in cases])

            def _feedback_validate(cases):
                from bank_uat.integration import bank_v1_case_records
                from bank_uat.validation import validate_cases as _validate
                snapshots = []
                for requirement in processing_requirements:
                    snapshot = requirement_to_snapshot_dict(requirement)
                    snapshot["source_text"] = str(
                        getattr(requirement, "description", "") or "")
                    snapshots.append(snapshot)
                return _validate(
                    snapshots, bank_v1_case_records(cases))

            def _feedback_quality(cases):
                from src.analysis.test_case_quality_analyzer import (
                    TestCaseQualityAnalyzer,
                )
                return [
                    TestCaseQualityAnalyzer.analyze(case) for case in cases]

            def _feedback_rebuild(cases):
                return build_final_ac_coverage(
                    processing_requirements,
                    cases,
                    generation_plan=generation_plan,
                    requirement_gaps=_state_requirement_gaps,
                    generation_failures=generation_failures,
                    run_id=run_id,
                    require_formal_identity=True,
                )

            coverage_feedback_report = run_coverage_feedback(
                enabled=True,
                initial_cases=final_test_cases,
                coverage=_feedback_baseline,
                requirements=processing_requirements,
                evidence_by_requirement=_feedback_evidence,
                guard_status=str(
                    _integrity_report.get("overall_status") or ""),
                generate_cases=_feedback_generate,
                review_cases=_feedback_review,
                validate_cases=_feedback_validate,
                quality_cases=_feedback_quality,
                rebuild_coverage=_feedback_rebuild,
                max_rounds=int(os.environ.get(
                    "UAT_COVERAGE_REACT_MAX_ROUNDS", "1")),
                max_model_calls=int(os.environ.get(
                    "UAT_COVERAGE_REACT_MAX_CALLS", "2")),
                max_targets=int(os.environ.get(
                    "UAT_COVERAGE_REACT_MAX_TARGETS", "20")),
                require_evidence=True,
                run_id=run_id,
            )
            _accepted_cases = list(
                coverage_feedback_report.get("accepted_cases") or [])
            if _accepted_cases:
                _known_ids = {
                    str(getattr(case, "test_case_id", "") or "")
                    for case in final_test_cases}
                for case in _accepted_cases:
                    if str(getattr(case, "test_case_id", "") or "") not in _known_ids:
                        final_test_cases.append(case)
                        _known_ids.add(
                            str(getattr(case, "test_case_id", "") or ""))
                quality_reports.extend(
                    coverage_feedback_report.get("accepted_quality") or [])
                review_result = dict(review_result or {})
                review_result["coverage_feedback"] = (
                    coverage_feedback_report.get("accepted_review") or {})
                generation_plan["coverage_feedback"] = {
                    "status": coverage_feedback_report.get("status"),
                    "stop_reason": coverage_feedback_report.get("stop_reason"),
                    "accepted_case_ids": coverage_feedback_report.get(
                        "accepted_case_ids") or [],
                    "before": coverage_feedback_report.get("before"),
                    "after": coverage_feedback_report.get("after"),
                    "model_calls": coverage_feedback_report.get("model_calls"),
                }
            _feedback_disk = copy.deepcopy(coverage_feedback_report)
            _feedback_disk["accepted_cases"] = [
                str(getattr(case, "test_case_id", "") or "")
                for case in coverage_feedback_report.get(
                    "accepted_cases") or []]
            _feedback_disk["accepted_quality"] = []
            _feedback_dir = (
                run_output_dir / "bank_v1" if bank_v1_enabled
                else run_output_dir / "enhancement_integrity")
            save_run_json(
                _feedback_dir / "coverage_feedback.json",
                _feedback_disk)
            print("[Coverage Feedback]", coverage_feedback_report.get("status"),
                  "| stop=", coverage_feedback_report.get("stop_reason"),
                  "| targets=", len(coverage_feedback_report.get("targets") or []),
                  "| accepted=", len(
                      coverage_feedback_report.get("accepted_case_ids") or []),
                  "| calls=", coverage_feedback_report.get("model_calls"),
                  flush=True)
        except Exception as _feedback_exc:
            print("[Coverage Feedback] UNAVAILABLE:",
                  type(_feedback_exc).__name__,
                  str(_feedback_exc)[:300],
                  "| generation result unchanged", flush=True)

    # =====================================================
    # 11.5 Governed Repair final per-Case classification
    #
    # The graph is the only owner of automatic Repair.  Its repair_agent state
    # carries the real per-Case versions / Validator / Reviewer results for the
    # initial review and every Repair round.  This block applies the product
    # rules (PASS lock, FALSE isolation, NEED HUMAN legal-version rollback)
    # BEFORE coverage, authoritative validation, Final Gate, Excel and History.
    # A classification failure must fail the Run; it must never invent PASS.
    # =====================================================
    governed_repair_rows: dict = {}
    governed_repair_excluded: list = []
    governed_repair_rollbacks: list = []
    governed_repair_counts: dict = {}
    try:
        from bank_uat.governed_repair import (
            apply_case_classification as _gov_apply_classification,
            case_fingerprint as _gov_case_fingerprint,
            classification_summary as _gov_classification_summary,
            classify_cases as _gov_classify_cases,
            finalize_classification as _gov_finalize_classification,
        )

        _gov_agent = dict(result.get("repair_agent") or {})
        _gov_prevalidated: dict[str, dict] = {}
        _gov_feedback_cases: list = []
        _gov_feedback_review: dict = {}
        _gov_feedback_quality: list = []
        try:
            _cf_report = coverage_feedback_report  # noqa: F821
            if isinstance(_cf_report, dict):
                _gov_feedback_cases = list(
                    _cf_report.get("accepted_cases") or [])
                _gov_feedback_review = dict(
                    _cf_report.get("accepted_review") or {})
                _gov_feedback_quality = list(
                    _cf_report.get("accepted_quality") or [])
        except NameError:
            _gov_feedback_cases = []
        if (_gov_feedback_cases
                and _gov_feedback_review.get("passed") is True):
            for _case in _gov_feedback_cases:
                _cid = str(getattr(_case, "test_case_id", "") or "")
                _quality = next(
                    (_row for _row in _gov_feedback_quality
                     if isinstance(_row, dict)
                     and str(_row.get("test_case_id") or "") == _cid),
                    None)
                if _cid and _quality is not None and _quality.get(
                        "passed") is True:
                    _gov_prevalidated[_cid] = {
                        "version": _gov_case_fingerprint(_case),
                        "source": "COVERAGE_FEEDBACK_REAL_REVIEW",
                    }

        _gov_case_ids = [
            str(getattr(_case, "test_case_id", "") or "")
            for _case in final_test_cases
            if str(getattr(_case, "test_case_id", "") or "")]
        governed_repair_rows = _gov_classify_cases(
            _gov_agent,
            case_ids=_gov_case_ids,
            manual_review_ids=list(manual_review_case_ids or []),
            deleted_ids=list(result.get("deleted_test_case_ids") or []),
            prevalidated=_gov_prevalidated,
        )
        _gov_applied = _gov_apply_classification(
            final_test_cases, governed_repair_rows, _gov_agent)
        final_test_cases = list(_gov_applied.get("final_cases") or [])
        governed_repair_excluded = list(
            _gov_applied.get("excluded_cases") or [])
        governed_repair_rollbacks = list(
            _gov_applied.get("rollbacks") or [])
        governed_repair_counts = _gov_classification_summary(
            governed_repair_rows)

        # A stale manual flag from an earlier round must not block a final PASS.
        manual_review_case_ids[:] = [
            _cid for _cid in (manual_review_case_ids or [])
            if not (
                _cid in governed_repair_rows
                and governed_repair_rows[_cid].get("classification") == "PASS")]
        for _row in governed_repair_rows.values():
            if (_row.get("classification") == "NEED_HUMAN"
                    and _row.get("case_id") not in manual_review_case_ids):
                manual_review_case_ids.append(_row["case_id"])

        # Restore the real Validator result of a rolled-back legal version.
        _rollback_by_case = {
            str(item.get("case_id") or ""): item
            for item in governed_repair_rollbacks if isinstance(item, dict)}
        for _report in (quality_reports or []):
            if not isinstance(_report, dict):
                continue
            _cid = str(_report.get("test_case_id") or "")
            _rollback = _rollback_by_case.get(_cid)
            if not _rollback:
                continue
            _state = (_gov_agent.get("cases") or {}).get(_cid) or {}
            _round = int(_state.get("legal_round") or 0)
            _attempt = ((_gov_agent.get("attempts") or {}).get(
                str(_round)) or {}).get("case_results") or {}
            _legal = _attempt.get(_cid) or {}
            if _legal:
                _report.update({
                    "passed": bool(_legal.get("validator_passed") is True),
                    "score": _legal.get("validator_score"),
                    "problems": list(
                        _legal.get("validator_problems") or []),
                    "source": "RESTORED_LEGAL_VERSION",
                    "final_case_version": _rollback.get("to_version"),
                })

        # Bind every final Reviewer Issue to the adopted Case version instead
        # of exposing a later failing version's verdict as the final one.
        review_result = dict(review_result or {})
        _final_version_by_case = {
            str(row.get("case_id") or ""): str(
                row.get("final_version") or "")
            for row in governed_repair_rows.values()}
        for _issue in (review_result.get("issues") or []):
            if not isinstance(_issue, dict):
                continue
            _cid = str(_issue.get("test_case_id") or "")
            _row = governed_repair_rows.get(_cid)
            if _row is None:
                continue
            _issue["governed_classification"] = _row.get("classification")
            _issue["final_case_version"] = _final_version_by_case.get(_cid, "")
            _issue["reviewer_case_version"] = str(
                _issue.get("case_version") or "")
            _issue["applied_to_final_case"] = bool(
                _final_version_by_case.get(_cid, "")
                and _issue.get("case_version")
                and str(_issue.get("case_version"))
                == _final_version_by_case.get(_cid))
        review_result["governed_repair"] = {
            "schema_version": "BANK_V1_GOVERNED_REPAIR_SUMMARY_V1",
            "counts": dict(governed_repair_counts),
            "excluded_cases": governed_repair_excluded,
            "rollbacks": governed_repair_rollbacks,
            "max_rounds": 3,
        }
        _gov_payload = _gov_finalize_classification(
            run_output_dir, run_id,
            rows=governed_repair_rows,
            excluded=governed_repair_excluded,
            rollbacks=governed_repair_rollbacks,
            agent=_gov_agent)
        save_run_json(
            run_output_dir / "repair_loop" / "summary.json",
            {
                "schema_version": "BANK_V1_GOVERNED_REPAIR_SUMMARY_V1",
                "run_id": run_id,
                "max_rounds": 3,
                "counts": dict(governed_repair_counts),
                "cases": governed_repair_rows,
                "excluded_cases": governed_repair_excluded,
                "rollbacks": governed_repair_rollbacks,
                "attempts": _gov_payload.get("attempts"),
            })
        print(
            "[Governed Repair] final classification:",
            governed_repair_counts,
            "| excluded:", len(governed_repair_excluded),
            "| rollbacks:", len(governed_repair_rollbacks),
            "| max_rounds=3",
            flush=True)
    except Exception as _governed_exc:
        raise RuntimeError(
            "GOVERNED_REPAIR_FINALIZATION_FAILED: "
            f"{type(_governed_exc).__name__}: {_governed_exc}") from _governed_exc

    final_ac_coverage = None
    try:
        final_ac_coverage = build_final_ac_coverage(
            processing_requirements,
            final_test_cases,
            generation_plan=generation_plan,
            requirement_gaps=_state_requirement_gaps,
            generation_failures=generation_failures,
            run_id=run_id,
            require_formal_identity=True,
        )
        _coverage_dir = (
            run_output_dir / "bank_v1" if bank_v1_enabled
            else run_output_dir / "enhancement_integrity")
        _coverage_path = _coverage_dir / "final_ac_coverage.json"
        if bank_v1_enabled:
            save_bank_v1_json(_coverage_path, final_ac_coverage)
        else:
            save_run_json(_coverage_path, final_ac_coverage)
        print(
            "[Final AC Coverage]",
            final_ac_coverage.get("candidate_coverage_status"),
            "| formal=", final_ac_coverage.get("total_formal_acs"),
            "| candidate=", final_ac_coverage.get(
                "candidate_covered_ac_count"),
            "| invalid_refs=", final_ac_coverage.get(
                "invalid_case_reference_count"),
            "| technical=", final_ac_coverage.get(
                "technical_failure_ac_count"),
            "| note=candidate coverage is not a quality PASS",
            flush=True)
    except Exception as _final_ac_exc:
        print("[Final AC Coverage] UNAVAILABLE:",
              type(_final_ac_exc).__name__,
              str(_final_ac_exc)[:300],
              "| final status unchanged", flush=True)

    graph_passed = (
        result.get(
            "passed",
            False
        )
    )
    graph_final_status = str(result.get("final_status") or "")

    retry_count = (
        result.get(
            "retry_count",
            0
        )
    )

    selective_retry_count = (
        result.get(
            "selective_retry_count",
            0
        )
    )

    deleted_test_case_ids = list(
        result.get(
            "deleted_test_case_ids",
            []
        )
    )

    error = (
        result.get(
            "error",
            ""
        )
    )

    # ---- Reviewer 同一次批量调用产出的语义判断（不额外调用模型）----
    # 必须先落盘并校验，后面的 case_evidence 才能消费“当前版本”的逐 AC 结果。
    _semantic_store = None
    try:
        from bank_uat.semantic_cache import (
            SCHEMA_VERSION as _SEM_SCHEMA, active_verdicts as _active_verdicts,
        )
        _semantic_store = (result.get("semantic_store")
                           if isinstance(result, dict) else None)
        if isinstance(_semantic_store, dict):
            _semantic_store = dict(_semantic_store)
            _semantic_store.setdefault("model", selected_generation_model)
            _semantic_store.setdefault("source", "SAME_REVIEWER_BATCH_CALL")
            _semantic_store.setdefault(
                "ac_text_source", "Requirements / approved clarifications (never regenerated)")
            save_bank_v1_json(
                run_output_dir / "bank_v1" / "reviewer_semantics.json", _semantic_store)
            _active = _active_verdicts(_semantic_store)
            print("[BANK_V1][Reviewer] semantic store saved:",
                  len(_semantic_store.get("cases") or {}), "cases |",
                  "effective=", len(_active),
                  "| schema=", _SEM_SCHEMA,
                  "| output=bank_v1/reviewer_semantics.json", flush=True)
        else:
            print("[BANK_V1][Reviewer] semantic store 缺失；"
                  "本 Run 的 Case 语义记为 NOT_EVALUATED", flush=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError) as _sem_exc:
        print("[BANK_V1][Reviewer] semantic store UNAVAILABLE:",
              type(_sem_exc).__name__, str(_sem_exc)[:200], flush=True)

    _initial_report = None
    _final_report = None
    if bank_v1_enabled:
        print("[BANK_V1][Validator] Running independent checks on original Initial/Final cases", flush=True)
        try:
            _bank_reqs = bank_v1_source_requirements
            # Deterministic contract: Planner/Generator/Reviewer/Validator all
            # see this same Verified Enhanced AC sequence and original indices.
            for _req_entry in _bank_reqs:
                _formal = list(_req_entry.get("formal_ac_identity") or [])
                _actual = [str(_text).strip()
                           for _text in (_req_entry.get("acceptance_criteria")
                                         or [])]
                if len(_formal) != len(_actual):
                    raise RuntimeError(
                        "BANK_V1 Validator 正式 AC 数量与 Verified Enhanced 不一致。")
                for _formal_item, _actual_text in zip(_formal, _actual):
                    if (int(_formal_item.get("index") or 0) < 1
                            or str(_formal_item.get("text") or "").strip()
                            != _actual_text):
                        raise RuntimeError(
                            "BANK_V1 Validator 正式 AC 原始编号/文本不一致。")
            _initial_records = bank_v1_case_records(initial_test_cases)
            _final_records = bank_v1_case_records(final_test_cases)
            _bind_formal_case_evidence(
                _initial_records, processing_requirements)
            _bind_formal_case_evidence(
                _final_records, processing_requirements)
            _native_claims_doc = None
            _native_claims_path = (
                run_output_dir / 'bank_v1' / 'generator_ac_claims.json')
            if _native_claims_path.is_file():
                try:
                    _native_claims_doc = json.loads(
                        _native_claims_path.read_text(encoding='utf-8'))
                except (OSError, ValueError, TypeError):
                    _native_claims_doc = None
            _run_identity = os.environ.get("UAT_APP_RUN_ID", "").strip()
            _initial_report = validate_cases(
                _bank_reqs, _initial_records, native_claims=_native_claims_doc,
                run_id=_run_identity)
            _final_report = validate_cases(
                _bank_reqs, _final_records, native_claims=_native_claims_doc,
                run_id=_run_identity)
            save_bank_v1_json(run_output_dir / 'bank_v1' / 'initial_validation.json', _initial_report)
            save_bank_v1_json(run_output_dir / 'bank_v1' / 'final_validation.json', _final_report)
            print('[BANK_V1][Validator] Initial:', _initial_report.get('counts', {}),
                  '| Final:', _final_report.get('counts', {}), flush=True)
            # ---- AC attribution written BY THE GENERATOR (same model call) ----
            # This sidecar is a CLAIM, not a verified verdict.  It must exist
            # before the evidence audit so that audit consumes this Run's
            # attribution instead of relying on an implicit ordering.
            _ac_cases = {}
            try:
                for _tc in final_test_cases:
                    _cid = str(getattr(_tc, 'test_case_id', '') or '').strip()
                    if not _cid:
                        continue
                    _ac_cases[_cid] = {
                        'requirement_id': str(getattr(_tc, 'requirement_id', '') or ''),
                        'ac_ref': str(getattr(_tc, 'ac_ref', '') or '').strip(),
                        'ac_reason': str(getattr(_tc, 'ac_reason', '') or '').strip(),
                    }
                save_bank_v1_json(run_output_dir / 'bank_v1' / 'ac_ref.json', {
                    'schema_version': 'BANK_V1_AC_ATTRIBUTION_V1',
                    'run_id': run_id,
                    'model': selected_generation_model,
                    'generator_prompt_version': generator_prompt_version,
                    'source': 'GENERATOR_SAME_CALL',
                    'verified_by_independent_judge': False,
                    'note': '由生成器在同一次调用中给出，未经独立校验；人工确认写入 ac_review.json。',
                    'cases': _ac_cases,
                })
                _ac_filled = sum(1 for _v in _ac_cases.values() if _v['ac_ref'])
                print(f'[BANK_V1][AC Attribution] cases={len(_ac_cases)} | '
                      f'filled={_ac_filled} | output=bank_v1/ac_ref.json', flush=True)
            except (OSError, ValueError, TypeError, AttributeError) as _acr_exc:
                print('[BANK_V1][AC Attribution] UNAVAILABLE:', type(_acr_exc).__name__,
                      str(_acr_exc)[:200], '| generation result unchanged', flush=True)

            # ---- Validate Reviewer semantics against the CURRENT case text ----
            # Exact content fingerprints first; for legacy stores whose Excel
            # hash cannot be reproduced, require every claimed-AC evidence
            # excerpt to still appear in this case.  Never invent per-AC data.
            _validated_semantics = {}
            _semantic_skipped = 0
            try:
                from bank_uat.semantic_cache import active_verdicts as _active_verdicts
                from bank_uat.validation import semantic_verdicts_current as _sem_current
                _initial_by_id = {str(_r.get('test_case_id') or ''): _r
                                  for _r in _initial_records}
                _final_by_id = {str(_r.get('test_case_id') or ''): _r
                                for _r in _final_records}
                _source_by_requirement = {}
                for _req in (_bank_reqs or []):
                    if not isinstance(_req, dict):
                        continue
                    _rid = str(_req.get('requirement_id') or '')
                    if _rid:
                        _source_by_requirement[_rid] = ' '.join(
                            str(_req.get(key) or '') for key in (
                                'source_text', 'description', 'title',
                                'acceptance_criteria'))
                for _cid, _entry in _active_verdicts(_semantic_store).items():
                    _record = _final_by_id.get(_cid) or _initial_by_id.get(_cid)
                    if _record is None:
                        _semantic_skipped += 1
                        continue
                    _ac_ref = str((_ac_cases.get(_cid) or {}).get('ac_ref') or '')
                    _match = _sem_current(
                        _entry, _record, _ac_ref,
                        source_text=_source_by_requirement.get(
                            str(_record.get('requirement_id') or ''), ''))
                    if _match == 'MISMATCH':
                        _semantic_skipped += 1
                        continue
                    _verified_entry = dict(_entry)
                    _verified_entry['fingerprint_check'] = _match
                    _validated_semantics[_cid] = _verified_entry
                print('[BANK_V1][Validator] Reviewer semantics used:',
                      len(_validated_semantics), '| stale skipped:', _semantic_skipped,
                      flush=True)
            except (TypeError, ValueError, KeyError, AttributeError, ImportError) as _sem_audit_exc:
                print('[BANK_V1][Validator] Reviewer semantics unavailable for audit:',
                      type(_sem_audit_exc).__name__, str(_sem_audit_exc)[:200], flush=True)

            # Evidence is associated with the actual saved Initial/Final cases
            # during this Run, without adding an Excel column or changing the
            # Generator / Reviewer / Repair contract. Every retrospective link
            # remains explicitly POST_HOC_CANDIDATE, never generator-supplied.
            try:
                _generator_ac_claims = None
                _generator_claims_path = (
                    run_output_dir / 'bank_v1' / 'generator_ac_claims.json')
                if _generator_claims_path.is_file():
                    try:
                        _generator_ac_claims = json.loads(
                            _generator_claims_path.read_text(encoding='utf-8'))
                    except (OSError, ValueError, TypeError):
                        _generator_ac_claims = None
                _ac_initial = audit_case_evidence(
                    _bank_reqs, _initial_records,
                    ac_attribution=_ac_cases,
                    semantic_verdicts=_validated_semantics,
                    generator_ac_claims=_generator_ac_claims,
                    run_id=run_id)
                _ac_final = audit_case_evidence(
                    _bank_reqs, _final_records,
                    ac_attribution=_ac_cases,
                    semantic_verdicts=_validated_semantics,
                    generator_ac_claims=_generator_ac_claims,
                    run_id=run_id)
                _case_evidence = {
                    'schema_version': 'BANK_V1_CASE_AC_TRACE_V1',
                    'run_id': run_id,
                    'model': selected_generation_model,
                    'generator_prompt_version': generator_prompt_version,
                    'recording_stage': 'POST_GRAPH_OUTPUT_DETERMINISTIC_AC_MAPPING',
                    'source': 'Requirements_Base.json + approved clarifications',
                    'clarification_source': (
                        'bank_v1/clarifications_applied.json'
                        if (run_output_dir / 'bank_v1' /
                            'clarifications_applied.json').is_file() else ''),
                    'original_uat_modified': False,
                    'ac_mapping_is_not_gold_benchmark': True,
                    'evidence_provenance_policy': (
                        'POST_HOC_CANDIDATE is NOT model-provided evidence; '
                        'no PASS without reliable original citation'),
                    'reviewer_semantics': {
                        'source': 'bank_v1/reviewer_semantics.json',
                        'used': len(_validated_semantics),
                        'skipped_stale': _semantic_skipped,
                    },
                    'initial': _ac_initial,
                    'final': _ac_final,
                }
                save_bank_v1_json(run_output_dir / 'bank_v1' / 'case_evidence.json',
                                  _case_evidence)
                if isinstance(_final_report, dict):
                    _final_report['counts_v2'] = _ac_final.get('counts_v2')
                    # Keep the strict evidence V1 layer separate.  Final Gate
                    # must not use V2 semantic/AC attribution to erase it.
                    _final_report['evidence_counts'] = _ac_final.get('counts')
                    _final_report['evidence_counts_source'] = (
                        'bank_v1/case_evidence.json::ac_audit.v1')
                    _final_report['dimension_counts'] = _ac_final.get('dimension_counts')
                    # Persist BEFORE Final Gate, so the gate verdict can be
                    # reproduced from final_validation.json alone.
                    _final_report['counts_v2_source'] = (
                        'bank_v1/case_evidence.json::ac_audit')
                    _final_report['counts_v2_count_unit'] = 'CASE'
                    _final_report['counts_v2_evidence_layer'] = (
                        'CASE_LEVEL_INDEPENDENT_VALIDATOR')
                    save_bank_v1_json(
                        run_output_dir / 'bank_v1' / 'final_validation.json',
                        _final_report)
                # Execution Readiness is a separate dimension: an AC can be
                # evidenced and still require a concrete notification channel
                # or test environment before a tester can execute it.
                _gap_types_by_requirement = {}
                _gap_source = []
                _gap_report_data = locals().get('_gap_report')
                if isinstance(_gap_report_data, dict):
                    _gap_source = [
                        _gap
                        for _req_entry in (
                            _gap_report_data.get('requirements') or [])
                        for _gap in (_req_entry.get('gaps') or [])
                        if isinstance(_gap, dict)]
                if not _gap_source:
                    _gap_source = [
                        _gap for _gap in (_state_requirement_gaps or [])
                        if isinstance(_gap, dict)]
                for _gap in _gap_source:
                    _g_rid = str(_gap.get('requirement_id') or '')
                    _g_type = str(_gap.get('gap_type') or '')
                    if not _g_rid and isinstance(_gap_report_data, dict):
                        for _req_entry in (_gap_report_data.get('requirements') or []):
                            if _gap in (_req_entry.get('gaps') or []):
                                _g_rid = str(_req_entry.get('requirement_id') or '')
                                break
                    if _g_rid and _g_type.startswith('NOTIFICATION_'):
                        _gap_types_by_requirement.setdefault(_g_rid, []).append(_g_type)
                _readiness_cases = []
                for _ev_case in (_ac_final.get('case_results') or []):
                    _r_rid = str(_ev_case.get('requirement_id') or '')
                    _missing = sorted(set(_gap_types_by_requirement.get(_r_rid, [])))
                    _readiness_cases.append({
                        'case_id': _ev_case.get('case_id'),
                        'requirement_id': _r_rid,
                        'status': ('UNKNOWN' if _missing else 'READY'),
                        'advisory_gaps': _missing,
                        'missing': [],
                        'evidence_status': _ev_case.get('status_v2'),
                        'note': ('通知渠道/时限/内容属于 Requirement Gap；'
                                 '未提供可用执行环境与观察路径，因此状态为 UNKNOWN，'
                                 '不自动判为 NEEDS_ENVIRONMENT。'
                                 if _missing else
                                 '未发现已记录的执行准备缺口。'),
                    })
                save_bank_v1_json(
                    run_output_dir / 'bank_v1' / 'execution_readiness.json',
                    {'schema_version': 'BANK_V1_EXECUTION_READINESS_V1',
                     'run_id': run_id,
                     'source_requirement_modified': False,
                     'status_values': ['READY', 'UNKNOWN', 'NEEDS_ENVIRONMENT'],
                     'cases': _readiness_cases})
                print('[BANK_V1][AC Trace] Saved: bank_v1/case_evidence.json '
                      '| Initial=', len(_ac_initial.get('case_results', [])),
                      '| Final=', len(_ac_final.get('case_results', [])),
                      '| reviewer_semantics_used=', len(_validated_semantics),
                      '| source=Base Requirement | status=independent sidecar '
                      '| post-hoc candidates cannot become PASS', flush=True)
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as _ac_exc:
                # An optional audit cannot modify the quality gate, cases or
                # the already-exportable original Initial/Final results.
                print('[BANK_V1][AC Trace] UNAVAILABLE:', type(_ac_exc).__name__,
                      str(_ac_exc)[:350], '| generation result unchanged', flush=True)
            print('[BANK_V1][Benchmark] NOT EXECUTED in Generation; run only in evaluation_app.py with human Gold.', flush=True)

            # ---- Optional independent semantic judge (OFF by default) ----
            # Kept as an opt-in research check. It costs one extra model call,
            # so it no longer runs for every generation now that ac_ref exists.
            if os.environ.get('UAT_SEMANTIC_JUDGE', '0').strip() == '1':
                try:
                    from bank_uat.semantic_runner import judge_and_write

                    print('[BANK_V1][Semantic] STARTING | model=' + str(selected_generation_model)
                          + ' | output=bank_v1/semantic_judge.json', flush=True)
                    _sem_client = create_llm_client(
                        backend='direct_api', model=selected_generation_model, timeout=300)
                    _sem_status = judge_and_write(
                        run_output_dir,
                        {'requirements': bank_v1_source_requirements},
                        _final_records,
                        model=selected_generation_model,
                        client=_sem_client,
                        deterministic=_final_report,
                        case_file='UAT_Final.xlsx',
                        force=True,
                    )
                    if _sem_status.get('status') == 'WRITTEN':
                        print('[BANK_V1][Semantic] COMPLETED:', _sem_status.get('counts'),
                              '| cases=', _sem_status.get('cases'),
                              '| deterministic_override=', _sem_status.get('overrides'),
                              '| quality judgement only, not compliance audit', flush=True)
                    else:
                        print('[BANK_V1][Semantic] SKIPPED:', _sem_status.get('status'),
                              _sem_status.get('reason'), flush=True)
                except Exception as _sem_exc:  # noqa: BLE001 - optional sidecar
                    # Never convert a recoverable post-processing failure into a
                    # failed generation; the Run stays complete and exportable.
                    print('[BANK_V1][Semantic] UNAVAILABLE:', type(_sem_exc).__name__,
                          str(_sem_exc)[:300], '| generation result unchanged', flush=True)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            save_bank_v1_json(run_output_dir / 'bank_v1' / 'validation_error.json', {
                'error_type': type(exc).__name__, 'error': str(exc)[:1000]})
            print('[BANK_V1][Validator] Report generation unavailable:',
                  type(exc).__name__, str(exc)[:350], flush=True)
    else:
        # Non-BANK formal runs still use the same deterministic Validator on
        # the Verified Enhanced cases; only BANK-specific AC sidecars differ.
        try:
            from bank_uat.integration import bank_v1_case_records
            from bank_uat.validation import validate_cases
            _nonbank_reqs = []
            for _req in processing_requirements:
                _snapshot = requirement_to_snapshot_dict(_req)
                _snapshot["source_text"] = "\n".join([
                    str(getattr(_req, "description", "") or ""),
                    *[str(ac) for ac in (
                        getattr(_req, "acceptance_criteria", []) or [])],
                ]).strip()
                _nonbank_reqs.append(_snapshot)
            _initial_records = bank_v1_case_records(initial_test_cases)
            _final_records = bank_v1_case_records(final_test_cases)
            _bind_formal_case_evidence(
                _initial_records, processing_requirements)
            _bind_formal_case_evidence(
                _final_records, processing_requirements)
            _initial_report = validate_cases(
                _nonbank_reqs, _initial_records)
            _final_report = validate_cases(
                _nonbank_reqs, _final_records)
            _nonbank_audit_dir = (
                run_output_dir / "enhancement_integrity")
            save_run_json(
                _nonbank_audit_dir / "initial_validation.json",
                _initial_report)
            save_run_json(
                _nonbank_audit_dir / "final_validation.json",
                _final_report)
            print("[Validator] Initial:", _initial_report.get("counts", {}),
                  "| Final:", _final_report.get("counts", {}),
                  "| output=enhancement_integrity/final_validation.json",
                  flush=True)
        except (OSError, ValueError, TypeError, KeyError, AttributeError,
                ImportError) as exc:
            print("[Validator] Non-BANK report generation unavailable:",
                  type(exc).__name__, str(exc)[:350], flush=True)

    # =====================================================
    # Generation Fail Fast
    #
    # Adaptive Generator 会先自动缩小 Batch。
    # 只有在所有分支都无法得到 Test Case / Requirement Gap
    # 且 Graph 返回 error 时才终止。
    #
    # 不继续执行 Coverage、
    # Traceability 和 Excel Export。
    # =====================================================

    if error and not generated_cases:

        raise RuntimeError(
            "UAT Adaptive Generation 失败："
            f"{error}"
        )

    if generated_cases and not initial_test_cases:

        raise RuntimeError(
            "Graph 已生成 Test Case，"
            "但没有返回 initial_test_cases。"
            "请确认 src/graph/uat_workflow.py "
            "已启用 Initial UAT 快照。"
        )

    # =====================================================
    # Adaptive Generation Summary
    # =====================================================

    print(
        "\n--- Adaptive Generation ---"
    )

    print(
        "Generation Batch Attempt Count:",
        len(
            generation_batches
        )
    )

    print(
        "Generation Technical Failure Count:",
        len(
            generation_failures
        )
    )

    if generation_plan:

        print(
            "Generation Complexity Level:",
            generation_plan.get(
                "document_complexity",
                {}
            ).get(
                "complexity_level",
                "UNKNOWN"
            )
        )

        print(
            "Generation Complexity Units:",
            generation_plan.get(
                "document_complexity",
                {}
            ).get(
                "complexity_units",
                0
            )
        )

        print(
            "Generation Initial Batch Count:",
            generation_plan.get(
                "initial_batch_count",
                0
            )
        )

    # =====================================================
    # 10. Generated Test Cases - 简洁日志
    #
    # Test Case 完整内容已经保存在 Initial / Final Excel，
    # 这里不再逐条打印 Scenario，避免日志重复过长。
    # =====================================================

    print(
        "\n--- Generated Test Cases ---"
    )

    print(
        "Generated Test Case Count:",
        len(
            generated_cases
        )
    )

    # =====================================================
    # 11. Python Quality - 简洁日志
    #
    # PASS 案例不再逐条打印；
    # 如果存在 FAIL，只输出失败案例与问题。
    # =====================================================

    print(
        "\n--- Python Quality Check ---"
    )

    failed_quality_reports = [
        report
        for report in quality_reports
        if not report.get(
            "passed",
            False
        )
    ]

    print(
        "Python Quality Report Count:",
        len(
            quality_reports
        )
    )

    print(
        "Python Quality Failed Count:",
        len(
            failed_quality_reports
        )
    )

    for report in failed_quality_reports:

        print(
            "Quality FAIL:",
            report.get(
                "test_case_id",
                ""
            ),
            "| Score:",
            report.get(
                "score",
                0
            )
        )

        for problem in report.get(
            "problems",
            []
        ):

            print(
                "   -",
                problem
            )

    # =====================================================
    # 12. Final Reviewer Semantic Review
    #
    # 最终 Reviewer 的问题详情只在这里保留一次。
    # Review History 中不再重复打印相同 Description / Suggestion。
    # =====================================================

    print(
        "\n--- AI Reviewer Agent Semantic Review ---"
    )

    if review_result:

        semantic_passed = bool(
            review_result.get(
                "passed",
                False
            )
        )

        print(
            "Semantic Review:",
            (
                "PASS"
                if semantic_passed
                else "FAIL"
            )
        )

        print(
            "Summary:",
            review_result.get(
                "summary",
                ""
            )
        )

        uncovered_requirement_ids = (
            review_result.get(
                "uncovered_requirement_ids",
                []
            )
        )

        print(
            "Semantic Review Uncovered Requirements:",
            uncovered_requirement_ids
        )

        issues = (
            review_result.get(
                "issues",
                []
            )
        )

        print(
            "Semantic Review Issue Count:",
            len(
                issues
            )
        )

        for issue in issues:

            print(
                "Issue:",
                issue.get(
                    "requirement_id",
                    ""
                ),
                "|",
                issue.get(
                    "test_case_id",
                    ""
                ),
                "|",
                issue.get(
                    "issue_type",
                    ""
                ),
                "| Action:",
                issue.get(
                    "recommended_action",
                    ""
                )
            )

            description = str(
                issue.get(
                    "description",
                    ""
                )
                or ""
            ).strip()

            suggestion = str(
                issue.get(
                    "suggestion",
                    ""
                )
                or ""
            ).strip()

            if description:

                print(
                    "  Description:",
                    description
                )

            if suggestion:

                print(
                    "  Suggestion:",
                    suggestion
                )

    else:

        print(
            "没有 AI Semantic Review 结果"
        )

    # =====================================================
    # 13. Review History - 简洁日志
    #
    # 每轮只显示：
    # Attempt / Case Count / Python / Semantic / Final Result
    # 以及 Issue ID + Action。
    #
    # 最终 Reviewer 的详细 Description / Suggestion
    # 已在上一节输出，不再重复。
    # =====================================================

    print(
        "\n--- Review History ---"
    )

    if review_history:

        for history_item in review_history:

            attempt = (
                history_item.get(
                    "attempt",
                    0
                )
            )

            python_passed = bool(
                history_item.get(
                    "python_passed",
                    False
                )
            )

            semantic_passed = bool(
                history_item.get(
                    "semantic_passed",
                    False
                )
            )

            attempt_passed = bool(
                history_item.get(
                    "final_passed",
                    False
                )
            )

            test_case_count = (
                history_item.get(
                    "test_case_count",
                    0
                )
            )

            history_review = (
                history_item.get(
                    "review_result",
                    {}
                )
            )

            history_issues = (
                history_review.get(
                    "issues",
                    []
                )
            )

            print(
                f"Attempt {attempt}"
                f" | Cases={test_case_count}"
                f" | Python={'PASS' if python_passed else 'FAIL'}"
                f" | Semantic={'PASS' if semantic_passed else 'FAIL'}"
                f" | Result={'PASS' if attempt_passed else 'FAIL'}"
                f" | Issues={len(history_issues)}"
            )

            for issue in history_issues:

                print(
                    "  Issue:",
                    issue.get(
                        "requirement_id",
                        ""
                    ),
                    "|",
                    issue.get(
                        "test_case_id",
                        ""
                    ),
                    "|",
                    issue.get(
                        "issue_type",
                        ""
                    ),
                    "| Action:",
                    issue.get(
                        "recommended_action",
                        ""
                    )
                )

                # Log the original Reviewer rationale for failed attempts.
                # This is display/traceability only: no Reviewer decision,
                # action, prompt, case, or Excel content is changed.
                if not attempt_passed:
                    _issue_description = str(issue.get("description") or "").strip()
                    _issue_suggestion = str(issue.get("suggestion") or "").strip()
                    if _issue_description:
                        print("    Description:", _issue_description)
                    if _issue_suggestion:
                        print("    Suggestion:", _issue_suggestion)

    else:

        print(
            "没有 Review History"
        )

    # =====================================================
    # 14. Graph Result - 关键状态
    #
    # 以下 marker 被 app.py 用于结果解析，保持不变。
    # =====================================================

    print(
        "\n--- Graph Result ---"
    )

    print(
        "Batch Retry Count:",
        retry_count
    )

    print(
        "Selective Repair Count:",
        selective_retry_count
    )

    print(
        "Deleted Test Case IDs:",
        deleted_test_case_ids
    )

    print(
        "Manual Review Test Case IDs:",
        manual_review_case_ids
    )

    if error:

        print(
            "Error:",
            error
        )

    # =====================================================
    # 15. 当前结果
    #
    # 只要 Generator 已成功生成 Test Case，
    # 就保留当前测试集用于：
    #   - Coverage
    #   - Traceability
    #   - Excel Export
    #
    # Semantic Review 如果仍未通过，
    # 当前测试集标记为“待修正”，
    # 但不会被清空。
    # =====================================================

    all_ai_test_cases = (
        final_test_cases
    )

    all_quality_reports = (
        quality_reports
    )

    if graph_passed:

        print(
            "✅ Batch UAT 已通过全部质量检查，"
            "当前测试集状态为已通过。"
        )

    else:

        print(
            "⚠️ Batch UAT 已完成生成、Reviewer Agent 审查"
            "与 Selective Repair，"
            "但仍存在待修正或人工确认问题。"
            "当前测试集继续保留用于 "
            "Coverage、Traceability 和 Excel。"
        )

    # =====================================================
    # 16. LangGraph Generation Summary - 阶段摘要
    # =====================================================

    print(
        "\n===== LangGraph Batch Generation Summary ====="
    )

    print(
        "处理 Requirement 数量：",
        len(
            processing_requirements
        )
    )

    print(
        "Generator Agent Initial Test Case 数量：",
        len(
            initial_test_cases
        )
    )

    print(
        "Selective Repair 后 Final Test Case 数量：",
        len(
            final_test_cases
        )
    )

    # =====================================================
    # 17. Coverage Analysis
    # =====================================================

    print(
        "\n===== AI Coverage Analysis ====="
    )

    initial_coverage_report = (
        CoverageAnalyzer.calculate(
            requirements=(
                processing_requirements
            ),
            test_cases=(
                initial_test_cases
            )
        )
    )

    coverage_report = (
        CoverageAnalyzer.calculate(
            requirements=(
                processing_requirements
            ),
            test_cases=(
                final_test_cases
            )
        )
    )

    print(
        "Initial Requirement Coverage：",
        initial_coverage_report[
            "coverage_rate"
        ],
        "%"
    )

    print(
        "Final Requirement Coverage：",
        coverage_report[
            "coverage_rate"
        ],
        "%"
    )

    print(
        "未覆盖 Requirement：",
        coverage_report[
            "uncovered_requirement_ids"
        ]
    )

    # =====================================================
    # 18. Traceability Matrix
    # =====================================================

    print(
        "\n===== AI Traceability Matrix ====="
    )

    initial_traceability_matrix = (
        TraceabilityBuilder.build(
            requirements=(
                processing_requirements
            ),
            test_cases=(
                initial_test_cases
            )
        )
    )

    traceability_matrix = (
        TraceabilityBuilder.build(
            requirements=(
                processing_requirements
            ),
            test_cases=(
                final_test_cases
            )
        )
    )

    for (
        requirement_id,
        case_ids
    ) in (
        traceability_matrix.items()
    ):

        print(
            requirement_id,
            "->",
            case_ids
        )

    # =====================================================
    # 19. Python Quality Summary
    # =====================================================

    print(
        "\n===== Python Quality Summary ====="
    )

    quality_passed_count = sum(
        1
        for report
        in all_quality_reports
        if report["passed"]
    )

    quality_failed_count = (
        len(all_quality_reports)
        - quality_passed_count
    )

    if all_quality_reports:

        average_score = (
            sum(
                report["score"]
                for report
                in all_quality_reports
            )
            /
            len(
                all_quality_reports
            )
        )

    else:

        average_score = 0

    print(
        "正式 Test Case 总数：",
        len(all_quality_reports)
    )

    print(
        "质量检查通过：",
        quality_passed_count
    )

    print(
        "质量检查失败：",
        quality_failed_count
    )

    print(
        "平均质量分数：",
        round(
            average_score,
            2
        )
    )

    # =====================================================
    # 20. Final Semantic Review Summary
    # =====================================================

    print(
        "\n===== AI Reviewer Agent Semantic Review Summary ====="
    )

    semantic_review_exists = (
        bool(review_result)
    )

    semantic_review_passed = (
        bool(
            review_result.get(
                "passed",
                False
            )
        )
        if semantic_review_exists
        else False
    )

    print(
        "Semantic Review Attempt 数量：",
        len(
            review_history
        )
    )

    print(
        "最终语义审查：",
        (
            "PASS"
            if semantic_review_passed
            else
            "FAIL"
        )
    )

    print(
        "Semantic Review Uncovered Requirement 数量：",
        len(
            review_result.get(
                "uncovered_requirement_ids",
                []
            )
        )
        if semantic_review_exists
        else 0
    )

    final_semantic_issues = (
        review_result.get(
            "issues",
            []
        )
        if semantic_review_exists
        else []
    )

    print(
        "Semantic Review Issue 数量：",
        len(
            final_semantic_issues
        )
    )

    # Reviewer 语义结果已在证据审计之前落盘并校验；此处不再重复保存。

    # Case-level Repair History comes from real Repair Checkpoint V3 files,
    # not from a Run-level counter.  Missing history means no escalation.
    _repair_history = build_case_repair_history(
        run_output_dir,
        run_id=run_id,
        initial_cases=initial_test_cases,
        final_cases=final_test_cases,
        review_result=review_result,
    )
    _repair_history_dir = (
        run_output_dir / "bank_v1" if bank_v1_enabled
        else run_output_dir / "enhancement_integrity")
    # The legacy Repair Checkpoint V3 history cannot represent a Case that was
    # excluded from the final legal set (FALSE).  Attach the authoritative
    # governed classification so History/API/UI keep the full three-round
    # repair record and the FALSE reason.
    _repair_history = dict(_repair_history or {})
    _repair_history["governed_repair"] = {
        "schema_version": "BANK_V1_GOVERNED_REPAIR_SUMMARY_V1",
        "run_id": run_id,
        "max_rounds": 3,
        "counts": dict(governed_repair_counts or {}),
        "cases": governed_repair_rows or {},
        "excluded_cases": governed_repair_excluded or [],
        "rollbacks": governed_repair_rollbacks or [],
    }
    save_run_json(
        _repair_history_dir / "repair_history.json",
        _repair_history)
    _current_cases_by_id = {
        str(getattr(case, "test_case_id", "") or ""): case
        for case in final_test_cases}
    _current_case_versions = {
        case_id: case_fingerprint(case)
        for case_id, case in _current_cases_by_id.items()}
    _formal_registry = build_formal_evidence_registry(
        run_output_dir, run_id)
    save_run_json(
        _repair_history_dir / "formal_evidence_registry.json",
        _formal_registry)

    # =====================================================
    # 全局 Issue Controller（统一问题类型与分流）
    #
    # 复用现有 BANK_V1 ReAct 工具，不新建第二套调查循环：
    # * 确定性问题（格式/ID）→ Python 处理
    # * 技术故障 → 原重试机制
    # * 缺业务事实 → 人工
    # * 真正语义问题 → 共享 ReAct（默认关闭，需 UAT_ISSUE_REACT_ENABLED=1）
    # =====================================================
    try:
        from bank_uat.issue_controller import GlobalIssueController
        from bank_uat.react import investigate_issue as _shared_investigate

        _issue_controller = (
            _early_issue_controller
            if _early_issue_controller is not None
            else GlobalIssueController(
                run_output_dir, run_id,
                max_model_calls=int(os.environ.get(
                    "UAT_ISSUE_MODEL_BUDGET", "2"))))
        if _issue_request_guard is None:
            _issue_request_budget = IssueRequestBudget(
                run_output_dir,
                int(os.environ.get("UAT_ISSUE_MODEL_BUDGET", "2")))
            _issue_request_guard = lambda stage, request_id="": (
                _issue_request_budget.guard(stage, request_id))
        _issue_type_map = {
            "rewrite": "STEP_EXPECT_CONTRADICTION",
            "delete": "SCENARIO_GAP",
            "manual_review": "MISSING_BUSINESS_FACT",
        }
        _react_enabled = (
            os.environ.get("UAT_ISSUE_REACT_ENABLED", "0") == "1"
            and selected_llm_backend == "direct_api"
            # The unified in-graph Governed Repair Agent already owns ReAct
            # for every reviewed Case.  Do not run a second investigation path.
            and not (result.get("repair_agent") or {}))
        _submitted = 0
        for _issue in final_semantic_issues:
            if not isinstance(_issue, dict):
                continue
            _action = str(_issue.get("recommended_action") or "manual_review").strip().lower()
            _issue_type = _issue_type_map.get(_action, "MISSING_BUSINESS_FACT")
            _target = str(_issue.get("test_case_id") or _issue.get("requirement_id") or "")
            _evidence = str(_issue.get("description") or _issue.get("reason") or "")[:600]
            _record = _issue_controller.submit(
                stage="reviewer", issue_type=_issue_type, target_id=_target,
                requirement_id=str(_issue.get("requirement_id") or ""),
                evidence=_evidence, severity="medium",
                detail={
                    "recommended_action": _action,
                    "target_fields": list(
                        _issue.get("target_fields")
                        or _issue.get("change_fields")
                        or _issue.get("fields") or []),
                    "repair_objective": str(
                        _issue.get("suggestion")
                        or _issue.get("description") or "")[:500],
                })
            _submitted += 1
            if (_record.get("route") == "REACT"
                    and _react_enabled
                    and not _record.get("escalation_gate")
                    and not _record.get("last_investigation")):
                _budget = _issue_controller.load().get("budget") or {}
                _gate_issue = dict(_record)
                _gate_issue["test_case_id"] = _target
                _gate_issue["case_version"] = _current_case_versions.get(
                    _target, "")
                for _field in (
                        "uncertainty", "evidence_conflict",
                        "escalation_reason", "source_refs",
                        "formal_evidence_refs"):
                    if _field in _issue:
                        _gate_issue[_field] = _issue[_field]
                _prior_versions = (
                    [_gate_issue["case_version"]]
                    if int(_record.get("attempt_count", 0)) > 0
                    and _gate_issue["case_version"] else [])
                _gate = evaluate_escalation_eligibility(
                    _gate_issue,
                    repair_history=_repair_history,
                    current_cases=_current_cases_by_id,
                    review_result=review_result,
                    enabled=_react_enabled,
                    budget_used=int(_budget.get("used_model_calls", 0)),
                    budget_max=int(_budget.get("max_model_calls", 0)),
                    attempt_count=int(_record.get("attempt_count", 0)),
                    max_attempts=int(
                        _budget.get("max_react_attempts", 2)),
                    already_investigated_versions=_prior_versions,
                )
                _issue_controller.record_escalation_gate(
                    _record["issue_id"], _gate)
                if _gate.get("eligible"):
                    try:
                        _handled = _issue_controller.handle(
                            _record,
                            investigator=lambda item: _shared_investigate(
                                _bank_reqs, item,
                                model=selected_generation_model,
                                request_budget_guard=_issue_request_guard))
                    except RuntimeError as _late_budget_exc:
                        if "ISSUE_REQUEST_BUDGET_EXHAUSTED" not in str(
                                _late_budget_exc):
                            raise
                        print(
                            "[BANK_V1][IssueController] LATE_BUDGET_EXHAUSTED:",
                            str(_late_budget_exc)[:300],
                            "| issue remains unresolved", flush=True)
                        continue
                    _history_event = next(
                        (event for event in (
                            _repair_history.get("events") or [])
                         if event.get("case_id") == _target
                         and event.get("after_fingerprint")
                         == _gate.get("case_version")),
                        None)
                    _budget_after = (
                        _issue_controller.load().get("budget") or {})
                    _investigation = dict(
                        _handled.get("last_investigation") or {})
                    _formal_refs = refs_from_tool_trace(
                        _investigation.get("tool_trace") or [],
                        registry=_formal_registry,
                        run_id=run_id,
                        requirement_id=str(
                            _record.get("requirement_id") or ""),
                        issue_id=str(_record.get("issue_id") or ""))
                    _verification = verify_formal_evidence_refs(
                        _formal_refs,
                        registry=_formal_registry,
                        run_id=run_id,
                        requirement_id=str(
                            _record.get("requirement_id") or ""),
                        issue_id=str(_record.get("issue_id") or ""))
                    _investigation["new_evidence_refs"] = (
                        _formal_refs if _verification.get("valid") else [])
                    _gate2 = evaluate_second_repair_eligibility(
                        _record,
                        gate1=_gate,
                        investigation=_investigation,
                        current_case=_current_cases_by_id.get(_target),
                        previous_repair=_history_event,
                        remaining_budget=(
                            int(_budget_after.get("max_model_calls", 0))
                            - int(_budget_after.get(
                                "used_model_calls", 0))),
                        extra_repair_count=0,
                        executed_action_fingerprints=[],
                        evidence_verification=_verification,
                    )
                    _issue_controller.record_second_repair_gate(
                        _record["issue_id"], _gate2)
        # Requirement Gap 只登记为人工问题，不调用模型。
        _gap_path = run_output_dir / "bank_v1" / "requirement_gaps_v2.json"
        if _gap_path.is_file():
            try:
                _gap_payload = json.loads(_gap_path.read_text(encoding="utf-8"))
                for _req in ((_gap_payload.get("gap_report") or {}).get("requirements") or []):
                    for _gap in (_req.get("gaps") or []):
                        if not str(_gap.get("gap_type") or "").strip():
                            continue
                        _issue_controller.submit(
                            stage="gap", issue_type="NEEDS_CLARIFICATION",
                            target_id=str(_gap.get("gap_id") or ""),
                            requirement_id=str(_req.get("requirement_id") or ""),
                            evidence=str(_gap.get("source_quote") or "")[:600],
                            severity="high" if _gap.get("blocking") else "low",
                            detail={"gap_type": str(_gap.get("gap_type") or "")})
                        _submitted += 1
            except (OSError, ValueError, UnicodeError, TypeError):
                pass
        _issue_status = _issue_controller.status()
        print("[BANK_V1][IssueController] issues=", _submitted,
              "| routes=", _issue_status.get("counts"),
              "| budget=", _issue_status.get("budget"),
              "| react_enabled=", _react_enabled, flush=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError) as _issue_exc:
        print("[BANK_V1][IssueController] UNAVAILABLE:", type(_issue_exc).__name__,
              str(_issue_exc)[:300], "| generation result unchanged", flush=True)

    # -----------------------------------------------------
    # 最终 Reviewer 仍待处理的动作
    #
    # 这里与“已经执行过的 Selective Repair”分开统计。
    #
    # 例如：
    # 第 1 次 Reviewer -> delete AI-TC-016
    # Selective Repair 已执行 delete
    # 第 2 次 Reviewer -> rewrite AI-TC-014 / AI-TC-015
    #
    # 由于 MAX_SELECTIVE_RETRY 已达到上限，
    # 第二次 Reviewer 的 rewrite 只是“最终仍待处理建议”，
    # 不能算作已经执行的 Rewrite Target。
    # -----------------------------------------------------

    final_pending_rewrite_ids = []
    final_pending_delete_ids = []
    final_pending_manual_review_ids = []
    final_pending_requirement_manual_review_ids = []

    for issue in final_semantic_issues:

        if not isinstance(
            issue,
            dict
        ):
            continue

        requirement_id = str(
            issue.get(
                "requirement_id",
                ""
            )
            or ""
        ).strip()

        test_case_id = str(
            issue.get(
                "test_case_id",
                ""
            )
            or ""
        ).strip()

        recommended_action = str(
            issue.get(
                "recommended_action",
                ""
            )
            or ""
        ).strip().lower()

        # Requirement-level manual_review 没有 Test Case ID，
        # 不能因为 test_case_id 为空就直接丢掉。
        if (
            recommended_action == "manual_review"
            and
            not test_case_id
            and
            requirement_id
            and
            requirement_id
            not in final_pending_requirement_manual_review_ids
        ):
            final_pending_requirement_manual_review_ids.append(
                requirement_id
            )
            continue

        if not test_case_id:
            continue

        if (
            recommended_action == "rewrite"
            and
            test_case_id
            not in final_pending_rewrite_ids
        ):
            final_pending_rewrite_ids.append(
                test_case_id
            )

        elif (
            recommended_action == "delete"
            and
            test_case_id
            not in final_pending_delete_ids
        ):
            final_pending_delete_ids.append(
                test_case_id
            )

        elif (
            recommended_action == "manual_review"
            and
            test_case_id
            not in final_pending_manual_review_ids
        ):
            final_pending_manual_review_ids.append(
                test_case_id
            )

    print(
        "Final Pending Rewrite IDs:",
        final_pending_rewrite_ids
    )

    print(
        "Final Pending Delete IDs:",
        final_pending_delete_ids
    )

    print(
        "Final Pending Manual Review IDs:",
        final_pending_manual_review_ids
    )

    print(
        "Final Pending Requirement Manual Review IDs:",
        final_pending_requirement_manual_review_ids
    )

    # =====================================================
    # 21. Review History Summary - 简洁统计
    # =====================================================

    print(
        "\n===== Review History Summary ====="
    )

    total_review_attempts = (
        len(
            review_history
        )
    )

    first_attempt_passed = (
        bool(
            review_history
            and
            review_history[0].get(
                "final_passed",
                False
            )
        )
    )

    selective_repair_triggered = (
        selective_retry_count > 0
    )

    selective_repair_success = (
        selective_repair_triggered
        and
        graph_passed
    )

    selective_repair_failed = (
        selective_repair_triggered
        and
        not graph_passed
    )

    print(
        "总 Review Attempt 数量：",
        total_review_attempts
    )

    print(
        "Selective Repair 次数：",
        selective_retry_count
    )

    print(
        "自动删除 Test Case 数量：",
        len(
            deleted_test_case_ids
        )
    )

    print(
        "Manual Review Test Case 数量：",
        len(
            manual_review_case_ids
        )
    )

    # =====================================================
    # 22. Excel Export
    #
    # 同一次运行保存两份：
    #
    # 1. UAT_Initial.xlsx
    #    Adaptive Generator 所有成功 Batch 合并后的原始结果
    #
    # 2. UAT_Final.xlsx
    #    Reviewer Agent + Selective Repair 后结果
    #
    # 两个文件是冻结的自动 Pipeline 基准；只允许首次创建，不接受人工覆盖。
    # =====================================================

    print(
        "\n===== AI Excel Export ====="
    )

    def _quarantine_unpublished_delivery(reason: str) -> None:
        """Move a not-yet-committed Final Excel + manifest out of the
        publishable Run root.  Never touches other Runs.
        """
        quarantine_dir = run_output_dir / "incomplete_delivery"
        quarantine_dir.mkdir(parents=True, exist_ok=True)
        moved = []
        errors = []
        for source, name in (
                (final_output_path, "UAT_Final.xlsx"),
                (run_output_dir / "excel_baseline_manifest.json",
                 "excel_baseline_manifest.json")):
            if not Path(source).is_file():
                continue
            target = quarantine_dir / name
            try:
                os.replace(source, target)
                moved.append(str(target))
            except OSError as exc:
                # Keep the file out of the normal .xlsx publication path
                # even when the dedicated quarantine directory is not
                # writable.  A non-.xlsx fallback is not a deliverable.
                fallback = Path(source).with_name(
                    Path(source).name + ".unpublished")
                try:
                    os.replace(source, fallback)
                    moved.append(str(fallback))
                except OSError as fallback_exc:
                    errors.append(
                        f"{source}: {type(exc).__name__}: {exc}"
                        f" | fallback: {type(fallback_exc).__name__}: "
                        f"{fallback_exc}")
        if errors:
            raise RuntimeError(
                "DELIVERY_QUARANTINE_FAILED: " + str(reason)
                + " | " + " ; ".join(errors))
        print(
            "[Delivery] Unpublished artifacts quarantined:",
            moved,
            "| reason=", reason,
            flush=True)

    for _baseline_path in (initial_output_path, final_output_path):
        if _baseline_path.exists():
            raise RuntimeError(
                f"基线 Excel 已存在，拒绝覆盖：{_baseline_path}")

    initial_exported_file = (
        ExcelExporter.export(
            test_cases=(
                initial_test_cases
            ),
            coverage_report=(
                initial_coverage_report
            ),
            traceability_matrix=(
                initial_traceability_matrix
            ),
            output_path=str(
                initial_output_path
            ),
            allow_overwrite=False,
        )
    )

    print(
        "✅ Initial Excel 导出成功：",
        initial_exported_file
    )

    # Evaluate the Final Gate before the Final Excel is built so the same
    # Run's official delivery status can be embedded in the workbook.  The
    # status file is still written only after the immutable Excel baseline
    # and manifest succeed, preventing a stale PASS on export failure.
    final_pipeline_gate = None
    _effective_ac_identity_report = (
        _ac_identity_report if bank_v1_enabled
        else (_integrity_report.get("ac_identity")
              if isinstance(_integrity_report, dict) else None))
    final_pipeline_gate = evaluate_final_gate(
        run_id=run_id,
        integrity_report=_integrity_report,
        ac_identity_report=_effective_ac_identity_report,
        final_ac_coverage=final_ac_coverage,
        generation_plan=generation_plan,
        generation_failures=generation_failures,
        requirement_gaps=_state_requirement_gaps,
        graph_passed=graph_passed,
        graph_error=str(error or ""),
        graph_final_status=graph_final_status,
        review_result=review_result,
        quality_reports=quality_reports,
        validator_final_report=_final_report,
        validator_initial_report=_initial_report,
        final_test_cases=final_test_cases,
        pending_rewrite_ids=final_pending_rewrite_ids,
        pending_delete_ids=final_pending_delete_ids,
        pending_manual_review_ids=final_pending_manual_review_ids,
        pending_requirement_manual_review_ids=(
            final_pending_requirement_manual_review_ids),
        manual_review_case_ids=manual_review_case_ids,
        deleted_case_ids=deleted_test_case_ids,
    )

    _case_evidence_for_excel = locals().get("_case_evidence")
    if not isinstance(_case_evidence_for_excel, dict):
        try:
            _ce_path = run_output_dir / "bank_v1" / "case_evidence.json"
            if _ce_path.is_file():
                _case_evidence_for_excel = json.loads(
                    _ce_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            _case_evidence_for_excel = None

    final_exported_file = (
        ExcelExporter.export(
            test_cases=(
                final_test_cases
            ),
            coverage_report=(
                coverage_report
            ),
            traceability_matrix=(
                traceability_matrix
            ),
            output_path=str(
                final_output_path
            ),
            allow_overwrite=False,
            formal_ac_coverage=final_ac_coverage,
            case_evidence=_case_evidence_for_excel,
            requirement_gaps=_state_requirement_gaps,
            final_pipeline_status=final_pipeline_gate,
        )
    )

    print(
        "✅ Final Excel 导出成功：",
        final_exported_file
    )

    baseline_manifest = {
        "run_id": run_id,
        "immutable": True,
        "initial": {
            "file": initial_output_path.name,
            "sha256": sha256_file(initial_output_path),
        },
        "final": {
            "file": final_output_path.name,
            "sha256": sha256_file(final_output_path),
        },
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        save_run_json(
            run_output_dir / "excel_baseline_manifest.json",
            baseline_manifest)
    except Exception as _manifest_exc:
        _quarantine_unpublished_delivery(
            "BASELINE_MANIFEST_WRITE_FAILED: "
            + f"{type(_manifest_exc).__name__}: {_manifest_exc}")
        raise

    # Final Gate was evaluated before the Final Excel export; persist it only
    # after both immutable baselines and their SHA-256 manifest exist.  An
    # export failure therefore cannot leave a stale PASS in this Run.
    try:
        write_final_gate(
            run_output_dir / "final_pipeline_status.json",
            final_pipeline_gate)
    except Exception as _final_status_exc:
        _quarantine_unpublished_delivery(
            "FINAL_PIPELINE_STATUS_WRITE_FAILED: "
            + f"{type(_final_status_exc).__name__}: {_final_status_exc}")
        raise
    print(
        "[Final Gate]",
        final_pipeline_gate.get("pipeline_status"),
        "| blocking=", len(
            final_pipeline_gate.get("blocking_reasons") or []),
        "| coverage=", final_pipeline_gate.get(
            "coverage", {}).get("status"),
        "| reviewer=", final_pipeline_gate.get(
            "reviewer", {}).get("passed"),
        "| validator=", final_pipeline_gate.get(
            "validator", {}).get("counts"),
        "| output=final_pipeline_status.json",
        flush=True)

    # =====================================================
    # 23. Final Summary
    #
    # 保留 app.py build_run_summary() 依赖的关键 marker，
    # 删除与前面重复的辅助统计。
    # =====================================================

    print(
        "\n===== LangGraph Batch AI Final Summary ====="
    )

    print(
        "处理 Requirement 数量：",
        len(
            processing_requirements
        )
    )

    # Graph 已经正常 invoke 返回并继续走到导出总结，说明执行层已完成。
    # result["passed"] 表示最终语义质量门，不等于“程序是否执行失败”。
    print(
        "Graph Execution Status：",
        "COMPLETED"
    )

    print(
        "Graph Semantic Quality Gate：",
        (
            "PASS"
            if graph_passed
            else "FAIL"
        )
    )

    # 兼容旧版 app / 历史日志解析。
    # 这里的含义现在明确为“语义质量门状态”，不是执行状态。
    print(
        "Graph 最终状态：",
        (
            "PASS"
            if graph_passed
            else "FAIL"
        )
    )

    print(
        "Initial UAT 数量：",
        len(
            initial_test_cases
        )
    )

    print(
        "Final UAT 数量：",
        len(
            final_test_cases
        )
    )

    print(
        "Initial Requirement Coverage：",
        initial_coverage_report[
            "coverage_rate"
        ],
        "%"
    )

    print(
        "Final Requirement Coverage：",
        coverage_report[
            "coverage_rate"
        ],
        "%"
    )

    print(
        "Python Quality PASS：",
        quality_passed_count
    )

    print(
        "Python Quality FAIL：",
        quality_failed_count
    )

    print(
        "Final Reviewer Agent Semantic Review：",
        (
            "PASS"
            if semantic_review_passed
            else "FAIL"
        )
    )

    print(
        "总 Review Attempt：",
        total_review_attempts
    )

    print(
        "Selective Repair 次数：",
        selective_retry_count
    )

    print(
        "Adaptive Generation Batch Attempt：",
        len(
            generation_batches
        )
    )

    print(
        "Adaptive Generation Technical Failure：",
        len(
            generation_failures
        )
    )

    print(
        "自动删除 Test Case 数量：",
        len(
            deleted_test_case_ids
        )
    )

    print(
        "需要 Manual Review 的 Test Case：",
        manual_review_case_ids
    )

    print(
        "需要 Requirement-level Manual Review：",
        final_pending_requirement_manual_review_ids
    )

    print(
        "运行结果目录：",
        run_output_dir
    )

    print(
        "Initial Excel 文件：",
        initial_exported_file
    )

    print(
        "Final Excel 文件：",
        final_exported_file
    )

    print(
        "Base Requirement 文件：",
        base_requirements_output_path
    )

    print(
        "Enhanced Requirement 文件：",
        enhanced_requirements_output_path
    )

    print(
        "Generation Plan 文件：",
        run_output_dir
        / "generation_plan.json"
    )

    print(
        "Generation Batch Checkpoint 目录：",
        run_output_dir
        / "generation_batches"
    )


    _exp_pipeline_completed = True

except DocumentParseError as e:

    _exp_error = str(e)
    print(
        "❌ 文档解析失败：",
        e
    )

    sys.exit(1)

except Exception as e:

    _exp_error = str(e)
    if "UAT_GRACEFUL_STOP_REQUESTED" in _exp_error:
        print("[Graceful Stop] current execution group completed; pausing Run.")
        _exp_pipeline_completed = False
        # Persist a resumable pause marker.  This is not a business failure and
        # never a Final Gate PASS; it lets the same Run pass the protected-file
        # guard on explicit Resume.
        try:
            write_final_gate(
                run_output_dir / "final_pipeline_status.json",
                {
                    "schema_version": "BANK_V1_FINAL_PIPELINE_GATE_V1",
                    "run_id": run_id,
                    "pipeline_status": "PAUSED_RESUMABLE",
                    "gate_status": "PAUSED_RESUMABLE",
                    "pipeline_completed": False,
                    "official_pass": False,
                    "provisional": True,
                    "not_real_bank_uat": True,
                    "disclaimer": (
                        "The Run was gracefully paused after its current "
                        "execution group. It is resumable; this is not a UAT pass."),
                    "blocking_reasons": [{
                        "code": "GRACEFUL_STOP",
                        "check": "execution",
                        "source": "ai_main",
                        "severity": "INFO",
                        "message": "Cooperative stop requested; current group saved.",
                        "evidence": {},
                    }],
                    "checks": {"final_status": "PAUSED_RESUMABLE"},
                    "evidence": {},
                })
        except Exception:
            pass
        sys.exit(0)
    _exp_text = _exp_error.upper()
    _technical_failure = (
        "NETWORK_ERROR" in _exp_text
        or "API_TECHNICALFAILURE" in _exp_text
        or "TECHNICAL_FAILURE" in _exp_text
        or "连接失败" in _exp_error
        or "重试" in _exp_error)
    try:
        if not (run_output_dir / "final_pipeline_status.json").exists():
            _failed_batches = []
            try:
                for _batch_file in sorted(
                        (run_output_dir / "generation_batches").glob(
                            "*_network_error.json")):
                    _batch_data = json.loads(
                        _batch_file.read_text(encoding="utf-8"))
                    _failed_batches.append({
                        "batch_id": _batch_file.stem.replace(
                            "_network_error", ""),
                        "requirement_ids": _batch_data.get(
                            "requirement_ids") or [],
                        "failure_category": _batch_data.get(
                            "failure_category") or "NETWORK_ERROR",
                        "error": str(_batch_data.get("error") or "")[:800],
                    })
            except (OSError, ValueError, TypeError):
                _failed_batches = []
            _status = ("TECHNICAL_FAILURE" if _technical_failure
                       else "EXECUTION_FAILED")
            _reason_code = ("GENERATION_TECHNICAL_FAILURE"
                            if _technical_failure
                            else "PIPELINE_OR_EXCEL_EXPORT_FAILURE")
            _check = "generation" if _technical_failure else "execution"
            _message = str(e)[:1000]
            if _failed_batches:
                _message += (
                    " | failed_batches="
                    + json.dumps(_failed_batches, ensure_ascii=False)[:1500])
            write_final_gate(
                run_output_dir / "final_pipeline_status.json",
                {
                    "schema_version": "BANK_V1_FINAL_PIPELINE_GATE_V1",
                    "run_id": run_id,
                    "pipeline_status": _status,
                    "gate_status": _status,
                    "pipeline_completed": False,
                    "official_pass": False,
                    "provisional": False,
                    "not_real_bank_uat": True,
                    "disclaimer": (
                        "The pipeline stopped on a technical failure; "
                        "successful partial results and checkpoints are "
                        "preserved. This is not a UAT pass."),
                    "blocking_reasons": [{
                        "code": _reason_code,
                        "check": _check,
                        "source": "ai_main",
                        "severity": "TECHNICAL",
                        "message": _message,
                        "evidence": {"failed_batches": _failed_batches},
                    }],
                    "checks": {"final_status": _status},
                    "evidence": {
                        "failed_batches": _failed_batches,
                        "generation_checkpoints": (
                            "generation_batches/*.json"),
                    },
                })
    except Exception:
        pass
    print(
        "❌ Pipeline 执行失败：",
        e
    )

    sys.exit(1)


finally:
    # Always archive what the run really produced, including failed runs.
    # Audit failures never change the Pipeline exit status.
    try:
        _exp_save_generation_metrics(
            run_output_dir,
            status="COMPLETED" if _exp_pipeline_completed else "FAILED",
            started_at=_exp_started_at, offsets=_exp_log_start,
            model=selected_generation_model, prompt_version=generator_prompt_version,
            input_file=file_path, error=_exp_error,
            requirement_count=(len(processing_requirements) if "processing_requirements" in globals() else None),
            initial_cases=(initial_test_cases if "initial_test_cases" in globals() else None),
            final_cases=(final_test_cases if "final_test_cases" in globals() else None),
            generation_plan=(generation_plan if "generation_plan" in globals() else None),
            initial_coverage=(initial_coverage_report.get("coverage_rate") if "initial_coverage_report" in globals() else None),
            final_coverage=(coverage_report.get("coverage_rate") if "coverage_report" in globals() else None),
            review_history=(review_history if "review_history" in globals() else None),
            review_result=(review_result if "review_result" in globals() else None),
            repair_rounds=(selective_retry_count if "selective_retry_count" in globals() else None),
            deleted_case_ids=(deleted_test_case_ids if "deleted_test_case_ids" in globals() else None),
            manual_case_ids=(manual_review_case_ids if "manual_review_case_ids" in globals() else None),
            quality_reports=(quality_reports if "quality_reports" in globals() else None),
        )
    except Exception as _exp_exc:
        print("[Experiment Logging] metrics snapshot unavailable:", _exp_exc)
    if _exp_pipeline_completed and "run_id" in globals() and "run_output_dir" in globals():
        try:
            from uat_services import run_summary_service as _run_summary_service
            _run_summary_service.capture_if_needed(run_id)
        except Exception as _summary_exc:
            print("[Run Summary] snapshot unavailable:", _summary_exc)
