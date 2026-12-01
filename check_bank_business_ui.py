# -*- coding: utf-8 -*-
"""BANK_V1 business-facing AC UI smoke tests.

Runs on the uploaded app.py without importing Streamlit, calling models or touching
any real Run folders. The simulated review data live only in a TemporaryDirectory.
"""
import ast
import json
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / 'app.py'
SOURCE = APP.read_text(encoding='utf-8-sig')
TREE = ast.parse(SOURCE)
FUNCTIONS = {n.name: n for n in TREE.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def calls_in(node, method):
    return [c for c in ast.walk(node) if isinstance(c, ast.Call) and
            isinstance(c.func, ast.Attribute) and c.func.attr == method]


class FakeBlock:
    def __init__(self, ui, name):
        self.ui, self.name = ui, name
    def __enter__(self):
        self.ui.stack.append(self.name)
        return self
    def __exit__(self, *args):
        self.ui.stack.pop()
    def __getattr__(self, name):
        return getattr(self.ui, name)


class FakeUI:
    def __init__(self, run_id):
        self.session_state = {'ui_language': '中文', 'last_run_status': 'success',
                              'last_run_summary': {'run_id': run_id}}
        self.stack = []
        self.events = []
        self.buttons = []
    def _event(self, kind, *args, **kwargs):
        self.events.append((kind, tuple(self.stack), args, kwargs))
    def expander(self, label, **kwargs):
        self._event('expander', label, **kwargs)
        return FakeBlock(self, 'EXPANDER:' + label)
    def container(self, **kwargs):
        self._event('container', **kwargs)
        return FakeBlock(self, 'CONTAINER')
    def columns(self, n):
        self._event('columns', n)
        return [FakeBlock(self, 'COLUMN') for _ in range(n)]
    def selectbox(self, label, options, **kwargs):
        self._event('selectbox', label, **kwargs)
        return list(options)[0]
    def button(self, label, **kwargs):
        self._event('button', label, **kwargs)
        self.buttons.append((label, tuple(self.stack)))
        return False
    def __getattr__(self, name):
        if name == 'rerun':
            raise AssertionError('Default read-only render must not call st.rerun')
        def record(*args, **kwargs):
            self._event(name, *args, **kwargs)
        return record


def render_ui(*, readonly=False, running=False, case_count=2):
    with tempfile.TemporaryDirectory() as t:
        folder = Path(t)
        (folder / 'bank_v1').mkdir()
        (folder / 'bank_v1' / 'scenario_plan.json').write_text(
            json.dumps({'requirements': []}), encoding='utf-8')
        (folder / 'bank_v1' / 'final_evidence_audit.json').write_text('{}', encoding='utf-8')
        run_id = 'SYNTHETIC_RUN_001'
        ui = FakeUI(run_id)
        if running:
            ui.session_state['last_run_status'] = 'running'
        audit = {'counts': {'PASS': 0, 'FAIL': 0, 'NEEDS_EVIDENCE': 1},
                 'case_results': [{'case_id': 'AI-TC-001', 'requirement_id': 'REQ-001',
                                   'status': 'NEEDS_EVIDENCE',
                                   'candidate_acceptance_criteria': [
                                       {'label': f'原文列表第 {i+1} 条', 'source_path': f'requirements[0].acceptance_criteria[{i}]',
                                        'text': f'Given event {i}, the banking system must react.', 'match_type': 'POST_HOC_QUOTE_CANDIDATE'}
                                       for i in range(case_count)],
                                   'evidence': {'candidate_quote': 'Given event 0...'},
                                   'validation_reason': '原始案例未带证据引用'}]}
        node = FUNCTIONS['_uat_bank_show_evidence_audit']
        cut = ast.Module(body=[node], type_ignores=[])
        namespace = {
            'st': ui,
            'json': json,
            're': re,
            'Path': Path,
            '_uat_bank_verified_folder': lambda *_: folder,
            '_uat_bank_load_or_build_audit': lambda *args: audit,
            '_uat_bank_read_human_review': lambda *_: {'decisions': [], 'events': []},
            '_uat_bank_human_candidate_key': lambda c,r,item: str(item['source_path']),
            '_uat_bank_write_human_decision': lambda *args: (_ for _ in ()).throw(AssertionError('Unexpected write')),
            # New presentation helper is available in the real app module; the
            # isolated legacy test compiles only the viewer, so mock display.
            '_uat_ui_wrapped_readonly_table': lambda *a, **k: ui._event('wrapped_table', *a, **k),
        }
        # The optional semantic-judgement sidecar is a real dependency of the
        # viewer; compile the genuine helpers so its absent-file path is tested.
        for helper in ('_uat_bank_norm_ac', '_uat_bank_load_semantic_judge'):
            helper_node = FUNCTIONS.get(helper)
            if helper_node is not None:
                exec(compile(ast.fix_missing_locations(
                    ast.Module(body=[helper_node], type_ignores=[])), str(APP), 'exec'), namespace)
        exec(compile(ast.fix_missing_locations(cut), str(APP), 'exec'), namespace)
        namespace['_uat_bank_show_evidence_audit'](run_id, small=readonly)
        return ui


class BusinessUIStandaloneChecks(unittest.TestCase):
    def test_01_syntax(self):
        compile(SOURCE, str(APP), 'exec')
    def test_02_ac_is_existing_audit_list(self):
        code = ast.get_source_segment(SOURCE, FUNCTIONS['_uat_bank_show_evidence_audit'])
        self.assertIn("entry.get('candidate_acceptance_criteria')", code)
    def test_03_reuses_case_requirement_identity(self):
        code = ast.get_source_segment(SOURCE, FUNCTIONS['_uat_bank_show_evidence_audit'])
        self.assertIn("entry.get('requirement_id'", code)
        self.assertIn("entry.get('case_id'", code)
    def test_04_no_second_matching_or_model_call(self):
        fn = FUNCTIONS['_uat_bank_show_evidence_audit']
        for name in ['audit_case_evidence', 'generate_structured', 'create_llm_client']:
            self.assertNotIn(name, ast.get_source_segment(SOURCE, fn))
        self.assertEqual(len([n for n in ast.walk(fn) if isinstance(n, ast.Name)
                              and n.id == '_uat_bank_load_or_build_audit']), 2)  # Initial and Final
    def test_05_all_quality_logic_entrypoints_present(self):
        for name in ['_uat_bank_load_or_build_audit', '_uat_bank_write_human_decision',
                     '_uat_bank_read_human_review', '_uat_bank_evidence_active_fragment',
                     '_uat_render_current_run_results']:
            self.assertIn(name, FUNCTIONS)
    def test_06_default_compact_summary(self):
        ui = render_ui()
        text = '\n'.join(str(event[2]) for event in ui.events)
        self.assertIn('REQ-001', text)
        labels = '\n'.join(str(e[2]) for e in ui.events if e[0] == 'expander')
        self.assertIn('全部案例 AC 映射明细', labels)
    def test_07_ac_review_panel_removed(self):
        ui = render_ui()
        self.assertEqual(ui.buttons, [])
        labels = '\n'.join(str(e[2]) for e in ui.events if e[0] == 'expander')
        self.assertNotIn('人工审核 AC 关联', labels)
        self.assertNotIn('业务需求与验收条件', labels)
    def test_08_advanced_is_collapsed(self):
        ui = render_ui()
        for event in ui.events:
            if event[0] == 'expander':
                self.assertFalse((event[3] or {}).get('expanded'), event[2])
    def test_09_history_readonly_no_write_buttons(self):
        ui = render_ui(readonly=True)
        self.assertFalse(ui.buttons)
    def test_10_running_no_write_buttons(self):
        ui = render_ui(running=True)
        self.assertFalse(ui.buttons)
    def test_11_no_per_case_review_controls(self):
        ui = render_ui(case_count=5)
        self.assertEqual(ui.buttons, [])
        labels = '\n'.join(str(e[2]) for e in ui.events if e[0] == 'expander')
        self.assertNotIn('另外 3 条候选', labels)
    def test_12_full_evidence_remains_accessible(self):
        ui = render_ui()
        labels = '\n'.join(str(e[2]) for e in ui.events if e[0] == 'expander')
        self.assertIn('全部案例 AC 映射明细', labels)
        self.assertIn('人工确认/否决完整记录', labels)
        self.assertIn('Planner 全部场景', labels)
    def test_13_original_scoring_and_excel_not_written_in_ui(self):
        fn = FUNCTIONS['_uat_bank_show_evidence_audit']
        text = ast.get_source_segment(SOURCE, fn)
        for phrase in ['UAT_Final.xlsx).write', 'evaluation_results.json', 'scoring_rules', 'gen_prompt']:
            self.assertNotIn(phrase, text)
    def test_14_no_write_controls_in_ac_panel(self):
        """The per-case AC review moved out of this panel entirely."""
        code = ast.get_source_segment(SOURCE, FUNCTIONS['_uat_bank_show_evidence_audit'])
        self.assertNotIn('st.button(', code)
        self.assertNotIn('_uat_bank_write_human_decision(', code)
        self.assertNotIn('uat_bank_audit_case_', code)
    def test_16_generated_workflow_unmodified_by_new_imports(self):
        self.assertIn('def _uat_render_current_run_results():', SOURCE)
        self.assertIn('def _uat_prepare_for_new_generation_click():', SOURCE)
        self.assertIn('def _uat_stop_all_generation_tasks(project_root):', SOURCE)


if __name__ == '__main__':
    print('BANK_V1 business UI check (synthetic Run only; NO API, no real archives modified)')
    unittest.main(verbosity=2)
