import hashlib
import json
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from src.generation.ai_test_case_generator_h2_DeepSeek import AITestCaseGeneratorH2DeepSeek
from src.uat_chat import memory
from src.uat_chat.actions import (apply_independent_proposal, make_pending,
                                  pending_for_persistent_proposal,
                                  undo_independent_proposal)
from src.uat_chat.assistant import generate_reply

RUN = Path('data/output/runs/ai_add_probe_100000')
AC = 'The transfer should succeed.'
COLS = {'case_id': 'Test Case ID', 'requirement_id': 'Requirement ID',
        'scenario': 'Scenario', 'preconditions': 'Preconditions',
        'test_data': 'Test Data', 'steps': 'Test Steps',
        'expected': 'Expected Result', 'test_type': 'Test Type',
        'priority': 'Priority', 'review_status': 'Review Status'}


class FakeGen:
    def __init__(self, **kw):
        self.system_prompt = kw.get('system_prompt') or ''
        self.calls = 0
    def generate_structured(self, prompt, schema):
        self.calls += 1
        return {'action': 'add', 'message': 'add', 'target_case_id': '',
                'case': {'requirement_id': 'REQ-001', 'scenario': 'new add',
                         'preconditions': [], 'test_data': '{}',
                         'test_steps': ['x'], 'expected_result': AC,
                         'test_type': 'Positive', 'priority': 'High'}}


class FakeReviewer:
    def __init__(self): self.calls = 0
    def generate_structured(self, prompt, schema):
        self.calls += 1
        return {'passed': True, 'uncovered_requirement_ids': [], 'issues': [],
                'case_semantics': [{'test_case_id': 'MANUAL-TC-002', 'review_status': 'CONFORMS'}],
                'summary': 'ok'}


