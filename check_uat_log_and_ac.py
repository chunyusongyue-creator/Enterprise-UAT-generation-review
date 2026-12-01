"""Offline, read-only log/UI + BANK_V1 AC candidate checks.

Place at project root and run: python check_uat_log_and_ac.py
No model/Streamlit requests, and no writes to any Run/Excel/history folder.
"""
from __future__ import annotations
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / 'app.py'
VAL = ROOT / 'bank_uat' / 'validation.py'


class LogAndACTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = APP.read_text(encoding='utf-8-sig')
        cls.val = VAL.read_text(encoding='utf-8-sig')
        from bank_uat.validation import audit_case_evidence
        cls.audit = staticmethod(audit_case_evidence)

    def test_01_sources_parse(self):
        ast.parse(self.app, filename='app.py')
        ast.parse(self.val, filename='validation.py')

    def test_02_single_live_full_log(self):
        self.assertEqual(self.app.count('full_log_placeholder = st.empty()'), 1)
        self.assertNotIn('\n        log_placeholder = st.empty()', self.app)
        self.assertIn('📜 完整生成日志（模型、Prompt、各阶段及修复原因）', self.app)

    def test_03_no_live_compact_filter(self):
        self.assertNotIn('visible_logs = [', self.app)
        self.assertIn('"\\n".join(log_lines)', self.app)

    def test_04_live_scroll_height(self):
        # The log viewer was migrated from a disabled text_area to st.code;
        # it must still be the fixed-height, read-only scroll container.
        self.assertIn('full_log_placeholder.code(', self.app)
        self.assertIn("language='text', height=340", self.app)

    def test_05_saved_full_log_scroll_and_download(self):
        self.assertIn('📜 本次原始生成日志（完整）', self.app)
        self.assertIn('⬇️ 下载生成日志 TXT', self.app)
        self.assertIn("data=log_text.encode('utf-8')", self.app)

    def test_06_no_double_log_same_script_pass(self):
        self.assertIn('if summary_override is None and _uat_live_log_rendered_this_pass:', self.app)
        self.assertIn('_uat_live_log_rendered_this_pass = True', self.app)
        self.assertIn('_uat_live_log_rendered_this_pass = False', self.app)

    def test_07_model_prompt_fingerprint_kept(self):
        self.assertIn('Generator Prompt (Run record)', self.app)
        self.assertIn('[Pipeline Prompts]', self.app)
        self.assertIn('[Pipeline Files]', self.app)
        self.assertIn('_uat_current_selection_log_header(', self.app)

    def test_08_stage_spacing(self):
        self.assertIn('def _uat_format_stage_spaced_log(value):', self.app)
        self.assertIn('result.append(\'\')', self.app)
        self.assertIn('_uat_format_stage_spaced_log(_ui_render_log(', self.app)

    def test_09_reviewer_explanation_remains(self):
        self.assertIn('Reviewer FAIL 原因与 Rewrite / Delete 依据', self.app)
        self.assertIn('_uat_review_explanations_from_log(', self.app)
        self.assertIn('Reviewer 原始原因', self.app)

    def test_10_bank_raw_scroll(self):
        # The separate BANK_V1 raw-log panel was retired; its raw execution
        # evidence remains available through the Run evidence-audit JSON.
        self.assertIn('银行专项', self.app)
        self.assertIn('下载本 Run 的独立证据审计 JSON', self.app)

    def test_11_audit_cache_v5(self):
        self.assertIn('BANK_V1_EVIDENCE_AUDIT_V8', self.app)
        self.assertIn("base['schema_version'] = 'BANK_V1_EVIDENCE_AUDIT_V8'", self.val)

    def _sample(self, *, source=None, acs=None, quote=None):
        source = source or ('AC-02 Given the external provider confirms success, '
                            'then the transaction should be marked SUCCESSFUL.\n'
                            'AC-03 Given the provider rejects the transaction, '
                            'then it should be marked FAILED.')
        req = {'requirements': [{'requirement_id': 'REQ-001', 'source_text': source,
                                'acceptance_criteria': acs if acs is not None else [
                                    {'id': 'AC-02', 'text': 'Given the external provider confirms success, '
                                                         'then the transaction should be marked SUCCESSFUL.'},
                                    {'id': 'AC-03', 'text': 'Given the provider rejects the transaction, '
                                                         'then it should be marked FAILED.'}]}]}
        case = {'test_case_id': 'AI-TC-001', 'requirement_id': 'REQ-001',
                'scenario': 'External provider confirms success',
                'test_steps': 'Receive success from external provider',
                'expected_result': 'The transaction should be marked SUCCESSFUL.'}
        if quote is not None:
            case['evidence_quote'] = quote
        return req, {'test_cases': [case]}

    def test_12_posthoc_candidate_stays_pending(self):
        req, cases = self._sample()
        row = self.audit(req, cases)['case_results'][0]
        self.assertEqual(row['status'], 'NEEDS_EVIDENCE')
        self.assertEqual(row['evidence']['provenance'], 'POST_HOC_CANDIDATE')
        self.assertFalse(row['evidence']['evidence_quote'])

    def test_13_candidate_source_line(self):
        req, cases = self._sample()
        row = self.audit(req, cases)['case_results'][0]
        self.assertEqual(row['evidence']['source_line'], 1)
        self.assertIn('AC-02', row['evidence']['candidate_quote'])

    def test_14_explicit_structured_ac_is_candidate_only(self):
        req, cases = self._sample()
        row = self.audit(req, cases)['case_results'][0]
        self.assertEqual(row['candidate_acceptance_criterion_id'], 'AC-02')
        self.assertFalse(row['acceptance_criterion_id'])
        self.assertEqual(row['status'], 'NEEDS_EVIDENCE')

    def test_15_numbered_gwt_is_not_fabricated_ac(self):
        req, cases = self._sample(
            source='1. Given the external provider confirms success, '
                   'then the transaction should be marked SUCCESSFUL.', acs=[])
        row = self.audit(req, cases)['case_results'][0]
        self.assertFalse(row['candidate_acceptance_criterion_id'])
        self.assertFalse(row['acceptance_criterion_id'])
        self.assertEqual(row['status'], 'NEEDS_EVIDENCE')
        self.assertEqual(row['evidence']['source_line'], 1)

    def test_16_ambiguous_duplicate_ac_ids_no_guess(self):
        content = ('Given the external provider confirms success, '
                   'then the transaction should be marked SUCCESSFUL.')
        req, cases = self._sample(acs=[{'id': 'AC-02', 'text': content},
                                        {'id': 'AC-99', 'text': content}])
        row = self.audit(req, cases)['case_results'][0]
        self.assertFalse(row['candidate_acceptance_criterion_id'])
        self.assertEqual(row['status'], 'NEEDS_EVIDENCE')

    def test_17_wrong_requirement_id_does_not_pass(self):
        req, cases = self._sample()
        cases['test_cases'][0]['requirement_id'] = 'REQ-999'
        row = self.audit(req, cases)['case_results'][0]
        self.assertEqual(row['status'], 'FAIL')
        self.assertFalse(row['candidate_acceptance_criterion_id'])

    def test_18_invalid_supplied_quote_is_fail(self):
        req, cases = self._sample(quote='The bank must send $999 to a stranger.')
        row = self.audit(req, cases)['case_results'][0]
        self.assertEqual(row['status'], 'FAIL')

    def test_19_source_is_not_mutated(self):
        import copy
        req, cases = self._sample()
        old_req, old_cases = copy.deepcopy(req), copy.deepcopy(cases)
        self.audit(req, cases)
        self.assertEqual(req, old_req)
        self.assertEqual(cases, old_cases)

    def test_20_bank_evaluation_still_separate(self):
        self.assertIn('audit_case_evidence', self.app)
        self.assertIn('原始 UAT_Final.xlsx', self.app)
        self.assertNotIn('benchmark_results.json', self.val)


if __name__ == '__main__':
    print('Read-only checks: no AI/Streamlit started, no real Run or Excel files touched.')
    unittest.main(verbosity=2)
