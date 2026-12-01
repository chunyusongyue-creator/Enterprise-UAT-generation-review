# -*- coding: utf-8 -*-
"""英文/中文生成实际运行专项验收：完整生产链 + 离线 Fake 模型（真实子进程）。

证明链条：真实 app.py 生成入口 `_uat_launch_nonblocking_generation`
→ `pipeline_job.launch_job`（真实 Job）→ `pipeline_worker.py`（真实 Supervisor 子进程）
→ `ai_main.py`（真实生产 Pipeline 子进程）→ Fake 模型 API 边界 → 输出持久化。

Fake 模型通过 PYTHONPATH 注入的 `sitecustomize.py` 进入 ai_main.py 子进程的
`openai.OpenAI` 边界（复用 tests/offline_ai_main_runner.py 的 _FakeOpenAI），
不是只在测试父进程 Mock。语言不影响 ai_main.py（无语言参数），本测试对中文/英文
各自完整跑一遍生产链，证明两者走同一 Pipeline 且均能完成并持久化输出。
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import sys
import time
import unittest
import uuid
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)

RUNS_DIR = ROOT / "data" / "output" / "runs"
FIXTURE_DOCX = ROOT / "data/output/runs/20261102_101332/input_document/AI_UAT_2_Complex_Requirements.docx"
FIXTURE_BASE = ROOT / "data/output/runs/20261102_101332/Requirements_Base.json"

SITECUSTOMIZE = '''\
import os, sys
from pathlib import Path
_root = Path(os.environ.get("UAT_OFFLINE_INJECT_ROOT") or "")
if _root and _root.is_dir():
    sys.path.insert(0, str(_root))
    if (_root / "tests").is_dir():
        sys.path.insert(0, str(_root / "tests"))
os.environ.setdefault("UAT_OFFLINE_REAL_DIRECT", "1")
os.environ.setdefault("DEEPSEEK_API_KEY", "offline-test-key")
try:
    import offline_ai_main_runner  # noqa: F401  (blocks sockets + patches openai.OpenAI)
except Exception as _exc:
    print("SITECUSTOMIZE_INJECT_FAILED", repr(_exc), file=sys.stderr)
'''


class _FakeUpload:
    name = "AI_UAT_2_Complex_Requirements.docx"

    def getbuffer(self):
        return memoryview(FIXTURE_DOCX.read_bytes())


class _FakeST:
    def __init__(self, language):
        self.session_state = {
            "ui_language": language,
            "_uat_preflight_confirmed": True,
        }


def _extract_function(name):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"function {name} not found")


class EnglishGenerationE2ETests(unittest.TestCase):
    def _run_chain(self, language):
        inject_dir = (ROOT / f"__uat_inject_{uuid.uuid4().hex[:8]}").resolve()
        inject_dir.mkdir()
        (inject_dir / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
        upload_dir = (ROOT / f"__uat_upload_{uuid.uuid4().hex[:8]}").resolve()
        upload_dir.mkdir()
        self.addCleanup(shutil.rmtree, inject_dir, True)
        self.addCleanup(shutil.rmtree, upload_dir, True)

        from src.uat_chat import pipeline_job
        pipeline_job.clear_active_job(ROOT)

        saved_env = {}
        for key, value in {
            "PYTHONPATH": str(inject_dir) + os.pathsep + os.environ.get("PYTHONPATH", ""),
            "UAT_OFFLINE_INJECT_ROOT": str(ROOT),
            "UAT_OFFLINE_BASE_FIXTURE": str(FIXTURE_BASE),
            "DEEPSEEK_API_KEY": "offline-test-key",
        }.items():
            saved_env[key] = os.environ.get(key)
            os.environ[key] = value
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) if v is not None
                                 else os.environ.pop(k, None)
                                 for k, v in saved_env.items()])

        node = _extract_function("_uat_launch_nonblocking_generation")
        ns = {
            "st": _FakeST(language), "Path": Path, "re": __import__("re"),
            "json": json, "os": os, "sys": sys,
            "datetime": __import__("datetime").datetime, "hashlib": __import__("hashlib"),
            "PROJECT_ROOT": ROOT, "UPLOAD_DIR": upload_dir,
            "AI_MAIN_FILE": ROOT / "ai_main.py", "RUNS_DIR": RUNS_DIR,
            "_uat_read_active_job": pipeline_job.read_active_job,
            "_uat_launch_job": pipeline_job.launch_job,
            "_verify_glm_h2_connection": lambda: None,
            "_verify_glm_h3_connection": lambda: None,
            "_verify_deepseek_h2_connection": lambda: None,
            "_uat_load_run_context": lambda: {},
            "_uat_save_run_context": lambda *a, **k: None,
            "_uat_matching_approved_clarifications": lambda path: {},
            "_uat_task_run_id": lambda **k: "offline-ui-e2e-task",
            "uploaded_file": _FakeUpload(),
            "selected_generation_model": "deepseek-v4.1-flash",
            "generator_prompt_version": "H0",
            "selected_backend": "direct_api",
            "bank_v1_enabled": False, "bank_v1_react_enabled": False,
            "issue_agent_enabled": False,
        }
        exec(compile(ast.fix_missing_locations(
            ast.Module(body=[node], type_ignores=[])), str(APP), "exec"), ns)
        launch = ns["_uat_launch_nonblocking_generation"]
        launch(resume=False)

        before = {p.name for p in RUNS_DIR.iterdir() if p.is_dir()}
        deadline = time.time() + 240
        job = None
        while time.time() < deadline:
            job = pipeline_job.read_active_job(ROOT)
            if job and job.get("status") in ("completed", "failed"):
                break
            time.sleep(2)
        self.assertIsNotNone(job, "no active job after launch")
        self.assertEqual(job.get("status"), "completed", job)

        after = {p.name for p in RUNS_DIR.iterdir() if p.is_dir()}
        new_dirs = sorted(after - before)
        self.assertEqual(len(new_dirs), 1, new_dirs)
        run_dir = RUNS_DIR / new_dirs[0]
        self.addCleanup(shutil.rmtree, run_dir, True)
        pipeline_job.clear_active_job(ROOT)
        return run_dir

    def _assert_output_persisted(self, run_dir):
        gate = json.loads(
            (run_dir / "final_pipeline_status.json").read_text(encoding="utf-8"))
        self.assertEqual(gate.get("pipeline_status"), "PASS", gate)
        self.assertEqual(gate.get("gate_status"), "PASS", gate)
        workbook = load_workbook(run_dir / "UAT_Final.xlsx")
        sheet = workbook["UAT Test Cases"]
        self.assertEqual(sheet.max_column, 10)
        self.assertGreater(sheet.max_row - 1, 0)

    def test_zh_full_production_chain_persists_output(self):
        run_dir = self._run_chain("中文")
        self._assert_output_persisted(run_dir)

    def test_en_full_production_chain_persists_output(self):
        run_dir = self._run_chain("English")
        self._assert_output_persisted(run_dir)


if __name__ == "__main__":
    unittest.main(verbosity=2)
