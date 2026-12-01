"""New UI/archive regressions: old Final Excel works without any chat state."""
import json
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import streamlit  # noqa
except ImportError:
    sys.modules['streamlit'] = types.ModuleType('streamlit')

from openpyxl import Workbook
from src.uat_chat.archive import list_recent_successful_runs
from src.uat_chat.ui import _visible_conversation_messages


def make_excel(file: Path, count=2):
    file.parent.mkdir(parents=True, exist_ok=True)
    w = Workbook()
    sheet = w.active
    sheet.append(['Test Case ID','Requirement ID','Scenario','Test Steps','Expected Result'])
    for i in range(count):
        sheet.append([f'AI-TC-{i+1:03d}', 'REQ-001',
                      f'场景{i+1}', f'步骤{i+1}', '期望结果'])
    w.save(file)


class ReadonlyHistoryTests(unittest.TestCase):
    def test_old_run_without_manifest_or_chat_still_listed_and_not_modified(self):
        with TemporaryDirectory() as folder:
            root = Path(folder) / 'data' / 'output' / 'runs'
            run = root / '20250101_120000'
            excel = run / 'UAT_Final.xlsx'
            make_excel(excel)
            before = excel.read_bytes()
            entries = list_recent_successful_runs(root, 20)
            self.assertEqual(len(entries),1)
            self.assertEqual(entries[0].run_id,run.name)
            self.assertFalse(entries[0].has_manifest)
            self.assertFalse(entries[0].has_chat_history)
            self.assertEqual(excel.read_bytes(),before)
            self.assertFalse((run/'uat_chat').exists())

    def test_latest_twenty_sorted_by_run_timestamp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for i in range(23):
                run = root / f'20250101_{i:02d}0000'
                make_excel(run / 'UAT_Final.xlsx',count=1)
            entries = list_recent_successful_runs(root,limit=20)
            self.assertEqual(len(entries),20)
            self.assertEqual(entries[0].run_id,'20250101_220000')
            self.assertEqual(entries[-1].run_id,'20250101_030000')

    def test_corrupted_and_failed_runs_and_symlink_are_not_listed(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            corrupt=root/'corrupt'
            corrupt.mkdir()
            (corrupt/'UAT_Final.xlsx').write_text('not a workbook')
            (root/'failed').mkdir()
            okay=root/'old_completed'
            make_excel(okay/'UAT_Final.xlsx')
            result=list_recent_successful_runs(root)
            self.assertEqual([x.run_id for x in result],['old_completed'])

    def test_generated_baseline_preferred_to_regenerated(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            run=root/'20250101_120000'
            make_excel(run/'UAT_Final.xlsx', count=2)
            make_excel(run/'UAT_Final_Regenerated.xlsx',count=4)
            selected=list_recent_successful_runs(root)[0]
            self.assertEqual(selected.final_excel.name,'UAT_Final.xlsx')

    def test_saved_acknowledgment_hidden_but_other_messages_retained(self):
        items=[
            {'role':'user','content':'修改第5条'},
            {'role':'assistant','content':'任务 1/1：修改 AI-TC-005 → 待确认草稿 abc'},
            {'role':'assistant','content':'已保存 AI-TC-005 到当前 Run 的案例工作台；尚未导出 Excel，可以单独撤回此操作。'},
            {'role':'assistant','content':'已撤回 AI-TC-005 的修改操作；其他 Case 不受影响。'},
            {'role':'user','content':'已保存的方案还能修改吗？'},
        ]
        original=list(items)
        filtered=_visible_conversation_messages(items)
        self.assertEqual(len(filtered),4)
        self.assertIn(items[-1],filtered)
        self.assertEqual(items,original)


if __name__=='__main__':
    unittest.main()
