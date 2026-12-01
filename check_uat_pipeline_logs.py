# -*- coding: utf-8 -*-
"""Offline, read-only code-level tests for pipeline log UI and Reviewer reasons.
Does not import Streamlit, invoke a model, open real Run records, or mutate history.
"""
from __future__ import annotations
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / 'app.py'
MAIN = ROOT / 'ai_main.py'
if not MAIN.exists():  # self-contained ZIP smoke check without a project installation
    MAIN = ROOT / 'optional_prebuilt_ai_main' / 'ai_main.py'


def load_pure_functions():
    tree = ast.parse(APP.read_text(encoding='utf-8-sig'))
    selected = ('_uat_log_display_section', '_uat_format_stage_spaced_log',
                '_uat_current_selection_log_header', '_uat_review_explanations_from_log',
                '_parse_duplicate_findings_from_logs', '_is_compact_live_log_line')
    funcs = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in selected]
    assert len(funcs) == len(selected)
    module = ast.fix_missing_locations(ast.Module(body=funcs, type_ignores=[]))
    ns = {'re': re}
    exec(compile(module, '<isolated app functions>', 'exec'), ns)
    return ns


class LogRestorationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = APP.read_text(encoding='utf-8-sig')
        cls.m = MAIN.read_text(encoding='utf-8-sig')
        ast.parse(cls.a)
        ast.parse(cls.m)
        cls.f = load_pure_functions()

    def test_01_sources_parse(self):
        self.assertTrue(self.a and self.m)

    def test_02_two_live_expanders_restored(self):
        self.assertIn('📜 本次原始生成日志（完整）', self.a)
        self.assertIn('📜 本次生成日志（已有记录）', self.a)
        self.assertIn('full_log_placeholder = st.empty()', self.a)

    def test_03_stored_original_log_expander_unchanged(self):
        self.assertIn('📜 本次原始生成日志（完整）', self.a)
        self.assertIn("data=log_text.encode('utf-8')", self.a)

    def test_04_no_last_30_compact_cut(self):
        self.assertNotIn('visible_logs\n                    )\n                ][-30:]', self.a)
        self.assertIn('full_log_placeholder.code(', self.a)

    def test_05_model_and_prompt_file_records_visible(self):
        self.assertTrue(self.f['_is_compact_live_log_line']('[Pipeline Files] Generator: src/generation/h0.py'))
        self.assertTrue(self.f['_is_compact_live_log_line']('[Pipeline Prompts] Generator: H0'))
        self.assertTrue(self.f['_is_compact_live_log_line']('[BANK_V1][ReAct] API_REQUEST'))

    def test_06_reviewer_issues_visible(self):
        for line in ('  Issue: REQ-001 | AI-TC-005 | Duplicate Scenario | Action: delete',
                     '    Description: duplicate transfer reversal',
                     '    Suggestion: delete AI-TC-005'):
            self.assertTrue(self.f['_is_compact_live_log_line'](line), line)

    def test_07_header_marks_config_as_config(self):
        h = self.f['_uat_current_selection_log_header']('deepseek-v4.1-flash', 'H0', 'direct_api')
        self.assertIn('deepseek-v4.1-flash', h)
        self.assertIn('H0', h)
        self.assertIn('not API verification', h)

    def test_08_stage_breaks(self):
        data = '[Pipeline Files] Generator: h0.py\n[LangGraph] Python Quality PASS: 2\n[LangGraph] Batch AI Semantic Review\n[LangGraph] Rewrite Targets: [\'AI-TC-005\']'
        result = self.f['_uat_format_stage_spaced_log'](data)
        self.assertIn('h0.py\n\n[LangGraph] Python Quality', result)
        self.assertIn('PASS: 2\n\n[LangGraph] Batch AI Semantic Review', result)
        self.assertIn('Review\n\n[LangGraph] Rewrite Targets', result)

    def test_09_no_log_loss(self):
        data = ['[Pipeline Prompts] Generator: H2', '[BANK_V1][Planner] COMPLETED',
                '[LangGraph] Semantic Review 已通过: False',
                '  Issue: REQ-001 | AI-TC-005 | Duplicate Scenario | Action: delete']
        result = self.f['_uat_format_stage_spaced_log']('\n'.join(data))
        for line in data:
            self.assertIn(line, result)
        self.assertEqual(len([x for x in result.splitlines() if x.strip()]), len(data))

    def test_10_first_failed_attempt_real_reason(self):
        log = ['--- Review History ---',
               'Attempt 1 | Cases=12 | Python=PASS | Semantic=FAIL | Result=FAIL | Issues=1',
               '  Issue: REQ-001 | AI-TC-005 | Duplicate Scenario | Action: delete',
               '    Description: 005 overlaps 011; both test reversal after failed transfer.',
               '    Suggestion: delete 005 and retain 011',
               'Attempt 2 | Cases=11 | Python=PASS | Semantic=PASS | Result=PASS | Issues=0']
        text = self.f['_uat_review_explanations_from_log'](log, {'delete_targets':['AI-TC-005']})
        self.assertIn('Reviewer Attempt 1：FAIL', text)
        self.assertIn('both test reversal', text)
        self.assertIn('delete 005', text)

    def test_11_missing_reason_never_invented(self):
        log = ['--- Review History ---',
               'Attempt 1 | Cases=12 | Python=PASS | Semantic=FAIL | Result=FAIL | Issues=1',
               '  Issue: REQ-001 | AI-TC-005 | Duplicate Scenario | Action: delete']
        text = self.f['_uat_review_explanations_from_log'](log, {'delete_targets':['AI-TC-005']})
        self.assertIn('未在当前日志中找到', text)
        self.assertNotIn('sender/customer debited', text)

    def test_12_summary_supplied_duplicate_details(self):
        summary = {'deleted_ids': ['AI-TC-005'], 'duplicate_findings': [
            {'test_case_id':'AI-TC-005', 'issue_type':'Duplicate Scenario',
             'detail':'Reviewer says both check a failed transfer refund'}]}
        value = self.f['_uat_review_explanations_from_log']([],summary)
        self.assertIn('Reviewer says both check', value)

    def test_13_duplicate_parser_following_description(self):
        data = ['Issue: REQ-001 | AI-TC-005 | Duplicate Scenario | Action: delete',
                '  Description: Reviewer detected duplicate reversal behaviour',
                '  Suggestion: keep AI-TC-011']
        found = self.f['_parse_duplicate_findings_from_logs'](data)
        self.assertEqual(1,len(found))
        self.assertIn('duplicate reversal',found[0]['detail'])
        self.assertIn('keep AI-TC-011',found[0]['detail'])

    def test_14_real_first_failure_descriptions_written_by_backend(self):
        self.assertIn('if not attempt_passed:', self.m)
        self.assertIn('print("    Description:", _issue_description)', self.m)
        self.assertIn('print("    Suggestion:", _issue_suggestion)', self.m)

    def test_15_do_not_touch_experiment_rubric_or_benchmark(self):
        self.assertNotIn('benchmark_results.json', self.m)
        self.assertIn('original_prompt=', self.m)
        self.assertIn('UAT_Initial.xlsx', self.a)
        self.assertIn('UAT_Final.xlsx', self.a)


if __name__ == '__main__':
    unittest.main(verbosity=2)
