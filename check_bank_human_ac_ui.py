# -*- coding: utf-8 -*-
"""独立 BANK_V1 人工 AC 确认 + 局部刷新回归。仅使用临时虚拟 Run。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import ast
import hashlib
import json
import os
import re
import unittest
from datetime import datetime
import time

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app.py"


def source_tree():
    return ast.parse(APP.read_text(encoding="utf-8-sig"))


def isolated_functions(names):
    """Test actual helper code while injecting temporary, NOT production, Run paths."""
    tree = source_tree()
    nodes = [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name in names]
    assert len(nodes) == len(names), "缺少新的人工审核 helper。"
    stripped = [ast.FunctionDef(name=n.name, args=n.args, body=n.body,
                                decorator_list=[], returns=n.returns, type_comment=n.type_comment)
                for n in nodes]
    ast.fix_missing_locations(tree := ast.Module(body=stripped, type_ignores=[]))
    return compile(tree, str(APP), "exec")


class HumanReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = APP.read_text(encoding="utf-8-sig")
        cls.tree = source_tree()

    def setUp(self):
        self.temp = TemporaryDirectory(prefix="uat_human_ac_temp_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runs = self.root / "runs"
        self.runs.mkdir()
        self.run1 = self.create_run("20261107_010001")
        self.run2 = self.create_run("20261107_010002")
        self.case = {
            "case_id": "AI-TC-001", "requirement_id": "REQ-001",
            "candidate_acceptance_criteria": [
                {"label": "原文列表第 2 条", "source_path": "requirements[0].acceptance_criteria[1]",
                 "text": "2. Given successful confirmation, mark transaction SUCCESSFUL.",
                 "match_type": "POST_HOC_QUOTE_CANDIDATE"}
            ],
        }
        self.reports = {str(self.run1): {"case_results": [self.case]},
                        str(self.run2): {"case_results": [self.case]}}
        class DummyST:
            session_state = {"last_run_status": "success",
                             "last_run_summary": {"run_id": "20261107_010001"}}
        self.st = DummyST()
        self.job = None
        self.ns = {"Path": Path, "hashlib": hashlib, "json": json, "os": os,
                   "re": re, "datetime": datetime, "time": time, "st": self.st,
                   "PROJECT_ROOT": self.root,
                   "_uat_bank_verified_folder": self.verified,
                   "_uat_read_active_job": lambda _: self.job,
                   "_uat_bank_load_or_build_audit": lambda folder, stage: self.reports[str(folder)],
                   "_uat_bank_human_review_paths": None}
        names = ["_uat_bank_human_review_paths", "_uat_bank_read_human_review",
                 "_uat_bank_human_candidate_key", "_uat_bank_load_requirement_index",
                 "_uat_bank_write_human_decision"]
        exec(isolated_functions(names), self.ns)
        self.write = self.ns["_uat_bank_write_human_decision"]
        self.read = self.ns["_uat_bank_read_human_review"]
        self.source_hashes = self.hash_input(self.run1)

    def create_run(self, name):
        folder = self.runs / name
        (folder / "bank_v1").mkdir(parents=True)
        (folder / "Requirements_Base.json").write_text('{"requirements": []}', encoding="utf-8")
        (folder / "UAT_Final.xlsx").write_bytes(b"INDEPENDENT ORIGINAL TEST EXCEL")
        return folder

    def verified(self, run_id):
        folder = self.runs / str(run_id)
        return folder if folder.is_dir() and folder.name == str(run_id) else None

    @staticmethod
    def hash_input(folder):
        return tuple(hashlib.sha256((folder / name).read_bytes()).hexdigest()
                     for name in ("Requirements_Base.json", "UAT_Final.xlsx"))

    def test_01_python_syntax(self):
        self.assertIsInstance(self.tree, ast.Module)

    def test_02_audit_uses_fragment_wrapper(self):
        funcs = {f.name: f for f in self.tree.body if isinstance(f, ast.FunctionDef)}
        self.assertIn("_uat_bank_evidence_active_fragment", funcs)
        self.assertTrue(any(isinstance(d, ast.Attribute) and d.attr == "fragment"
                            for d in funcs["_uat_bank_evidence_active_fragment"].decorator_list))

    def test_03_bank_v1_panel_no_longer_rendered(self):
        """The duplicated BANK_V1 evidence panel is intentionally not rendered."""
        self.assertNotIn('_uat_bank_evidence_active_fragment(_view_summary.get("run_id"))',
                         self.source)
        self.assertNotIn('BANK_V1 · 银行专项检查', self.source)

    def test_04_history_does_not_render_bank_panel(self):
        self.assertNotIn('_uat_bank_show_evidence_audit(record.run_id, small=True)', self.source)
        # The writer/reader remain for compatibility and are still tested below.
        self.assertIn('editable = (not small', self.source)

    def test_05_full_table_inside_expander(self):
        self.assertIn('查看全部案例 AC 映射明细（完整表格）', self.source)
        self.assertIn('查看所有场景、原文及详细证据', self.source)
        self.assertIn('_uat_ui_wrapped_readonly_table(plan_rows', self.source)
        self.assertIn('height=min(380', self.source)

    def test_06_selected_case_review_removed(self):
        """The per-case AC panel moved out; only the all-case table remains."""
        seg = self.source[self.source.index('def _uat_bank_show_evidence_audit('):
                          self.source.index('@st.fragment\ndef _uat_bank_evidence_active_fragment')]
        self.assertNotIn('selected = st.selectbox(', seg)
        self.assertIn("with st.expander('📋 查看全部案例", seg)

    def test_07_confirm_writes_json(self):
        row = self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                         self.case['candidate_acceptance_criteria'][0], 'CONFIRMED', '业务人工确认')
        self.assertEqual(row['decision'], 'CONFIRMED')
        data = self.read(self.run1, '20261107_010001')
        self.assertEqual(data['decisions'][0]['review_note'], '业务人工确认')
        self.assertEqual(data['events'][0]['decision'], 'CONFIRMED')

    def test_08_reject_updates_same_candidate(self):
        candidate = self.case['candidate_acceptance_criteria'][0]
        self.write('20261107_010001', 'AI-TC-001', 'REQ-001', candidate, 'CONFIRMED')
        self.write('20261107_010001', 'AI-TC-001', 'REQ-001', candidate, 'REJECTED', '不覆盖通知')
        data = self.read(self.run1, '20261107_010001')
        self.assertEqual(len(data['decisions']), 1)
        self.assertEqual(len(data['events']), 2)
        self.assertEqual(data['decisions'][0]['decision'], 'REJECTED')

    def test_09_does_not_touch_original_excel_or_base(self):
        self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                   self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')
        self.assertEqual(self.hash_input(self.run1), self.source_hashes)

    def test_10_other_run_not_written(self):
        self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                   self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')
        self.assertFalse((self.run2 / 'bank_v1' / 'human_evidence_review.json').exists())

    def test_11_no_cross_run_context_save(self):
        with self.assertRaises(RuntimeError):
            self.write('20261107_010002', 'AI-TC-001', 'REQ-001',
                       self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')

    def test_12_block_when_generating(self):
        self.st.session_state['last_run_status'] = 'running'
        with self.assertRaises(RuntimeError):
            self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                       self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')

    def test_13_block_when_background_job_running(self):
        self.job = {'status': 'running'}
        with self.assertRaises(RuntimeError):
            self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                       self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')

    def test_14_stale_candidate_rejected(self):
        candidate = dict(self.case['candidate_acceptance_criteria'][0])
        candidate['text'] = 'Fake risk requirement'
        with self.assertRaises(RuntimeError):
            self.write('20261107_010001', 'AI-TC-001', 'REQ-001', candidate, 'CONFIRMED')

    def test_15_wrong_requirement_rejected(self):
        with self.assertRaises(RuntimeError):
            self.write('20261107_010001', 'AI-TC-001', 'REQ-002',
                       self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')

    def test_16_original_source_tampering_invalidates_review(self):
        self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                   self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')
        (self.run1 / 'Requirements_Base.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.read(self.run1, '20261107_010001')

    def test_17_run_id_tampering_invalidates_review(self):
        self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                   self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')
        f = self.run1 / 'bank_v1' / 'human_evidence_review.json'
        data=json.loads(f.read_text(encoding='utf-8'))
        data['run_id']='20261107_010002'
        f.write_text(json.dumps(data),encoding='utf-8')
        with self.assertRaises(ValueError):
            self.read(self.run1, '20261107_010001')

    def test_18_invalid_status_rejected(self):
        with self.assertRaises(ValueError):
            self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                       self.case['candidate_acceptance_criteria'][0], 'PASS')

    def test_19_no_automatic_validator_status_change(self):
        self.case['status'] = 'NEEDS_EVIDENCE'
        self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                   self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')
        self.assertEqual(self.case['status'], 'NEEDS_EVIDENCE')

    def test_23_saving_case_collapses_its_detail(self):
        """保存当前案例修改后应取消勾选，让详情收起回到列表。"""
        marker = '保存后收起当前案例详情'
        self.assertIn(marker, self.source)
        tail = self.source[self.source.index(marker):][:400]
        self.assertIn('= False', tail)
        self.assertNotIn('= True', tail)

    def test_20_fragment_only_rerun(self):
        """No per-case buttons remain in the panel, so no rerun is issued there."""
        seg = self.source[self.source.index('def _uat_bank_show_evidence_audit('):
                          self.source.index('@st.fragment\ndef _uat_bank_evidence_active_fragment')]
        self.assertNotIn('st.rerun()', seg)
        self.assertNotIn('st.button(', seg)

    def test_21_source_location_preserved(self):
        self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                   self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')
        row = self.read(self.run1, '20261107_010001')['decisions'][0]
        self.assertEqual(row['ac_source_path'], 'requirements[0].acceptance_criteria[1]')

    def test_22_new_review_is_independent_file(self):
        self.write('20261107_010001', 'AI-TC-001', 'REQ-001',
                   self.case['candidate_acceptance_criteria'][0], 'CONFIRMED')
        self.assertEqual([p.name for p in (self.run1 / 'bank_v1').iterdir()],
                         ['human_evidence_review.json'])


if __name__ == '__main__':
    print('BANK_V1 AC human review / fragment smoke check; synthetic temporary Runs only, no API.')
    unittest.main(verbosity=2)
