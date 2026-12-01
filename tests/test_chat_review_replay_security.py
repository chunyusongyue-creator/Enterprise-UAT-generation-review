import json
import shutil
import unittest
import uuid
from pathlib import Path

from src.uat_chat import memory
from src.uat_chat.actions import (apply_independent_proposal, make_pending,
                                  pending_for_persistent_proposal)
from src.uat_chat.local_review import draft_sha256

BASE = Path('data/output/runs')
RUNS = {'A': 'replay_a_100000', 'B': 'replay_b_100000'}
COLS = {'case_id': 'Test Case ID', 'requirement_id': 'Requirement ID',
        'scenario': 'Scenario', 'preconditions': 'Preconditions',
        'test_data': 'Test Data', 'steps': 'Test Steps',
        'expected': 'Expected Result', 'test_type': 'Test Type',
        'priority': 'Priority', 'review_status': 'Review Status'}


def rows():
    return [{'Test Case ID': f'AI-TC-{i:03d}', 'Requirement ID': 'REQ-001',
             'Scenario': 'old', 'Preconditions': 'p', 'Test Data': '{}',
             'Test Steps': 'x', 'Expected Result': 'old',
             'Test Type': 'Positive', 'Priority': 'High'} for i in range(1, 13)]


def make_run(name):
    root = BASE / name
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    (root / 'experiment_config.json').write_text(json.dumps({
        'run_id': name, 'model': 'deepseek-v4.1-flash',
        'generator_prompt_version': 'H2', 'generator_prompt_sha256': 'x',
        'llm_backend': 'direct_api', 'demo_mode': False}), encoding='utf-8')
    memory.save_case_workspace(root, rows())
    return root


def review(case, cid, decision='LOCAL_REVIEW_PASSED'):
    return {'decision': decision,
            'python_status': 'PYTHON_PASS' if decision == 'LOCAL_REVIEW_PASSED' else 'PYTHON_NEEDS_EVIDENCE',
            'draft_sha256': draft_sha256(case),
            'validator': {'counts': {'PASS': 1, 'FAIL': 0, 'NEEDS_EVIDENCE': 0}},
            'reviewer': {'passed': decision == 'LOCAL_REVIEW_PASSED',
                         'case_semantics': [{'test_case_id': cid, 'review_status':
                                             'CONFORMS' if decision == 'LOCAL_REVIEW_PASSED' else 'DEVIATES'}],
                         'issues': [] if decision == 'LOCAL_REVIEW_PASSED' else [{'requirement_id':'REQ-001','test_case_id':cid,'issue_type':'Other','description':'needs review','recommended_action':'manual_review'}],
                         'summary': 'ok' if decision == 'LOCAL_REVIEW_PASSED' else 'deviates'}}


def pending_for(cid, case):
    return pending_for_persistent_proposal(make_pending(
        {'action': 'edit', 'target_case_id': cid, 'case': case}, rows(), COLS, ['REQ-001']))


