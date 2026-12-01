# -*- coding: utf-8 -*-
"""UI-only, offline regression tests. Does NOT call API or touch any real Run."""
from __future__ import annotations
import ast
import copy
from pathlib import Path
import types
import unittest

ROOT = Path(__file__).resolve().parent
APP = ROOT / 'app.py'
SOURCE = APP.read_text(encoding='utf-8-sig')
TREE = ast.parse(SOURCE)


def function_source(name):
    f = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(SOURCE, f), f


class Session(dict):
    """Minimal Streamlit-compatible state used only in a sandbox."""
    pass


class NewGenerationViewChecks(unittest.TestCase):
    def test_01_python_parses(self):
        compile(SOURCE, str(APP), 'exec')

    def test_02_previous_run_is_saved_before_detach(self):
        src, node = function_source('_uat_prepare_for_new_generation_click')
        self.assertLess(src.index('_uat_checkpoint()'), src.index('_uat_clear_active_workspace('))
        self.assertLess(src.index('_uat_clear_active_workspace('), src.index('st.session_state.update('))

    def test_03_callback_clears_old_ui_without_deleting_run(self):
        _, node = function_source('_uat_prepare_for_new_generation_click')
        previous = {
            'last_run_status': 'success',
            'last_run_summary': {'run_id': '20261105_010203', 'pipeline_completed': True},
            'last_run_logs': ['old log'],
            'review_uat_rows': [{'Test Case ID': 'OLD-TC-001'}],
            'last_uat_rows': [{'Test Case ID': 'OLD-TC-001'}],
            '_uat_workspace_restored': '20261105_010203',
            'uat_chat_history_run_picker': '20261105_010203',
            '_uat_history_panel_open': True,
            'review_editor_version': 4,
            'last_failed_run_id': '20261104_040506',
            'last_failed_input_path': 'unused-existing-requirement.docx',
        }
        state = Session(previous)
        saved = []
        actions = []
        def checkpoint():
            saved.append(dict(state))
        def clear_workspace(root):
            actions.append('clear active pointer')
        def clear_job(root):
            actions.append('clear job pointer')
        ns = {
            'st': types.SimpleNamespace(session_state=state),
            '_uat_checkpoint': checkpoint,
            '_uat_clear_active_workspace': clear_workspace,
            '_uat_clear_active_job': clear_job,
            '_UAT_PROJECT_ROOT': Path('/temporary-fake-root'),
        }
        code = ast.Module(body=[node], type_ignores=[])
        exec(compile(ast.fix_missing_locations(code), '<in-memory-test>', 'exec'), ns)
        ns['_uat_prepare_for_new_generation_click']()
        self.assertEqual(saved[0]['last_run_summary']['run_id'], '20261105_010203')
        self.assertEqual(actions, ['clear active pointer', 'clear job pointer'])
        self.assertIsNone(state['last_run_summary'])
        self.assertEqual(state['last_run_logs'], [])
        self.assertEqual(state['review_uat_rows'], [])
        self.assertEqual(state['last_uat_rows'], [])
        self.assertEqual(state['last_run_status'], 'running')
        self.assertEqual(state['_uat_workspace_restored'], '')
        self.assertTrue(state['_uat_history_panel_open'])
        self.assertEqual(state['uat_chat_history_run_picker'], '20261105_010203')
        self.assertEqual(state['review_editor_version'], 5)
        # Resume metadata is retained until the original existing resume path reads it.
        self.assertEqual(state['last_failed_run_id'], '20261104_040506')
        self.assertEqual(state['last_failed_input_path'], 'unused-existing-requirement.docx')

    def test_04_start_button_uses_pre_rerun_reset(self):
        self.assertIn('on_click=_uat_prepare_for_new_generation_click', SOURCE)
        self.assertIn("st.session_state['_uat_pending_pipeline_execute'] = 'new'", SOURCE)

    def test_05_two_pass_execution_prevents_stale_results(self):
        self.assertIn("st.session_state.pop('_uat_pending_pipeline_execute', '')", SOURCE)
        self.assertIn("start_pipeline_clicked = _uat_execute_pending == 'new'", SOURCE)
        self.assertIn("if st.session_state.get('_uat_pending_pipeline_execute') in ('new', 'resume'):", SOURCE)
        first = SOURCE.index("st.session_state.pop('_uat_pending_pipeline_execute', '')")
        queue = SOURCE.index("st.session_state['_uat_pending_pipeline_execute'] = 'new'")
        execution = SOURCE.index('if start_pipeline_clicked or resume_pipeline_clicked:')
        final = SOURCE.rfind("if st.session_state.get('_uat_pending_pipeline_execute') in ('new', 'resume'):")
        self.assertLess(first, queue)
        self.assertLess(queue, execution)
        self.assertLess(execution, final)
        self.assertIn('_uat_launch_pending_after_clean_frame()', SOURCE[final:final+140])
        self.assertIn('def _uat_launch_pending_after_clean_frame():', SOURCE)
        self.assertIn('@st.fragment(run_every="1s")', SOURCE)
        # The first fragment call must RETURN and let the clean page finish;
        # only the second timer invocation starts the actual generation.
        fn, _ = function_source('_uat_launch_pending_after_clean_frame')
        self.assertIn("st.session_state.pop('_uat_clean_generation_view_ready', False)", fn)
        self.assertIn("st.session_state['_uat_clean_generation_view_ready'] = True", fn)

    def test_05b_blank_frame_completes_before_launch(self):
        _, function_node = function_source('_uat_launch_pending_after_clean_frame')
        session = Session(_uat_pending_pipeline_execute='new')
        reruns = []
        st = types.SimpleNamespace(session_state=session, rerun=lambda: reruns.append('full'))
        # Only this tiny fragment is executed. No real Streamlit/app subprocess.
        ns = {'st': st}
        function_node = copy.deepcopy(function_node)
        function_node.decorator_list = []  # only emulate the fragment body
        mod = ast.fix_missing_locations(ast.Module(body=[function_node], type_ignores=[]))
        exec(compile(mod, '<memory-fragment>', 'exec'), ns)
        ns['_uat_launch_pending_after_clean_frame']()
        self.assertEqual(reruns, [])  # first pass must end WITHOUT an early rerun
        self.assertTrue(session['_uat_clean_generation_view_ready'])
        ns['_uat_launch_pending_after_clean_frame']()
        self.assertEqual(reruns, ['full'])  # only after a completed UI pass
        self.assertEqual(session['_uat_pending_pipeline_execute'], 'new')

    def test_06_resume_also_has_clean_ui_pass(self):
        self.assertIn("resume_pipeline_clicked = _uat_execute_pending == 'resume'", SOURCE)
        self.assertIn("st.session_state['_uat_pending_pipeline_execute'] = 'resume'", SOURCE)

    def test_07_chat_is_unavailable_before_loading_history(self):
        fn, _ = function_source('_render_run_scoped_chat_assistant')
        a = fn.index("st.session_state.get('last_run_status') == 'running'")
        b = fn.index('run_summary = st.session_state.get')
        c = fn.index('config = run_manifest(run_path)')
        self.assertLess(a, b)
        self.assertLess(b, c)
        self.assertIn('AI Chat 暂不可操作', fn)
        self.assertIn("with st.popover('🤖'", fn)

    def test_08_history_preview_is_still_readable_during_generation(self):
        fn, _ = function_source('_render_historical_uat_cases_and_chats')
        self.assertIn('_uat_render_readonly_history_details(record)', fn)
        self.assertIn("is_generating = bool(job", fn)
        self.assertNotIn('disabled=is_generating', fn)
        self.assertIn('_uat_cancel_for_explicit_history_edit()', fn)
        self.assertIn('return \'preview\'', fn)

    def test_09_only_explicit_history_open_loads_editable_run(self):
        fn, _ = function_source('_render_historical_uat_cases_and_chats')
        self.assertIn('_restore_selected_history_run(record)', fn)
        self.assertIn('✏️ 修改历史｜切换到此 Run 的完整可编辑工作台', fn)
        self.assertNotIn('disabled=is_generating', fn)
        self.assertIn('_uat_cancel_for_explicit_history_edit()', fn)

    def test_10_no_original_excel_or_gold_edits(self):
        fn, _ = function_source('_uat_prepare_for_new_generation_click')
        self.assertNotIn('unlink(', fn)
        self.assertNotIn('UAT_Initial.xlsx', fn)
        self.assertNotIn('UAT_Final.xlsx', fn)
        self.assertNotIn('benchmark', fn.lower())
        self.assertNotIn('evaluation', fn.lower())

    def test_11_existing_review_and_history_sections_unchanged(self):
        self.assertIn("st.markdown('### 02 · 生成结果、AC 核验与人工审核'", SOURCE)
        self.assertIn('def _uat_render_current_run_results():', SOURCE)
        self.assertIn('def _uat_render_history_preview_only():', SOURCE)
        self.assertIn("st.markdown('### 03 · 历史 Run、AI 助手与文件管理'", SOURCE)
        self.assertIn('render_persistent_uat_table()', SOURCE)

    def test_12_no_model_prompt_generation_changes(self):
        self.assertIn('env["UAT_CODEBUDDY_MODEL"] = selected_generation_model', SOURCE)
        self.assertIn('env["UAT_LLM_BACKEND"] = selected_backend', SOURCE)
        self.assertIn('env["UAT_BANK_V1_ENABLED"]', SOURCE)
        self.assertIn('GeneratorClass', SOURCE) if 'GeneratorClass' in SOURCE else self.assertIn('generator_prompt_version', SOURCE)


if __name__ == '__main__':
    print('Safe UI check: temporary in-memory state only; no Run files/API/Streamlit launched.')
    unittest.main(verbosity=2)
