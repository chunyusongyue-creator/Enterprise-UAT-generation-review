"""Tests original pipeline history: immutable, per-run, no AI/no chat writes."""
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.uat_chat.generation_archive import (
    capture_original_generation, read_original_generation,
    read_legacy_generation_log,
)


def setup_run(root, run_id):
    folder = root / 'data' / 'output' / 'runs' / run_id
    folder.mkdir(parents=True)
    workbook = Workbook()
    workbook.active.append(['Test Case ID', 'Requirement ID', 'Scenario'])
    workbook.active.append(['AI-TC-001', 'REQ-001', 'Original'])
    workbook.save(folder / 'UAT_Final.xlsx')
    summary = {
        'pipeline_completed': True,
        'run_id': run_id,
        'run_output_dir': str(folder),
        'final_excel_file': str(folder / 'UAT_Final.xlsx'),
        'initial_test_case_count': 1,
        'final_test_case_count': 1,
        'requirement_count': 1,
        'final_coverage_rate': 100.0,
    }
    return folder, summary


class GenerationHistoryTests(unittest.TestCase):
    def test_capture_and_restore_full_log(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            run, summary = setup_run(root, '20261104_023000')
            logs = [f'log line {i}' for i in range(500)]
            self.assertTrue(capture_original_generation(root, summary, logs))
            restored = read_original_generation(root, run)
            self.assertEqual(restored['log_lines'], logs)
            self.assertEqual(restored['summary']['final_coverage_rate'], 100)
            self.assertTrue(restored['full_log'])
            self.assertFalse((run / 'uat_chat' / 'chat_history.db').exists())

    def test_later_edits_never_overwrite_original(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            run, summary = setup_run(root, '20261104_023001')
            self.assertTrue(capture_original_generation(root, summary, ['original']))
            later = dict(summary, final_test_case_count=99)
            self.assertFalse(capture_original_generation(root, later, ['modified']))
            restored = read_original_generation(root, run)
            self.assertEqual(restored['summary']['final_test_case_count'], 1)
            self.assertEqual(restored['log_lines'], ['original'])

    def test_other_run_summary_path_rejected(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            run_a, a = setup_run(root, '20261104_023002')
            run_b, b = setup_run(root, '20261104_023003')
            mismatched = dict(a, final_excel_file=b['final_excel_file'])
            self.assertFalse(capture_original_generation(root, mismatched, ['wrong']))
            mismatched = dict(a, run_id=run_b.name)
            self.assertFalse(capture_original_generation(root, mismatched, ['wrong']))
            self.assertIsNone(read_original_generation(root, run_a))
            self.assertIsNone(read_original_generation(root, run_b))

    def test_previous_run_logs_not_used_as_current(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            run_a, a = setup_run(root, '20261104_023004')
            run_b, b = setup_run(root, '20261104_023005')
            self.assertTrue(capture_original_generation(root, a, ['ONLY-A']))
            self.assertTrue(capture_original_generation(root, b, ['ONLY-B']))
            self.assertEqual(read_original_generation(root, run_a)['log_lines'], ['ONLY-A'])
            self.assertEqual(read_original_generation(root, run_b)['log_lines'], ['ONLY-B'])
            self.assertIsNone(read_legacy_generation_log(root, run_b))

    def test_legacy_log_without_chat_manifest(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            run, _ = setup_run(root, '20261016_064428改为复杂requirement')
            (run / 'pipeline.log').write_text('Real old log\nCase generated\n', encoding='utf-8')
            found = read_legacy_generation_log(root, run)
            self.assertEqual(found['log_lines'], ['Real old log', 'Case generated'])
            self.assertIsNone(read_original_generation(root, run))
            self.assertFalse((run / 'uat_chat').exists())

    def test_missing_old_log_is_not_invented(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            run, _ = setup_run(root, '20261016_064429')
            self.assertIsNone(read_legacy_generation_log(root, run))
            self.assertIsNone(read_original_generation(root, run))

    def test_invalid_manifest_does_not_leak_other_run(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            run, summary = setup_run(root, '20261104_023006')
            capture_original_generation(root, summary, ['original'])
            filename = run / 'generation_history' / 'completion_summary.json'
            manifest = json.loads(filename.read_text(encoding='utf-8'))
            manifest['run_id'] = 'SOME_OTHER_RUN'
            filename.write_text(json.dumps(manifest), encoding='utf-8')
            self.assertIsNone(read_original_generation(root, run))

    def test_reconstructed_or_history_summary_cannot_be_archived(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            run, summary = setup_run(root, '20261104_023007')
            self.assertFalse(capture_original_generation(root,
                dict(summary, _uat_history_reconstructed=True), ['made-up']))
            self.assertFalse(capture_original_generation(root,
                dict(summary, _uat_history_selection=True), ['history']))
            self.assertFalse((run / 'generation_history').exists())


if __name__ == '__main__':
    unittest.main()
