import hashlib
import unittest
import uuid
from pathlib import Path

from openpyxl import load_workbook

import test_chat_streamlit_callbacks as _chat_ui


class ExcelExportE2E(unittest.TestCase):
    def setUp(self):
        _chat_ui.RUN = Path('data/output/runs') / ('excel_export_probe_' + uuid.uuid4().hex[:8])
        self.base = _chat_ui.StreamlitChatCallbackTest('test_production_chat_save_and_undo')
        self.base.setUp()
        self.original_sha = hashlib.sha256(
            (self.base.manifest and (self.base_manifest_final())).read_bytes()).hexdigest()

    def base_manifest_final(self):
        return Path('data/output/runs') / self.base.manifest['run_id'] / 'UAT_Final.xlsx'

    def tearDown(self):
        self.base.tearDown()

    def _export_and_read(self, at):
        btn = [b for b in at.button if b.key and b.key.endswith('_export')]
        self.assertTrue(btn, 'export button missing')
        at = btn[0].click().run(timeout=120)
        self.assertEqual(at.exception, [])
        path = Path('data/output/runs') / self.base.manifest['run_id'] / 'UAT_Final_Regenerated.xlsx'
        self.assertTrue(path.is_file())
        return path

    def test_export_saved_and_undo(self):
        at = self.base._app()
        self.assertEqual(at.exception, [])
        # Save the reviewed proposal through the real UI.
        save = [b for b in at.button if b.key and (_chat_ui.RUN.name + '_save_') in b.key]
        self.assertEqual(len(save), 1)
        at = save[0].click().run(timeout=120)
        self.assertEqual(at.exception, [])
        # Export current saved workspace.
        path = self._export_and_read(at)
        wb = load_workbook(path, read_only=True, data_only=True)
        values = list(wb.active.values)
        headers = list(values[0])
        rows = [dict(zip(headers, x)) for x in values[1:]]
        wb.close()
        cid = self.base.cid
        saved = next(x for x in rows if x.get('Test Case ID') == cid)
        self.assertEqual(str(saved.get('Scenario')), self.base.case['scenario'])
        # Undo and export again; the restored original Case must be in the file.
        undo = [b for b in at.button if b.key and (_chat_ui.RUN.name + '_undo_') in b.key]
        self.assertEqual(len(undo), 1)
        at = undo[0].click().run(timeout=120)
        self.assertEqual(at.exception, [])
        path = self._export_and_read(at)
        wb = load_workbook(path, read_only=True, data_only=True)
        values = list(wb.active.values)
        headers = list(values[0])
        rows = [dict(zip(headers, x)) for x in values[1:]]
        wb.close()
        original = next(x for x in self.base.rows if x.get('Test Case ID') == cid)
        restored = next(x for x in rows if x.get('Test Case ID') == cid)
        self.assertEqual(str(restored.get('Scenario')), str(original.get('Scenario')))
        after = hashlib.sha256(self.base_manifest_final().read_bytes()).hexdigest()
        self.assertEqual(self.original_sha, after)


if __name__ == '__main__':
    unittest.main()
