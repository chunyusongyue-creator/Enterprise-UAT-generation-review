import json
import shutil
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest
from openpyxl import load_workbook

from src.uat_chat import memory
from src.uat_chat.actions import make_pending, pending_for_persistent_proposal
from src.uat_chat.case_context import build_case_context
from src.uat_chat.local_review import draft_sha256

SOURCE = Path('data/output/runs/20261121_011654')
RUN = Path('data/output/runs/streamlit_callback_probe')
COLS = {'case_id': 'Test Case ID', 'requirement_id': 'Requirement ID',
        'scenario': 'Scenario', 'preconditions': 'Preconditions',
        'test_data': 'Test Data', 'steps': 'Test Steps',
        'expected': 'Expected Result', 'test_type': 'Test Type',
        'priority': 'Priority', 'review_status': 'Review Status'}


@unittest.skipUnless(SOURCE.is_dir(), "Historical Run 20261121_011654 is not distributed")
class StreamlitChatCallbackTest(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(RUN, ignore_errors=True)
        shutil.copytree(SOURCE, RUN)
        shutil.rmtree(RUN / 'uat_chat', ignore_errors=True)
        cfg = json.loads((RUN / 'experiment_config.json').read_text(encoding='utf-8'))
        cfg['run_id'] = RUN.name
        (RUN / 'experiment_config.json').write_text(json.dumps(cfg), encoding='utf-8')
        values = list(load_workbook(RUN / 'UAT_Final.xlsx', read_only=True,
                                    data_only=True).active.values)
        self.rows = [dict(zip(list(values[0]), r)) for r in values[1:]]
        memory.save_case_workspace(RUN, self.rows)
        row = next(x for x in self.rows if x.get('Test Case ID') == 'AI-TC-007')
        self.cid = 'AI-TC-007'
        self.case = {'requirement_id': row['Requirement ID'],
                     'scenario': 'UI callback edited scenario',
                     'preconditions': [], 'test_data': '{}',
                     'test_steps': ['x'],
                     'expected_result': str(row['Expected Result']),
                     'test_type': 'Positive', 'priority': 'High'}
        pending = pending_for_persistent_proposal(make_pending(
            {'action': 'edit', 'target_case_id': self.cid, 'case': self.case},
            self.rows, COLS, [x['Requirement ID'] for x in self.rows
                              if x.get('Requirement ID')]))
        review = {'decision': 'LOCAL_REVIEW_PASSED', 'python_status': 'PYTHON_PASS',
                  'draft_sha256': draft_sha256(self.case),
                  'validator': {'counts': {'PASS': 1, 'FAIL': 0, 'NEEDS_EVIDENCE': 0}},
                  'reviewer': {'passed': True, 'issues': [],
                               'case_semantics': [{'test_case_id': self.cid,
                                                   'review_status': 'CONFORMS'}],
                               'summary': 'ok'}}
        eid = memory.record_review_execution(
            RUN, review=review, action='edit', target_case_id=self.cid,
            requirement_id=row['Requirement ID'])
        review['review_execution_id'] = eid
        pending['_local_review'] = review
        self.pid = memory.create_proposal(RUN, request_id='ui', question='q',
                                           pending=pending)
        self.manifest = cfg

    def tearDown(self):
        shutil.rmtree(RUN, ignore_errors=True)

    def _app(self):
        at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py'))
        at.run(timeout=120)
        summary = dict(at.session_state['last_run_summary'] or {})
        summary.update({'run_id': RUN.name, 'run_output_dir': str(RUN),
                        'final_excel_file': str(RUN / 'UAT_Final.xlsx'),
                        'initial_excel_file': str(RUN / 'UAT_Initial.xlsx'),
                        'pipeline_completed': True,
                        'input_file': 'AI_UAT_10_Complex_Requirements.docx',
                        'requirement_count': len({x['Requirement ID'] for x in self.rows
                                                 if x.get('Requirement ID')}),
                        'initial_test_case_count': len(self.rows),
                        'final_test_case_count': len(self.rows),
                        'final_coverage_rate': 100.0,
                        'initial_coverage_rate': 100.0,
                        'review_attempts': 1,
                        'deleted_count': 0,
                        'document_parsed': True,
                        'generator_completed': True,
                        'python_quality_completed': True,
                        'reviewer_completed': True,
                        'coverage_completed': True,
                        'traceability_completed': True,
                        'initial_excel_completed': True,
                        'final_excel_completed': True,
                        'python_quality_pass': len(self.rows),
                        'python_quality_fail': 0,
                        'reviewer_status': 'PASS',
                        'repair_count': 0,
                        'semantic_issue_count': 0,
                        'requirement_ids': [x['Requirement ID'] for x in self.rows
                                            if x.get('Requirement ID')]})
        at.session_state['last_run_summary'] = summary
        at.session_state['review_uat_rows'] = self.rows
        at.session_state['review_requirement_ids'] = summary['requirement_ids']
        at.session_state['last_run_status'] = 'success'
        at.session_state['demo_mode'] = False
        at.session_state['generator_prompt_version_selector'] = 'H0'
        at.run(timeout=120)
        return at

    def test_production_chat_save_and_undo(self):
        at = self._app()
        self.assertEqual(at.exception, [])
        save = [b for b in at.button if b.key and 'streamlit_callback_probe_save_' in b.key]
        self.assertEqual(len(save), 1)
        at = save[0].click().run(timeout=120)
        self.assertEqual(at.exception, [])
        proposal = memory.get_proposal(RUN, self.pid)
        self.assertEqual(proposal['status'], 'saved')
        workspace = memory.load_case_workspace(RUN)
        saved = next(x for x in workspace if x.get('Test Case ID') == self.cid)
        self.assertEqual(saved['Scenario'], self.case['scenario'])
        ctx = build_case_context(run_dir=RUN, manifest=self.manifest, case_id=self.cid,
                                 workspace_rows=workspace, user_text='next', history=[],
                                 model=self.manifest['model'],
                                 version=self.manifest['generator_prompt_version'])
        self.assertEqual(len(ctx['accepted_revision_history']), 1)
        undo = [b for b in at.button if b.key and 'streamlit_callback_probe_undo_' in b.key]
        self.assertEqual(len(undo), 1)
        at = undo[0].click().run(timeout=120)
        self.assertEqual(at.exception, [])
        self.assertEqual(memory.get_proposal(RUN, self.pid)['status'], 'reverted')
        restored = next(x for x in memory.load_case_workspace(RUN)
                        if x.get('Test Case ID') == self.cid)
        self.assertNotEqual(restored['Scenario'], self.case['scenario'])
        ctx2 = build_case_context(run_dir=RUN, manifest=self.manifest, case_id=self.cid,
                                  workspace_rows=memory.load_case_workspace(RUN),
                                  user_text='next', history=[],
                                  model=self.manifest['model'],
                                  version=self.manifest['generator_prompt_version'])
        self.assertEqual(len(ctx2['accepted_revision_history']), 0)


if __name__ == '__main__':
    unittest.main()
