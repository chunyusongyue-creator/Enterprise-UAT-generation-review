"""Run without Streamlit or CodeBuddy: python tests/test_workspace_persistence.py"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.uat_chat.workspace import save_workspace, restore_active_workspace, clear_active_workspace
from src.uat_chat.pipeline_job import launch_job, read_active_job, read_job_lines, clear_active_job
from src.uat_chat import memory
from src.uat_chat.actions import apply_pending, row_fingerprint


def make_run(root, run_id):
    d = root / 'data' / 'output' / 'runs' / run_id
    d.mkdir(parents=True)
    (d / 'experiment_config.json').write_text(json.dumps({'run_id': run_id, 'model': 'hy4-preview'}), encoding='utf-8')
    (d / 'UAT_Final.xlsx').write_bytes(b'Excel-dummy')
    return d


def make_state(d):
    return {
        'demo_mode': False, 'last_run_summary': {
            'pipeline_completed': True, 'run_id': d.name,
            'run_output_dir': str(d), 'final_excel_file': str(d / 'UAT_Final.xlsx'),
            'input_file': 'input.docx', 'requirement_ids': ['REQ-001'],
        },
        'last_run_status': 'success', 'review_uat_rows': [
            {'Test Case ID': 'AI-TC-001', 'Requirement ID': 'REQ-001',
             'Scenario': 'before change', '审核状态': '已确认'},
        ],
        'uat_generation_model': 'glm-5.3',
        'generator_prompt_version_selector': 'H3',
        'review_requirement_ids': ['REQ-001'],
    }


class TestRunWorkspace(unittest.TestCase):
    def test_reopen_and_edit_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            d1 = make_run(root, '20261103_000001')
            d2 = make_run(root, '20261103_000002')
            s1 = make_state(d1)
            memory.add_message(d1, 'user', '继续修改第5条')
            self.assertIsNotNone(save_workspace(root, s1))
            self.assertTrue((d1 / 'uat_chat' / 'workspace_state.json').exists())
            self.assertFalse((root / 'data' / 'output' / 'active_workspace.json').read_text().count('Scenario'))
            reopened = {}
            self.assertTrue(restore_active_workspace(root, reopened))
            self.assertEqual(reopened['review_uat_rows'][0]['Scenario'], 'before change')
            self.assertEqual(reopened['uat_generation_model'], 'glm-5.3')
            self.assertEqual(reopened['generator_prompt_version_selector'], 'H3')
            reopened['review_uat_rows'][0]['Scenario'] = 'edited in UI'
            save_workspace(root, reopened)
            after_edit = {}
            self.assertTrue(restore_active_workspace(root, after_edit))
            self.assertEqual(after_edit['review_uat_rows'][0]['Scenario'], 'edited in UI')
            after_edit['review_uat_rows'] = []  # All cases intentionally deleted
            save_workspace(root, after_edit)
            after_delete = {}
            self.assertTrue(restore_active_workspace(root, after_delete))
            self.assertEqual(after_delete['review_uat_rows'], [])
            self.assertTrue(after_delete['_uat_review_initialized'])
            self.assertEqual(memory.list_messages(d1)[0]['content'], '继续修改第5条')
            s2 = make_state(d2)
            s2['review_uat_rows'][0]['Test Case ID'] = 'AI-TC-999'
            save_workspace(root, s2)
            latest = {}
            self.assertTrue(restore_active_workspace(root, latest))
            self.assertEqual(latest['review_uat_rows'][0]['Test Case ID'], 'AI-TC-999')
            self.assertEqual(json.loads((d1/'uat_chat'/'workspace_state.json').read_text())['state']['review_uat_rows'], [])
            clear_active_workspace(root)
            no_auto_restore = {}
            self.assertFalse(restore_active_workspace(root, no_auto_restore))
            self.assertTrue((d1/'uat_chat'/'workspace_state.json').exists())
            self.assertTrue((d2/'uat_chat'/'workspace_state.json').exists())

    def test_add_after_all_cases_deleted(self):
        columns = {'case_id': 'Test Case ID', 'requirement_id': 'Requirement ID',
                   'scenario': 'Scenario', 'preconditions': 'Preconditions',
                   'test_data': 'Test Data', 'steps': 'Test Steps',
                   'expected': 'Expected Result', 'test_type': 'Test Type',
                   'priority': 'Priority', 'review_status': '审核状态'}
        pending = {'action': 'add', 'target_case_id': '', 'base_fingerprint': row_fingerprint([]),
                   'case': {'requirement_id': 'REQ-001', 'scenario': 'New scenario',
                            'preconditions': [], 'test_data': '{}', 'test_steps': ['Act'],
                            'expected_result': 'OK', 'test_type': 'Positive', 'priority': 'High'}}
        rows, case_id, _ = apply_pending(pending, [], columns, 'MANUAL-TC-001')
        self.assertEqual(rows[0]['Test Case ID'], 'MANUAL-TC-001')
        self.assertEqual(case_id, 'MANUAL-TC-001')

    def test_bad_manifest_must_not_bind_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = make_run(root, '20261103_000003')
            st = make_state(run)
            save_workspace(root, st)
            (run/'experiment_config.json').write_text('{"run_id": "WRONG"}')
            self.assertFalse(restore_active_workspace(root, {}))

    def test_background_job_detached_and_disk_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            command = [sys.executable, '-u', '-c', "import time;print('GENERATION RUNNING');time.sleep(.3);print('GENERATION DONE')"]
            proc = launch_job(root, command, dict(__import__('os').environ), input_name='req.docx')
            code = proc.wait(timeout=12)
            self.assertEqual(code, 0)
            job = read_active_job(root)
            self.assertIsNotNone(job)
            self.assertEqual(job['status'], 'completed')
            self.assertEqual(job['return_code'], 0)
            self.assertIn('GENERATION DONE', '\n'.join(read_job_lines(job)))
            clear_active_job(root)
            self.assertIsNone(read_active_job(root))


if __name__ == '__main__':
    unittest.main(verbosity=2)
