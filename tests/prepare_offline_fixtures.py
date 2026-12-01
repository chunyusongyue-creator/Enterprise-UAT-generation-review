"""Create deterministic local Run fixtures for tests that need a generated Run.

GitHub distribution intentionally excludes historical Run artifacts.  Tests
that only need the retained two-requirement document can use these synthetic
folders instead.  Historical replay tests that need a specific archived Run
still skip explicitly when that archive is absent.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
INPUT_DIR = ROOT / "data/input/复杂requirement"
DOCX = INPUT_DIR / "AI_UAT_2_Complex_Requirements.docx"
MANUAL_XLSX = INPUT_DIR / "AI_UAT_2_人工手写案例.xlsx"
RUNS = ROOT / "data/output/runs"
COMMON_RUNS = ("20261102_101332", "20261116_212021")


def _requirements():
    from src.document.document_parser import DocumentParser
    from src.requirements.requirement_extractor import RequirementExtractor
    text = DocumentParser().parse(str(DOCX))
    items = RequirementExtractor.extract(text, allow_ai_fallback=False)
    return [asdict(item) for item in items]


def _manifest(run_id: str) -> dict:
    from src.generation.ai_test_case_generator_h2_DeepSeek import (
        AITestCaseGeneratorH2DeepSeek,
    )
    return {
        "run_id": run_id,
        "model": "deepseek-v4.1-flash",
        "llm_backend": "direct_api",
        "generator_prompt_version": "H2",
        "generator_prompt_sha256": hashlib.sha256(
            AITestCaseGeneratorH2DeepSeek.SYSTEM_PROMPT.encode()).hexdigest(),
        "generator_setting_sources": "local",
        "demo_mode": False,
        "source_requirement_mode": "AUTO_ENHANCED",
    }


def prepare() -> list[str]:
    if not DOCX.is_file():
        return []
    created = []
    requirements = _requirements()
    for run_id in COMMON_RUNS:
        folder = RUNS / run_id
        if folder.exists():
            continue
        folder.mkdir(parents=True)
        (folder / "input_document").mkdir()
        shutil.copy2(DOCX, folder / "input_document" / DOCX.name)
        for name in ("Requirements_Base.json", "Requirements_Enhanced.json"):
            (folder / name).write_text(
                json.dumps({"requirements": requirements}, ensure_ascii=False,
                           indent=2), encoding="utf-8")
        (folder / "experiment_config.json").write_text(
            json.dumps(_manifest(run_id), ensure_ascii=False, indent=2),
            encoding="utf-8")
        if MANUAL_XLSX.is_file():
            shutil.copy2(MANUAL_XLSX, folder / "UAT_Initial.xlsx")
            shutil.copy2(MANUAL_XLSX, folder / "UAT_Final.xlsx")
        created.append(run_id)
    return created


if __name__ == "__main__":
    print("Prepared synthetic Run fixtures:", prepare())