class AIAddE2E(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(RUN, ignore_errors=True); RUN.mkdir(parents=True)
        sha = hashlib.sha256(AITestCaseGeneratorH2DeepSeek.SYSTEM_PROMPT.encode()).hexdigest()
        (RUN / 'experiment_config.json').write_text(json.dumps({
            'run_id': RUN.name, 'model': 'deepseek-v4.1-flash',
            'generator_prompt_version': 'H2', 'generator_prompt_sha256': sha,
            'llm_backend': 'direct_api', 'demo_mode': False,
            'generator_setting_sources': 'local'}), encoding='utf-8')
        req = {'requirements': [{'requirement_id': 'REQ-001', 'title': 'T',
                                 'description': AC, 'acceptance_criteria': [AC]}]}
        (RUN / 'Requirements_Base.json').write_text(json.dumps(req), encoding='utf-8')
        (RUN / 'Requirements_Enhanced.json').write_text(json.dumps(req), encoding='utf-8')
        self.rows = [{'Test Case ID': 'AI-TC-001', 'Requirement ID': 'REQ-001',
                      'Scenario': 'existing', 'Preconditions': 'p', 'Test Data': '{}',
                      'Test Steps': 'x', 'Expected Result': 'e',
                      'Test Type': 'Positive', 'Priority': 'High'}]
        memory.save_case_workspace(RUN, self.rows)

    def tearDown(self):
        shutil.rmtree(RUN, ignore_errors=True)

    def test_ai_new_add_review_to_save(self):
        gen, rev = FakeGen(), FakeReviewer()
        def factory(**kw):
            if kw.get('system_prompt') is not None:
                gen.system_prompt = kw['system_prompt']; return gen
            return rev
        with patch('src.llm.client_factory.create_llm_client', side_effect=factory):
            result, _ = generate_reply(run_dir=RUN, model='deepseek-v4.1-flash',
                                       version='H2', user_text='add a case',
                                       rows=self.rows, history=[], pending=None,
                                       task={'action': 'add', 'requirement_id': 'REQ-001'})
        self.assertEqual(gen.calls, 1)
        self.assertEqual(rev.calls, 1)
        review = result['_local_review']
        self.assertIn(review['decision'], ('LOCAL_REVIEW_PASSED', 'LOCAL_REVIEW_NEEDS_EVIDENCE'))
        self.assertTrue(review.get('review_execution_id'))
        pending = pending_for_persistent_proposal(make_pending(
            result, self.rows, COLS, ['REQ-001']))
        pid = memory.create_proposal(RUN, request_id='add', question='q', pending=pending)
        proposal = memory.get_proposal(RUN, pid)
        self.assertTrue(proposal['_review_trusted'])
        if review['decision'] == 'LOCAL_REVIEW_NEEDS_EVIDENCE':
            # Production safety contract: a draft whose Python Validator still
            # requires evidence cannot be ordinary-saved, even when the
            # semantic Reviewer returned CONFORMS.  This branch is expected for
            # the minimal Fake case (no source quote); it must remain blocked
            # rather than being silently accepted.
            with self.assertRaises(Exception):
                apply_independent_proposal(
                    proposal, self.rows, COLS, 'MANUAL-TC-001',
                    run_dir=RUN)
            self.assertEqual(rev.calls, 1)
            return
        rows, cid, saved = apply_independent_proposal(
            proposal, self.rows, COLS, 'MANUAL-TC-001', run_dir=RUN)
        self.assertEqual(cid, 'MANUAL-TC-002')
        self.assertEqual(len(rows), 2)
        memory.save_case_workspace(RUN, rows)
        memory.record_revision(RUN, cid, 'add', None, saved,
                               RUN / 'uat_chat' / 'case_workspace.json')
        memory.set_proposal_status(RUN, pid, expected='draft', status='saved',
                                   saved_case_id=cid, saved_row=saved)
        self.assertEqual(len(memory.load_case_workspace(RUN)), 2)
        undo, _ = undo_independent_proposal(memory.get_proposal(RUN, pid), rows, COLS,
                                            run_dir=RUN)
        memory.save_case_workspace(RUN, undo)
        memory.set_proposal_status(RUN, pid, expected='saved', status='reverted')
        self.assertEqual(len(memory.load_case_workspace(RUN)), 1)
        self.assertEqual(rev.calls, 1)  # Save/Undo made no new model call

    def test_unreviewed_ai_add_cannot_save(self):
        case = {'requirement_id': 'REQ-001', 'scenario': 'unreviewed',
                'preconditions': [], 'test_data': '{}', 'test_steps': ['x'],
                'expected_result': AC, 'test_type': 'Positive', 'priority': 'High'}
        pending = pending_for_persistent_proposal(make_pending(
            {'action': 'add', 'case': case, 'new_case_id': 'MANUAL-TC-002'},
            self.rows, COLS, ['REQ-001']))
        pid = memory.create_proposal(RUN, request_id='unreviewed', question='q',
                                     pending=pending)
        proposal = memory.get_proposal(RUN, pid)
        self.assertFalse(proposal['_review_trusted'])
        with self.assertRaises(Exception):
            apply_independent_proposal(proposal, self.rows, COLS, 'MANUAL-TC-002',
                                       run_dir=RUN)

    def test_duplicate_case_id_blocked(self):
        case = {'requirement_id': 'REQ-001', 'scenario': 'duplicate',
                'preconditions': [], 'test_data': '{}', 'test_steps': ['x'],
                'expected_result': AC, 'test_type': 'Positive', 'priority': 'High'}
        pending = pending_for_persistent_proposal(make_pending(
            {'action': 'add', 'case': case, 'new_case_id': 'AI-TC-001'},
            self.rows, COLS, ['REQ-001']))
        review = {'decision': 'LOCAL_REVIEW_PASSED', 'python_status': 'PYTHON_PASS',
                  'draft_sha256': __import__('src.uat_chat.local_review', fromlist=['draft_sha256']).draft_sha256(case),
                  'validator': {'counts': {'PASS': 1, 'FAIL': 0, 'NEEDS_EVIDENCE': 0}},
                  'reviewer': {'passed': True, 'issues': [],
                               'case_semantics': [{'test_case_id': 'AI-TC-001',
                                                   'review_status': 'CONFORMS'}],
                               'summary': 'ok'}}
        eid = memory.record_review_execution(RUN, review=review, action='add',
                                             target_case_id='AI-TC-001',
                                             requirement_id='REQ-001')
        review['review_execution_id'] = eid
        pending['_local_review'] = review
        pid = memory.create_proposal(RUN, request_id='dup', question='q',
                                     pending=pending)
        with self.assertRaises(Exception):
            apply_independent_proposal(memory.get_proposal(RUN, pid), self.rows,
                                       COLS, 'AI-TC-001', run_dir=RUN)


if __name__ == '__main__':
    unittest.main()
