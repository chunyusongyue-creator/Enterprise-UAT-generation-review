# -*- coding: utf-8 -*-
"""Offline, synthetic checks for nonblocking generation / history / robot.

No Streamlit server, real Run folder, real model API, or Excel is touched.
Run from the same directory as the patched app.py.
"""
from __future__ import annotations

import ast
import datetime
import os
from pathlib import Path
import re
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)


def get_fn(name):
    matches = [node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == name]
    if len(matches) != 1:
        raise AssertionError(f"Could not uniquely locate {name}")
    return matches[0]


def fn_source(name):
    return ast.get_source_segment(SOURCE, get_fn(name))


class State(dict):
    def __getattr__(self, item):
        try:
            return self[item]
        except KeyError:
            raise AttributeError(item)

    def __setattr__(self, item, value):
        self[item] = value


class Upload:
    name = "fictional_requirement.docx"

    def getbuffer(self):
        return b"SYNTHETIC DO NOT USE"


class GenerationViewTest(unittest.TestCase):
    def test_01_python_syntax(self):
        compile(SOURCE, str(APP), "exec")

    def test_02_background_launcher_uses_existing_runner(self):
        fn = fn_source("_uat_launch_nonblocking_generation")
        self.assertIn("_uat_launch_job(PROJECT_ROOT, command, env", fn)
        self.assertNotIn("_iter_process_output", fn)
        self.assertNotIn("process.wait", fn)
        self.assertNotIn("subprocess.run(", fn)

    def test_03_launch_guard_cannot_overwrite_running_job(self):
        fn = fn_source("_uat_launch_nonblocking_generation")
        self.assertIn("'starting', 'running', 'completed', 'failed'", fn)
        self.assertIn("还有一项后台生成", fn)
        self.assertIn("_uat_launch_guard_busy", SOURCE)
        # 检测/生成期间两个按钮都要禁用（现在允许与 preflight_wait 组合）。
        self.assertGreaterEqual(SOURCE.count("_uat_launch_guard_busy"), 2)
        self.assertIn("_uat_preflight_wait", SOURCE)

    def test_04_same_model_prompt_and_bank_flags_in_child(self):
        fn = fn_source("_uat_launch_nonblocking_generation")
        for name in ("UAT_CODEBUDDY_MODEL", "UAT_LLM_BACKEND", "UAT_MODEL_FAMILY",
                     "UAT_BANK_V1_ENABLED", "UAT_BANK_V1_REACT_ENABLED", "PYTHONUTF8"):
            self.assertIn(name, fn)
        self.assertIn("'--generator-version', generator_prompt_version", fn)

    def test_05_run_manifest_protected_on_resume(self):
        fn = fn_source("_uat_launch_nonblocking_generation")
        for item in ("experiment_config.json", "llm_backend", "model",
                     "generator_prompt_version", "bank_v1_enabled", "bank_v1_react_enabled"):
            self.assertIn(item, fn)

    def test_06_real_detached_launch_is_fast_mock(self):
        """Execute ONLY the new function with mock calls and a temporary directory."""
        with tempfile.TemporaryDirectory(prefix="uat_nonblocking_synthetic_") as d:
            root = Path(d)
            upload_dir = root / "uploads"
            upload_dir.mkdir()
            events = []
            state = State(last_failed_run_id="OLD", last_failed_input_path="OLD-INPUT")
            mock_st = types.SimpleNamespace(session_state=state)
            def fake_launch(root, command, env, *, input_name):
                events.append((command, dict(env), input_name))
            ns = {
                'st': mock_st, 'PROJECT_ROOT': root, 'RUNS_DIR': root / 'runs',
                'UPLOAD_DIR': upload_dir, 'AI_MAIN_FILE': root / 'ai_main.py',
                'uploaded_file': Upload(), 'sys': sys, 'os': os, 'json': __import__('json'), 'hashlib': __import__('hashlib'),
                'Path': Path, 'datetime': datetime.datetime,
                '_uat_read_active_job': lambda root: None,
                '_uat_launch_job': fake_launch,
                'generator_prompt_version': 'H2',
                'selected_generation_model': 'deepseek-v4.1-flash',
                'selected_backend': 'direct_api',
                'bank_v1_enabled': True, 'bank_v1_react_enabled': True,
                '_verify_glm_h2_connection': lambda: None,
                '_verify_glm_h3_connection': lambda: None,
                '_verify_deepseek_h2_connection': lambda: None,
                '_uat_preflight_start': lambda *a, **k: 'preflight-key',
                '_uat_preflight_poll': lambda key: {'status': 'done',
                                                    'payload': None, 'error': ''},
                '_uat_write_preflight_record': lambda *a, **k: None,
            }
            module = ast.fix_missing_locations(ast.Module(body=[get_fn('_uat_launch_nonblocking_generation')], type_ignores=[]))
            exec(compile(module, '<synthetic_ui_test>', 'exec'), ns)
            saved = ns['_uat_launch_nonblocking_generation'](resume=False)
            self.assertEqual(len(events), 1)
            command, env, input_name = events[0]
            self.assertTrue(saved.is_file())
            self.assertEqual(input_name, 'fictional_requirement.docx')
            self.assertEqual(command[-2:], ['--generator-version', 'H2'])
            self.assertEqual(env['UAT_CODEBUDDY_MODEL'], 'deepseek-v4.1-flash')
            self.assertEqual(env['UAT_LLM_BACKEND'], 'direct_api')
            self.assertEqual(env['UAT_BANK_V1_ENABLED'], '1')
            self.assertEqual(env['UAT_BANK_V1_REACT_ENABLED'], '1')
            self.assertEqual(state['last_run_status'], 'running')
            self.assertTrue(state['_uat_workspace_suspended'])
            self.assertEqual(state['last_run_summary'], None)
            self.assertEqual(state['last_failed_run_id'], '')

    def test_07_active_job_refused_in_synthetic_test(self):
        body = fn_source('_uat_launch_nonblocking_generation')
        self.assertLess(body.index("if active and active.get('status')"), body.index("saved.write_bytes"))

    def test_08_old_blocking_loop_is_bypassed(self):
        a = SOURCE.index("if start_pipeline_clicked or resume_pipeline_clicked:\n    try:\n        _uat_launch_nonblocking_generation")
        b = SOURCE.index("if start_pipeline_clicked or resume_pipeline_clicked:\n\n    resume_run_id", a + 30)
        self.assertIn('start_pipeline_clicked = False', SOURCE[a:b])
        self.assertIn('resume_pipeline_clicked = False', SOURCE[a:b])
        self.assertLess(a, b)

    def test_09_fragment_polls_without_waiting(self):
        fn = fn_source('_uat_monitor_background_generation')
        self.assertIn('@st.fragment(run_every="1s")', SOURCE[SOURCE.index(fn)-55:SOURCE.index(fn)])
        self.assertIn('_uat_read_job_lines(job)', fn)
        self.assertNotIn('time.sleep', fn)
        self.assertNotIn('_iter_process_output(', fn)
        self.assertNotIn('process.wait(', fn)

    def test_10_section_02_is_always_present(self):
        section = "st.markdown('### 02 · 生成结果、AC 核验与人工审核'"
        self.assertIn(section, SOURCE)
        self.assertIn("st.session_state.get('last_run_status') == 'running'", fn_source('_uat_render_current_run_results'))

    def test_11_history_picker_is_fragment_independent(self):
        self.assertRegex(SOURCE, r'@st\.fragment\s+def _uat_render_history_preview_only\(')
        fn = fn_source('_render_historical_uat_cases_and_chats')
        self.assertIn('_uat_render_readonly_history_details(record)', fn)
        self.assertNotIn('disabled=is_generating', fn)  # explicit edit now cancels generation safely
        self.assertIn('_uat_cancel_for_explicit_history_edit()', fn)
        self.assertIn("return 'preview'", fn)

    def test_12_robot_visible_in_generation_but_chat_blocked(self):
        fn = fn_source('_render_run_scoped_chat_assistant')
        self.assertIn("with st.popover('🤖'", fn)
        self.assertIn("'last_run_status') == 'running'", fn)
        self.assertLess(fn.index("'last_run_status') == 'running'"), fn.index('render_assistant('))
        self.assertIn('AI Chat 暂不可操作', fn)
        self.assertIn('_render_run_scoped_chat_assistant()', fn_source('_uat_render_current_run_results'))

    def test_13_logs_are_scrollable_not_disabled(self):
        fn = fn_source('_uat_monitor_background_generation')
        self.assertIn('st.code(', fn)
        self.assertIn('height=340', fn)
        self.assertNotIn('disabled=True', fn)
        self.assertIn('_uat_format_stage_spaced_log', fn)
        self.assertIn('_uat_current_selection_log_header', fn)

    def test_14_other_run_logs_not_mixed(self):
        fn = fn_source('_uat_monitor_background_generation')
        self.assertIn('_uat_read_job_lines(job)', fn)
        self.assertNotIn('last_run_logs', fn)
        self.assertNotIn('UAT_Final.xlsx', fn)

    def test_15_no_original_excel_benchmark_or_chat_storage_writes(self):
        fn = fn_source('_uat_launch_nonblocking_generation')
        self.assertNotIn('UAT_Initial.xlsx', fn)
        self.assertNotIn('UAT_Final.xlsx', fn)
        self.assertNotIn('benchmark_results', fn)
        self.assertNotIn('chat_history.db', fn)
        self.assertNotIn('review_uat_rows', fn)

    def test_16_streamlit_not_disabled_on_background_branch(self):
        fn = fn_source('_uat_monitor_background_generation')
        self.assertNotIn('st.text_area(', fn)
        self.assertNotIn('st.stop()', fn)
        self.assertNotIn('disabled=True', fn)

    def test_17_history_backing_dataset_left_untouched(self):
        before = fn_source('_render_historical_uat_cases_and_chats')
        self.assertIn('st.session_state', before)
        self.assertIn('_uat_render_readonly_history_details(record)', before)

    def test_18_old_chats_are_not_reconnected_to_new_run(self):
        fn = fn_source('_render_run_scoped_chat_assistant')
        self.assertIn('_uat_verified_folder_id(RUNS_DIR, run_path)', fn)
        self.assertIn('config = run_manifest(run_path)', fn)
        self.assertIn("if not run_summary.get('pipeline_completed')", fn)

    def _run_preflight_fragment(self, state, job, key='doc.docx|10|20', **patches):
        """Execute the real 1-second fragment with synthetic session state."""
        calls = []
        st = types.SimpleNamespace(
            session_state=state,
            fragment=lambda *a, **k: (lambda fn: fn),
            warning=lambda msg: calls.append(('warning', str(msg))),
            info=lambda msg: calls.append(('info', str(msg))),
            caption=lambda msg: calls.append(('caption', str(msg))),
            markdown=lambda msg: calls.append(('markdown', str(msg))),
            progress=lambda value: calls.append(('progress', value)),
            rerun=lambda: calls.append(('rerun', '')),
        )
        state.setdefault('_uat_preflight_wait', key)
        state.setdefault('_uat_preflight_started_at',
                         datetime.datetime.now().astimezone().isoformat())
        state['_uat_preflight_jobs'] = {key: job} if job is not None else {}
        ns = {'st': st, 'datetime': datetime.datetime, 'Path': Path,
              '_uat_preflight_poll': lambda key: (
                  state['_uat_preflight_jobs'].get(key)
                  or {'status': 'done', 'payload': None, 'error': ''}),
              '_uat_preflight_wait_active': lambda: True,
              '_uat_write_preflight_record': lambda *a, **k: calls.append(('record', a[0])),
              }
        ns.update(patches)
        module = ast.fix_missing_locations(ast.Module(
            body=[get_fn('_uat_preflight_poll_fragment')], type_ignores=[]))
        exec(compile(module, '<synthetic_preflight_fragment>', 'exec'), ns)
        ns['_uat_preflight_poll_fragment']()
        return calls

    def test_19_finished_preflight_must_continue_not_look_interrupted(self):
        """回归：语义复核一结束被当“中断”丢弃 → 页面卡在灰色按钮、02 空白。"""
        body = fn_source('_uat_preflight_poll_fragment')
        self.assertLess(body.index("job['status'] != 'done'"),
                        body.index("not _uat_preflight_wait_active()"))
        # (a) 完成且无缺口 → 自动进入生成
        state = State(last_run_status='checking_requirement')
        calls = self._run_preflight_fragment(
            state, {'status': 'done', 'payload': None, 'error': '', 'stage': 'done'})
        self.assertEqual(state.get('_uat_pending_pipeline_execute'), 'new')
        self.assertIn(('rerun', ''), calls)
        self.assertNotIn('_uat_preflight_wait', state)
        self.assertEqual(state.get('last_run_status'), 'checking_requirement')
        self.assertFalse(any(c[0] == 'warning' for c in calls))
        # (b) 完成但发现缺口 → 显示问题面板，不启动生成
        state = State(last_run_status='checking_requirement')
        calls = self._run_preflight_fragment(
            state, {'status': 'done', 'payload': {'questions': [{'gap_id': 'g'}]},
                    'error': ''})
        self.assertEqual(state['uat_preflight_questions'], {'questions': [{'gap_id': 'g'}]})
        self.assertEqual(state['last_run_status'], 'needs_clarification')
        self.assertNotIn('_uat_pending_pipeline_execute', state)
        self.assertIn(('rerun', ''), calls)
        # (c) 仍在运行 → 进度条，保留等待
        state = State(last_run_status='checking_requirement')
        calls = self._run_preflight_fragment(
            state, {'status': 'running', 'payload': None, 'error': '',
                    'stage': '模型语义复核'})
        self.assertEqual(state['_uat_preflight_wait'], 'doc.docx|10|20')
        self.assertIn(('markdown', '**正在进行：** 模型语义复核'), calls)
        self.assertNotIn('_uat_pending_pipeline_execute', state)
        # (d) 任务真正丢失 → 提示中断
        state = State(last_run_status='checking_requirement')
        calls = self._run_preflight_fragment(state, None)
        self.assertTrue(any(c[0] == 'warning' and '中断' in c[1] for c in calls))
        self.assertNotIn('_uat_preflight_wait', state)


if __name__ == '__main__':
    print('Safe: offline synthetic checks only; no real Run, API, or Streamlit server.')
    unittest.main(verbosity=2)
