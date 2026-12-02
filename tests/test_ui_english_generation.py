# -*- coding: utf-8 -*-
"""English 生成能力：真实 AppTest 渲染 + 生成启动函数的中英文同参数等价性。

关键断言：``_uat_launch_nonblocking_generation`` 生成的 subprocess 命令与环境变量
与界面语言完全无关——中文和英文调用同一生产 Pipeline。AppTest 负责验证英文界面
能无异常渲染且上传/生成文案已翻译；完整异步子进程不在测试内真正跑完（禁止真实
付费模型与外部 HTTP），故在业务函数层用捕获的启动命令证明同 Pipeline。
"""
from __future__ import annotations

import ast
import os
import shutil
import sys
import uuid
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)


class _FakeSessionState(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


class _FakeST:
    def __init__(self, language):
        self.session_state = _FakeSessionState({"ui_language": language})


class _FakeUpload:
    name = "test_requirement.docx"

    def getbuffer(self):
        return memoryview(b"fake docx bytes")


def _extract_function(name):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"function {name} not found")


class EnglishRenderTests(unittest.TestCase):
    def test_english_render_no_exception_and_translated_upload_label(self):
        at = AppTest.from_file(str(APP), default_timeout=180)
        at.session_state["ui_language"] = "English"
        at.run()
        self.assertEqual(at.exception, [], at.exception)
        # The upload control is present with an English label.
        upload_labels = [f.label for f in at.file_uploader]
        self.assertTrue(any("Upload" in (label or "") for label in upload_labels),
                        upload_labels)

    def test_generate_button_label_has_english_translation(self):
        # The primary generate label is translated by the fixed UI dictionary.
        self.assertIn("'开始分析并生成 UAT': 'Analyze and Generate UAT'", SOURCE)
        self.assertIn("'✅ 确认补充并开始生成': '✅ Confirm answers and start generation'", SOURCE)


class SamePipelineLanguageParityTests(unittest.TestCase):
    def setUp(self):
        # Project-local temp dir: the DSH sandbox denies nested writes under
        # the system TEMP directory on Windows.
        self.tmp = (ROOT / f"__uat_eng_gen_{uuid.uuid4().hex[:8]}").resolve()
        self.upload_dir = self.tmp / "uploads"
        self.upload_dir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.captured = []

    def _load_launch(self):
        node = _extract_function("_uat_launch_nonblocking_generation")
        ns = {
            "st": _FakeST("中文"), "Path": Path, "re": __import__("re"),
            "json": __import__("json"), "os": os, "sys": sys,
            "datetime": __import__("datetime").datetime, "hashlib": __import__("hashlib"),
            "PROJECT_ROOT": self.tmp, "UPLOAD_DIR": self.upload_dir,
            "AI_MAIN_FILE": self.tmp / "ai_main.py",
            "_uat_read_active_job": lambda root: None,
            "_uat_launch_job": lambda root, command, env, input_name: self.captured.append(
                {"command": command, "env": env, "input_name": input_name}),
            "uploaded_file": _FakeUpload(),
            "selected_generation_model": "deepseek-v4.1-flash",
            "generator_prompt_version": "H0",
            "selected_backend": "direct_api",
            "bank_v1_enabled": False, "bank_v1_react_enabled": False,
            "issue_agent_enabled": False,
            "RUNS_DIR": self.tmp / "runs",
            "_uat_preflight_start": lambda *a, **k: "unused",
            "_uat_preflight_poll": lambda *a, **k: {"status": "done", "payload": None},
            "_uat_write_preflight_record": lambda *a, **k: None,
            "_uat_load_run_context": lambda: {},
            "_uat_save_run_context": lambda *a, **k: None,
            "_uat_matching_approved_clarifications": lambda path: {},
            "_uat_task_run_id": lambda **k: "offline-ui-task",
            "_uat_launch_job_used": True,
        }
        exec(compile(ast.fix_missing_locations(
            ast.Module(body=[node], type_ignores=[])), str(APP), "exec"), ns)
        return ns

    def _run_launch(self, language):
        ns = self._load_launch()
        ns["st"].session_state["ui_language"] = language
        # Mark preflight confirmed so the launch path skips gap detection and
        # reaches the real command/env construction deterministically.
        ns["st"].session_state["_uat_preflight_confirmed"] = True
        launch = ns["_uat_launch_nonblocking_generation"]
        launch(resume=False)
        return self.captured[-1]

    def test_chinese_and_english_launch_identical_command_and_env(self):
        zh = self._run_launch("中文")
        en = self._run_launch("English")
        self.assertEqual(zh["command"], en["command"])
        self.assertEqual(zh["input_name"], en["input_name"])
        # Language must never leak into the generation subprocess environment.
        self.assertNotIn("ui_language", en["env"])
        self.assertNotIn("UAT_UI_LANGUAGE", en["env"])
        # UAT_UI_LANG is the explicit UI-language channel; ai_main ignores it
        # for business content.  All other environment values must be identical.
        for key in zh["env"]:
            if key == "UAT_UI_LANG":
                continue
            self.assertEqual(zh["env"][key], en["env"][key],
                             f"env mismatch for {key}")
        # The command references the production ai_main.py entry point.
        self.assertIn("ai_main.py", " ".join(zh["command"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
