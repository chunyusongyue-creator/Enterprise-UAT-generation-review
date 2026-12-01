"""Independent Case Scoring worker (Kimi K3, existing UATScoringService).

Runs outside FastAPI so the global Stop can terminate the CodeBuddy process
tree.  No scoring rule is implemented here: preparation maps Run artifacts to
the existing service input, and the service performs the scoring.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


SCORING_LABELS = {
    "kimi-k3": "Kimi K3",
    "deepseek-v4.1-flash": "DeepSeek V4.1 Flash",
}


def stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write(path: Path, payload: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    os.replace(tmp, path)


def log_line(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write("[%s] %s\n" % (stamp(), text))


def load_json(path: str, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError, UnicodeError):
        return default


def load_cases(path: str) -> tuple[list[dict], list[str]]:
    file = Path(path)
    if file.suffix.lower() == ".json":
        payload = load_json(str(file), [])
        if isinstance(payload, dict):
            payload = payload.get("test_cases") or payload.get("cases") or []
        return [item for item in payload if isinstance(item, dict)], list(payload[0].keys()) if payload else []
    from uat_services import case_store
    headers, rows = case_store.read_workbook(file)
    return rows, headers


def load_requirements(path: str) -> list[dict]:
    payload = load_json(path, {})
    items = payload.get("requirements") if isinstance(payload, dict) else payload
    result = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            result.append(item)
    return result


def gap_testability(path: str) -> dict:
    payload = load_json(path, {}) if path else {}
    report = payload.get("gap_report") if isinstance(payload, dict) else {}
    rows = report.get("requirements") if isinstance(report, dict) else []
    mapping = {}
    for item in rows if isinstance(rows, list) else []:
        if isinstance(item, dict):
            rid = str(item.get("requirement_id") or "").strip().upper()
            if rid:
                mapping[rid] = bool(item.get("testable", True))
    return mapping


def normalise_cases(rows: list[dict], requirements: list[dict],
                    testability: dict, ac_claims: dict) -> tuple[list[dict], list[dict], list[dict]]:
    from uat_services import case_store
    columns = case_store.review_columns(rows)
    by_id = {str(item.get("requirement_id") or "").strip().upper(): item
             for item in requirements}
    eligible, blocked = [], []
    seen = set()
    for index, row in enumerate(rows, start=1):
        case_id = str(row.get(columns.get("case_id")) or "").strip() if columns.get("case_id") else ""
        if not case_id:
            case_id = "CASE-%d" % index
        # Duplicate IDs are rejected by the original service; keep one clear error later.
        requirement_id = (str(row.get(columns.get("requirement_id")) or "").strip().upper()
                          if columns.get("requirement_id") else "")
        requirements_for_case = []
        if requirement_id:
            requirement = by_id.get(requirement_id)
            if requirement:
                requirements_for_case = [requirement]
        base = {
            "case_id": case_id,
            "requirement_id": requirement_id,
            "requirement_ids": [requirement_id] if requirement_id else [],
            "_evaluation_requirement_ids": [requirement_id] if requirement_id else [],
            "_evaluation_requirements": requirements_for_case,
            "scenario": row.get(columns.get("scenario"), "") if columns.get("scenario") else "",
            "preconditions": row.get(columns.get("preconditions"), "") if columns.get("preconditions") else "",
            "test_data": row.get(columns.get("test_data"), "") if columns.get("test_data") else "",
            "test_steps": row.get(columns.get("steps"), "") if columns.get("steps") else "",
            "expected_result": row.get(columns.get("expected"), "") if columns.get("expected") else "",
            "test_type": row.get(columns.get("test_type"), "") if columns.get("test_type") else "",
            "priority": row.get(columns.get("priority"), "") if columns.get("priority") else "",
        }
        if case_id in seen:
            blocked.append({**base, "_prep_status": "DUPLICATE_CASE_ID"})
            continue
        seen.add(case_id)
        if not requirement_id or not requirements_for_case:
            blocked.append({**base, "_prep_status": "UNMATCHED_REQUIREMENT"})
        elif testability.get(requirement_id) is False:
            blocked.append({**base, "_prep_status": "FULL_GAP"})
        else:
            claim = ac_claims.get(case_id) if isinstance(ac_claims, dict) else None
            if isinstance(claim, dict):
                base["ac_ref"] = str(claim.get("ac_ref") or "")
                base["ac_reason"] = str(claim.get("ac_reason") or "")
            eligible.append(base)
    return eligible, blocked, requirements


def blocked_result(case: dict, status: str) -> dict:
    reasons = {
        "UNMATCHED_REQUIREMENT": "Case 未匹配到当前 Run 的 Requirement；不进行 AI 语义评分。",
        "FULL_GAP": "该 Requirement 为 Full Gap；按原评分规则记为 N/A，不调用模型。",
        "DUPLICATE_CASE_ID": "UAT 存在重复 Case ID，未进行 AI 语义评分。",
    }
    record = {
        "case_id": case.get("case_id"),
        "requirement_ids": case.get("_evaluation_requirement_ids", []),
        "requirement_match": "UNMATCHED" if status == "UNMATCHED_REQUIREMENT" else "BLOCKED",
        "total_score": None, "max_score": 100, "percentage": None,
        "dimensions": [], "strengths": [], "weaknesses": [], "recommendations": [],
        "gap_type": status,
        "score_status": status,
        "not_scored_reason": reasons.get(status, status),
        "error": "",
    }
    if case.get("ac_ref"):
        record["ac_ref"] = case.get("ac_ref")
    return record


def ac_statistics(config: dict) -> dict:
    """Independent AC statistics; never folded into the existing score weights."""
    if config.get("source") != "run":
        return {"available": False, "reason": "UPLOAD_SOURCE"}
    from uat_services import human_review, paths
    folder = paths.run_folder(str(config.get("run_id") or ""))
    if folder is None:
        return {"available": False, "reason": "RUN_NOT_FOUND"}
    result = {"available": True, "source": "run_artifacts", "score_weight": "NOT_APPLIED"}
    coverage = load_json(str(folder / "bank_v1" / "final_ac_coverage.json"), {}) or {}
    result["formal_ac"] = {
        "total": coverage.get("total_formal_acs"),
        "candidate_covered": coverage.get("candidate_covered_ac_count"),
        "candidate_uncovered": coverage.get("candidate_uncovered_ac_count"),
        "candidate_status": coverage.get("candidate_coverage_status"),
    }
    validation = load_json(str(folder / "bank_v1" / "final_validation.json"), {}) or {}
    result["validator_counts_v2"] = validation.get("counts_v2") or {}
    gate = load_json(str(folder / "final_pipeline_status.json"), {}) or {}
    result["final_gate"] = {
        "pipeline_status": gate.get("pipeline_status"),
        "gate_status": gate.get("gate_status"),
        "pipeline_completed": gate.get("pipeline_completed"),
    }
    claims = load_json(str(folder / "bank_v1" / "ac_ref.json"), {}) or {}
    result["actual_case_ac_refs"] = len((claims.get("cases") or {}))
    try:
        human = human_review.read_human_review(str(config.get("run_id") or ""))
        counts = {"CONFIRMED": 0, "REJECTED": 0, "PENDING": 0}
        for item in human.get("decisions", []):
            decision = str(item.get("decision") or "")
            if decision in counts:
                counts[decision] += 1
        result["human_ac"] = counts
    except Exception:  # noqa: BLE001
        result["human_ac"] = {"CONFIRMED": 0, "REJECTED": 0, "PENDING": 0,
                              "available": False}
    result["missing_evidence"] = result["validator_counts_v2"].get("NEEDS_EVIDENCE")
    result["note"] = ("AC statistics are independent of the original scoring dimensions "
                      "and are not added to the weighted total.")
    return result


def main() -> int:
    if len(sys.argv) != 2:
        return 2
    config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    status_path = Path(config["status_path"])
    log_path = Path(config["log_path"])
    job_id = config["job_id"]
    result_dir = Path(config["result_dir"])
    result_dir.mkdir(parents=True, exist_ok=True)
    status = {
        "job_id": job_id, "status": "running", "model": config.get("model"),
        "backend": config.get("backend"), "run_id": config.get("run_id"),
        "source": config.get("source"), "source_label": config.get("source_label"),
        "stage": "Loading Run artifacts", "percent": 0,
        "started_at": config.get("started_at"),
    }
    write(status_path, status)
    log_line(log_path, "Independent scoring started: model=%s source=%s"
             % (config.get("model"), config.get("source_label")))
    try:
        rows, _ = load_cases(config["uat_path"])
        if not rows:
            raise ValueError(
                "Excel 中未识别到有效测试案例：请确认存在 Test Case ID / "
                "Requirement ID 等表头，且至少有一条非空案例。")
        requirements = load_requirements(config["requirements_path"])
        testability = gap_testability(config.get("gaps_path", ""))
        ac_claims = {}
        if config.get("source") == "run":
            from uat_services import paths
            folder = paths.run_folder(str(config.get("run_id") or ""))
            if folder is not None:
                ac_payload = load_json(str(folder / "bank_v1" / "ac_ref.json"), {}) or {}
                ac_claims = ac_payload.get("cases") or {}
        eligible, blocked, _ = normalise_cases(rows, requirements, testability, ac_claims)
        status.update({"total_cases": len(rows), "blocked_cases": len(blocked),
                       "stage": "Prepared cases", "percent": 5})
        write(status_path, status)
        log_line(log_path, "Cases: %d total, %d eligible, %d blocked"
                 % (len(rows), len(eligible), len(blocked)))

        scored = []
        if eligible:
            from src.evaluation.uat_scoring import UATScoringService
            service = UATScoringService(
                timeout=int(config.get("timeout") or 600),
                setting_sources="project",
                model=str(config.get("model") or "kimi-k3"),
                batch_size=int(config.get("batch_size") or 10),
                backend=str(config.get("backend") or "codebuddy_cli"),
            )

            def progress(done, total, label):
                percent = 5 + int(90 * (done / max(1, total)))
                status.update({"stage": label, "percent": min(95, percent),
                               "scored_cases": done, "eligible_cases": total})
                write(status_path, status)
                log_line(log_path, "Progress %d/%d: %s" % (done, total, label))

            scored = service.score_cases(eligible, progress_callback=progress)
        log_line(log_path, "AI semantic scoring finished: %d results" % len(scored))

        by_id = {str(item.get("case_id")): item for item in scored}
        final_results = []
        for case in eligible:
            result = by_id.get(str(case.get("case_id")))
            if result is None:
                result = blocked_result(case, "NO_RESULT")
            else:
                result = dict(result)
                result["requirement_ids"] = case.get("_evaluation_requirement_ids", [])
                result["requirement_match"] = "MATCHED"
                if case.get("ac_ref"):
                    result["ac_ref"] = case.get("ac_ref")
                if case.get("ac_reason"):
                    result["ac_reason"] = case.get("ac_reason")
            final_results.append(result)
        for case in blocked:
            final_results.append(blocked_result(case, case.get("_prep_status", "BLOCKED")))

        ac_stats = ac_statistics(config)
        rules_path = ROOT / "src" / "evaluation" / "evaluation_rules.json"
        rules = load_json(str(rules_path), {}) or {}
        rubric_version = str(rules.get("version") or rules.get("rubric_version") or "")
        try:
            rules_bytes = rules_path.read_bytes()
        except OSError:
            rules_bytes = b""
        evaluator_prompt = (
            "You are a senior banking UAT quality evaluator. "
            "Evaluate every supplied UAT case independently against "
            "the supplied rubric. Be strict, evidence-based, concise, "
            "and do not invent missing facts."
        )
        prompt_sha = hashlib.sha256(
            rules_bytes + b"\n" + evaluator_prompt.encode("utf-8")).hexdigest()
        evaluator_backend = str(config.get("backend") or "codebuddy_cli")
        evaluator_model = str(config.get("model") or "kimi-k3")
        fallback_used = bool(config.get("evaluator_fallback_used"))
        fallback_reason = str(config.get("evaluator_fallback_reason") or "")
        try:
            import hashlib as _hashlib
            uat_bytes = Path(config["uat_path"]).read_bytes()
            req_bytes = Path(config["requirements_path"]).read_bytes()
            uat_sha = _hashlib.sha256(uat_bytes).hexdigest()
            requirements_sha = _hashlib.sha256(req_bytes).hexdigest()
        except OSError:
            uat_sha = requirements_sha = ""
        source_manifest = load_json(
            str(Path(config["requirements_path"]).parent / "experiment_config.json"), {}) or {}
        source_generation = {
            "run_id": str(config.get("run_id") or ""),
            "backend": str(source_manifest.get("llm_backend") or ""),
            "model": str(source_manifest.get("model") or ""),
            "generator_prompt_version": str(
                source_manifest.get("generator_prompt_version") or ""),
        }
        archive_name = datetime.now().strftime("%Y%m%d_%H%M%S_") + (
            str(config.get("run_id") or "upload").replace(":", "_")[:80]) + "_" + str(config.get("model"))
        archive = ROOT / "data" / "evaluation" / "runs" / archive_name
        archive.mkdir(parents=True, exist_ok=True)
        results_path = archive / "evaluation_results.json"
        write(results_path, final_results)
        latest = ROOT / "data" / "evaluation" / "evaluation_results.json"
        write(latest, final_results)
        failed = sum(1 for item in final_results
                     if str(item.get("score_status") or "") == "ERROR")
        metadata = {
            "schema_version": "UAT_EVALUATION_RUN_V1",
            "created_at": stamp(),
            "status": "COMPLETED",
            "run_id": config.get("run_id") or "",
            "source": config.get("source"),
            "source_label": config.get("source_label"),
            "uat_path": config.get("uat_path"),
            "requirements_path": config.get("requirements_path"),
            "evaluation_model": evaluator_model,
            "evaluation_backend": evaluator_backend,
            "evaluator_backend": evaluator_backend,
            "evaluator_model_id": evaluator_model,
            "scoring_input": {
                "source_run_id": str(config.get("run_id") or ""),
                "source_generation": source_generation,
                "uat_sha256": uat_sha,
                "requirements_sha256": requirements_sha,
                "scored_case_count": len(final_results),
            },
            "evaluator_model_label": SCORING_LABELS.get(evaluator_model, evaluator_model),
            "evaluation_prompt_version": str(rules.get("version")
                                              or rules.get("prompt_version") or ""),
            "evaluation_prompt_sha256": prompt_sha,
            "rubric_version": rubric_version,
            "scored_at": stamp(),
            "fallback_evaluator": fallback_used,
            "fallback_reason": fallback_reason,
            "model": evaluator_model,
            "setting_sources": "project",
            "timeout_seconds": config.get("timeout"),
            "initial_batch_size": config.get("batch_size"),
            "total_cases": len(final_results),
            "matched_cases": len(eligible) + sum(1 for item in blocked
                                                 if item.get("_prep_status") == "FULL_GAP"),
            "eligible_for_scoring": len(eligible),
            "successfully_scored": len(scored),
            "failed_or_not_scored": failed + len(blocked),
            "full_gap_na": sum(1 for item in blocked
                               if item.get("_prep_status") == "FULL_GAP"),
            "latest_result_path": str(latest),
            "archive_result_path": str(results_path),
            "ac_statistics": ac_stats,
            "score_dimensions_unchanged": True,
            "model_calls_made_by_python_weights": False,
        }
        write(archive / "evaluation_run_metadata.json", metadata)
        # Also keep a job-local copy so the job result endpoint never depends on
        # a global latest file or another concurrent job.
        write(result_dir / "evaluation_results.json", final_results)
        write(result_dir / "evaluation_run_metadata.json", metadata)
        status.update({
            "status": "completed", "stage": "Completed", "percent": 100,
            "results_path": str(results_path), "metadata_path": str(archive / "evaluation_run_metadata.json"),
            "metadata": metadata, "finished_at": stamp(), "scored_cases": len(scored),
            "blocked_cases": len(blocked), "total_cases": len(final_results),
        })
        write(status_path, status)
        log_line(log_path, "Scoring completed. Results: %s" % results_path)
        return 0
    except BaseException as exc:  # noqa: BLE001
        status.update({"status": "failed", "stage": "Failed",
                       "error": "%s: %s" % (type(exc).__name__, str(exc)[:500]),
                       "finished_at": stamp()})
        write(status_path, status)
        log_line(log_path, "Scoring failed: %s" % exc)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(traceback.format_exc() + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
