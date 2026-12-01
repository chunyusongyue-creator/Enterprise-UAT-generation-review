import hashlib
import unittest
import uuid
from pathlib import Path

from openpyxl import load_workbook

import test_chat_streamlit_callbacks as _chat_ui


class ExcelFinalE2E(unittest.TestCase):
    def setUp(self):
        _chat_ui.RUN = Path('data/output/runs') / ('excel_final_probe_' + uuid.uuid4().hex[:8])
        self.base = _chat_ui.StreamlitChatCallbackTest('test_production_chat_save_and_undo')
        self.base.setUp()
        self.root = Path('data/output/runs') / self.base.manifest['run_id']
        self.final = self.root / 'UAT_Final.xlsx'
        self.original_sha = hashlib.sha256(self.final.read_bytes()).hexdigest()

    def tearDown(self):
        self.base.tearDown()

    def _export(self, at):
        btn = [b for b in at.button if b.key and b.key.endswith('_export')]
        self.assertTrue(btn)
        at = btn[0].click().run(timeout=120)
        self.assertEqual(at.exception, [])
        self.assertEqual(list(at.error), [])
        path = self.root / 'UAT_Final_Regenerated.xlsx'
        self.assertTrue(path.is_file())
        return at, path

    def _case(self, path):
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            values = list(wb.active.values)
            headers = list(values[0])
            rows = [dict(zip(headers, x)) for x in values[1:]]
            return next(x for x in rows if x.get('Test Case ID') == self.base.cid)
        finally:
            wb.close()

    def test_pending_draft_excluded_and_saved_included(self):
        at = self.base._app()
        self.assertEqual(at.exception, [])
        at, path = self._export(at)
        before = self._case(path)
        original = next(x for x in self.base.rows if x.get('Test Case ID') == self.base.cid)
        self.assertEqual(str(before.get('Scenario')), str(original.get('Scenario')))
        self.assertTrue(any('下载上次导出的 Excel' in b.label for b in at.download_button))
        save = [b for b in at.button if b.key and (_chat_ui.RUN.name + '_save_') in b.key]
        self.assertEqual(len(save), 1)
        at = save[0].click().run(timeout=120)
        self.assertEqual(at.exception, [])
        at, path = self._export(at)
        after = self._case(path)
        self.assertEqual(str(after.get('Scenario')), self.base.case['scenario'])
        self.assertEqual(hashlib.sha256(self.final.read_bytes()).hexdigest(), self.original_sha)

    def test_export_stale_after_save_then_reexport(self):
        at = self.base._app()
        self.assertEqual(at.exception, [])
        at, _ = self._export(at)
        save = [b for b in at.button if b.key and (_chat_ui.RUN.name + '_save_') in b.key]
        at = save[0].click().run(timeout=120)
        self.assertEqual(at.exception, [])
        warnings = [str(x.value) for x in at.warning]
        self.assertTrue(any('上次导出的 Excel 可能早于' in x or 'older' in x.lower() for x in warnings), warnings)
        at, path = self._export(at)
        after = self._case(path)
        self.assertEqual(str(after.get('Scenario')), self.base.case['scenario'])
        warnings2 = [str(x.value) for x in at.warning]
        self.assertFalse(any('上次导出的 Excel 可能早于' in x or 'older' in x.lower() for x in warnings2), warnings2)


if __name__ == '__main__':
    unittest.main()