class ReplaySecurity(unittest.TestCase):
    def setUp(self):
        suffix = uuid.uuid4().hex[:8]
        self.runs = {'A': make_run(f'replay_a_{suffix}'),
                     'B': make_run(f'replay_b_{suffix}')}

    def tearDown(self):
        for root in self.runs.values():
            shutil.rmtree(root, ignore_errors=True)

    def _proposal(self, root, cid='AI-TC-007', decision='LOCAL_REVIEW_PASSED'):
        case = {'requirement_id': 'REQ-001', 'scenario': 'new', 'preconditions': [],
                'test_data': '{}', 'test_steps': ['x'], 'expected_result': 'e',
                'test_type': 'Positive', 'priority': 'High'}
        pending = pending_for(cid, case)
        rv = review(case, cid, decision)
        eid = memory.record_review_execution(root, review=rv, action='edit',
                                              target_case_id=cid, requirement_id='REQ-001')
        rv['review_execution_id'] = eid
        pending['_local_review'] = rv
        return memory.create_proposal(root, request_id=cid, question='q', pending=pending), case

    def test_cross_run_review_replay_rejected(self):
        pa, _ = self._proposal(self.runs['A'])
        before_a = memory.load_case_workspace(self.runs['A'])
        before_b = memory.load_case_workspace(self.runs['B'])
        with self.assertRaises(KeyError):
            memory.get_proposal(self.runs['B'], pa)
        with self.assertRaises(Exception):
            apply_independent_proposal(memory.get_proposal(self.runs['A'], pa),
                                       before_b, COLS, 'MANUAL-TC-001', run_dir=self.runs['B'])
        self.assertEqual(before_a, memory.load_case_workspace(self.runs['A']))
        self.assertEqual(before_b, memory.load_case_workspace(self.runs['B']))

    def test_cross_case_review_replay_rejected(self):
        pa, case = self._proposal(self.runs['A'], 'AI-TC-007')
        rv = memory.get_proposal(self.runs['A'], pa)['_local_review']
        pending = pending_for('AI-TC-012', case)
        pending['_local_review'] = rv
        with self.assertRaises(Exception):
            memory.create_proposal(self.runs['A'], request_id='bad', question='q', pending=pending)

    def test_cross_proposal_review_replay_rejected(self):
        pa, case = self._proposal(self.runs['A'], 'AI-TC-007')
        rv = memory.get_proposal(self.runs['A'], pa)['_local_review']
        pending = pending_for('AI-TC-007', case)
        pending['_local_review'] = rv
        with self.assertRaises(Exception):
            memory.create_proposal(self.runs['A'], request_id='bad2', question='q', pending=pending)

    def test_old_draft_sha_replay_rejected(self):
        pa, case = self._proposal(self.runs['A'], 'AI-TC-007')
        before = memory.load_case_workspace(self.runs['A'])
        import sqlite3
        db = self.runs['A'] / 'uat_chat' / 'chat_history.db'
        changed = dict(case); changed['expected_result'] = 'changed after review'
        with sqlite3.connect(db) as c:
            c.execute('UPDATE proposals SET case_json=? WHERE id=?',
                      (json.dumps(changed, ensure_ascii=False), pa))
        with self.assertRaises(Exception):
            apply_independent_proposal(memory.get_proposal(self.runs['A'], pa), before,
                                       COLS, 'MANUAL-TC-001', run_dir=self.runs['A'])
        self.assertEqual(before, memory.load_case_workspace(self.runs['A']))

    def test_review_decision_escalation_blocked(self):
        pa, case = self._proposal(self.runs['A'], 'AI-TC-007', 'LOCAL_REVIEW_NEEDS_EVIDENCE')
        p = memory.get_proposal(self.runs['A'], pa)
        forged = dict(p)
        forged['_review_trusted'] = True
        forged['_local_review'] = dict(p['_local_review'])
        forged['_local_review']['decision'] = 'LOCAL_REVIEW_PASSED'
        forged['_local_review']['reviewer'] = {'passed': True, 'case_semantics': [{'test_case_id': 'AI-TC-007', 'review_status': 'CONFORMS'}], 'issues': [], 'summary': 'ok'}
        # Production fetches the server Proposal, so the forged display cannot escalate.
        apply_independent_proposal(forged, memory.load_case_workspace(self.runs['A']),
                                   COLS, 'MANUAL-TC-001', run_dir=self.runs['A'])
        stored = memory.get_proposal(self.runs['A'], pa)
        self.assertEqual(stored['_local_review']['decision'], 'LOCAL_REVIEW_NEEDS_EVIDENCE')
        self.assertFalse(stored['_local_review'].get('official_pass', False))

    def test_reverted_proposal_replay_rejected(self):
        pa, case = self._proposal(self.runs['A'], 'AI-TC-007')
        p = memory.get_proposal(self.runs['A'], pa)
        apply_independent_proposal(p, memory.load_case_workspace(self.runs['A']),
                                   COLS, 'MANUAL-TC-001', run_dir=self.runs['A'])
        memory.set_proposal_status(self.runs['A'], pa, expected='draft', status='saved')
        memory.set_proposal_status(self.runs['A'], pa, expected='saved', status='reverted')
        with self.assertRaises(Exception):
            apply_independent_proposal(memory.get_proposal(self.runs['A'], pa),
                                       memory.load_case_workspace(self.runs['A']),
                                       COLS, 'MANUAL-TC-002', run_dir=self.runs['A'])


if __name__ == '__main__':
    unittest.main()
