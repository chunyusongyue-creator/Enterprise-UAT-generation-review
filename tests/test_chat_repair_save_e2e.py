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
from src.uat_chat.case_context import build_case_context
from src.uat_chat.local_review import draft_sha256

RUN_NAME = 'e2e_repair_save_100000'
ROOT = Path('data/output/runs') / RUN_NAME
AC = 'The transfer should succeed.'


class FakeGen:
    def __init__(self, **kw):
        self.system_prompt = kw.get('system_prompt') or ''
        self.calls = 0
        self.repair_prompt = ''
    def generate_structured(self, prompt, schema):
        self.calls += 1
        if 'BOUNDED SINGLE-CASE REPAIR' in self.system_prompt:
            self.repair_prompt = prompt
            expected = AC + ' Duplicate event is logged.'
        else:
            expected = AC
        return {'action': 'edit', 'message': 'ok', 'target_case_id': 'AI-TC-007',
                'case': {'requirement_id': 'REQ-001', 'scenario': 'transfer',
                         'preconditions': [], 'test_data': '{}',
                         'test_steps': ['receive duplicate'], 'expected_result': expected,
                         'test_type': 'Negative', 'priority': 'High'}}


class FakeReviewer:
    def __init__(self):
        self.calls = 0
    def generate_structured(self, prompt, schema):
        self.calls += 1
        status = 'DEVIATES' if self.calls == 1 else 'CONFORMS'
        issues = ([{'requirement_id': 'REQ-001', 'test_case_id': 'AI-TC-007',
                    'issue_type': 'Other', 'description': 'Expected Result missing duplicate event',
                    'suggestion': 'Add duplicate event assertion', 'recommended_action': 'manual_review'}]
                  if status == 'DEVIATES' else [])
        return {'passed': status == 'CONFORMS', 'uncovered_requirement_ids': [],
                'issues': issues,
                'case_semantics': [{'test_case_id': 'AI-TC-007', 'review_status': status}],
                'summary': status}


class RepairSaveE2E(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(ROOT, ignore_errors=True)
        ROOT.mkdir(parents=True)
        sha = hashlib.sha256(AITestCaseGeneratorH2DeepSeek.SYSTEM_PROMPT.encode()).hexdigest()
        (ROOT / 'experiment_config.json').write_text(json.dumps({
            'run_id': ROOT.name, 'model': 'deepseek-v4.1-flash',
            'generator_prompt_version': 'H2', 'generator_prompt_sha256': sha,
            'llm_backend': 'direct_api', 'demo_mode': False,
            'generator_setting_sources': 'local'}), encoding='utf-8')
        req = {'requirements': [{'requirement_id': 'REQ-001', 'title': 'T',
                                 'description': AC, 'acceptance_criteria': [AC]}]}
        (ROOT / 'Requirements_Base.json').write_text(json.dumps(req), encoding='utf-8')
        (ROOT / 'Requirements_Enhanced.json').write_text(json.dumps(req), encoding='utf-8')
        (ROOT / 'bank_v1').mkdir()
        (ROOT / 'bank_v1' / 'ac_ref.json').write_text(json.dumps({
            'cases': {'AI-TC-007': {'requirement_id': 'REQ-001', 'ac_ref': '第1条'}}}),
            encoding='utf-8')
        self.rows = [{'Test Case ID': 'AI-TC-007', 'Requirement ID': 'REQ-001',
                      'Scenario': 'old', 'Preconditions': 'p', 'Test Data': '{}',
                      'Test Steps': 'x', 'Expected Result': 'old',
                      'Test Type': 'Positive', 'Priority': 'High'}]
        memory.save_case_workspace(ROOT, self.rows)
        self.columns = {'case_id': 'Test Case ID', 'requirement_id': 'Requirement ID',
                        'scenario': 'Scenario', 'preconditions': 'Preconditions',
                        'test_data': 'Test Data', 'steps': 'Test Steps',
                        'expected': 'Expected Result', 'test_type': 'Test Type',
                        'priority': 'Priority', 'review_status': 'Review Status'}

    def tearDown(self):
        shutil.rmtree(ROOT, ignore_errors=True)

    def test_reviewer_repair_v2_to_workspace_save(self):
        gen, rev = FakeGen(), FakeReviewer()
        def factory(**kw):
            if kw.get('system_prompt') is not None:
                client = gen
                client.system_prompt = kw['system_prompt']
                return client
            return rev
        with patch('src.llm.client_factory.create_llm_client', side_effect=factory):
            result, _ = generate_reply(
                run_dir=ROOT, model='deepseek-v4.1-flash', version='H2',
                user_text='regenerate AI-TC-007', rows=self.rows, history=[], pending=None,
                task={'action': 'edit', 'target_case_id': 'AI-TC-007', 'requirement_id': ''})
        review = result['_local_review']
        self.assertEqual(gen.calls, 2)
        self.assertEqual(rev.calls, 2)
        self.assertIn('Expected Result missing duplicate event', gen.repair_prompt)
        self.assertEqual(review['decision'], 'LOCAL_REVIEW_NEEDS_EVIDENCE')
        self.assertTrue(review.get('review_execution_id'))
        self.assertNotEqual(result['_repair']['v1_sha256'], result['_repair']['v2_sha256'])
        pending = pending_for_persistent_proposal(make_pending(
            result, self.rows, self.columns, ['REQ-001']))
        pid = memory.create_proposal(ROOT, request_id='e2e', question='q', pending=pending)
        proposal = memory.get_proposal(ROOT, pid)
        self.assertTrue(proposal['_review_trusted'])
        # New audit contract: NEEDS_EVIDENCE is not a PASS and cannot be saved.
        with self.assertRaises(ValueError):
            apply_independent_proposal(
                proposal, self.rows, self.columns, 'MANUAL-TC-001', run_dir=ROOT)
        self.assertEqual(memory.get_proposal(ROOT, pid)['status'], 'draft')
        self.assertEqual(memory.load_case_workspace(ROOT)[0]['Expected Result'], 'old')


if __name__ == '__main__':
    unittest.main()
