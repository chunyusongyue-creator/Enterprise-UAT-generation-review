# -*- coding: utf-8 -*-
"""AC 归属（ac_ref）：生成器同次产出 + 编辑区人工确认。

离线测试：不联网、不调用模型、不访问真实 Run。
"""
import ast
import hashlib
import json
import os
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent
APP = ROOT / 'app.py'
GENERATOR = ROOT / 'src' / 'generation' / 'ai_test_case_generator.py'
EXPORTER = ROOT / 'src' / 'export' / 'excel_exporter.py'


def _parse_markers(ac_ref):
    """与 app._uat_parse_ac_markers 行为一致的测试替身。"""
    import re as _re
    markers = []
    for label in _re.split(r'[、,，;；]', str(ac_ref or '')):
        match = _re.search(r'(\d{1,4})', label)
        if match and match.group(1) not in markers:
            markers.append(match.group(1))
    return markers


def ast_fn(name, path=APP):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    matches = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(matches) == 1, 'expected exactly one ' + name
    return matches[0]


def compile_isolated(name, ns, path=APP):
    fn = ast_fn(name, path)
    fn.decorator_list = []
    code = compile(ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[])),
                   str(path), 'exec')
    exec(code, ns)
    return ns[name]


class FakeState(dict):
    pass


class FakeST:
    def __init__(self):
        self.session_state = FakeState({
            'last_run_summary': {'run_id': 'RUN-A'},
            'last_run_status': 'success',
        })
        self.warnings = []
        self.errors = []

    def warning(self, message):
        self.warnings.append(str(message))

    def error(self, message):
        self.errors.append(str(message))


class AcAttributionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app_text = APP.read_text(encoding='utf-8')
        cls.generator_text = GENERATOR.read_text(encoding='utf-8')
        cls.exporter_text = EXPORTER.read_text(encoding='utf-8')

    def setUp(self):
        self.st = FakeST()
        self.folder = ROOT / ('.uat_ac_' + uuid.uuid4().hex[:8])
        (self.folder / 'bank_v1').mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, str(self.folder), True)
        self.write_ref({'AI-TC-001': {
            'requirement_id': 'REQ-001',
            'ac_ref': '原文第2条',
            'ac_reason': '覆盖成功状态与通知两条规则',
        }})
        ns = {
            'st': self.st,
            'Path': Path,
            'json': json,
            'os': os,
            'datetime': datetime,
            '_uat_bank_verified_folder': lambda run: self.folder if run == 'RUN-A' else None,
        }
        compile_isolated('_uat_bank_ac_paths', ns)
        compile_isolated('_uat_bank_write_ac_effective', ns)
        self.read = compile_isolated('_uat_bank_read_ac_attribution', ns)
        self.write = compile_isolated('_uat_bank_write_ac_review', ns)

    # -- helpers ---------------------------------------------------------
    def write_ref(self, cases):
        (self.folder / 'bank_v1' / 'ac_ref.json').write_text(json.dumps({
            'schema_version': 'BANK_V1_AC_ATTRIBUTION_V1',
            'run_id': 'RUN-A',
            'source': 'GENERATOR_SAME_CALL',
            'cases': cases,
        }, ensure_ascii=False), encoding='utf-8')

    def review(self):
        return json.loads((self.folder / 'bank_v1' / 'ac_review.json')
                          .read_text(encoding='utf-8'))

    # -- reading ---------------------------------------------------------
    def test_01_reads_generator_attribution(self):
        info = self.read(self.folder, 'RUN-A', 'AI-TC-001')
        self.assertTrue(info['generated'])
        self.assertEqual(info['ac_ref'], '原文第2条')
        self.assertIn('成功状态', info['ac_reason'])
        self.assertEqual(info['review'], '')

    def test_02_missing_case_returns_blank(self):
        info = self.read(self.folder, 'RUN-A', 'AI-TC-999')
        self.assertTrue(info['generated'])
        self.assertEqual(info['ac_ref'], '')

    def test_03_missing_sidecar_is_not_an_error(self):
        (self.folder / 'bank_v1' / 'ac_ref.json').unlink()
        self.assertEqual(self.read(self.folder, 'RUN-A', 'AI-TC-001'), {})

    def test_04_unknown_run_is_refused(self):
        self.assertEqual(self.read(self.folder, 'RUN-B', 'AI-TC-001'), {})

    # -- writing ---------------------------------------------------------
    def test_05_records_agree(self):
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'AGREE')
        record = self.review()
        self.assertEqual(record['schema_version'], 'BANK_V1_AC_REVIEW_V1')
        self.assertEqual(record['cases']['AI-TC-001']['decision'], 'AGREE')
        self.assertEqual(len(record['events']), 1)

    def test_06_records_disagree_with_note(self):
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'DISAGREE', '实际验证的是第5条')
        self.assertEqual(self.review()['cases']['AI-TC-001']['review_note'], '实际验证的是第5条')

    def test_07_second_decision_replaces_case_but_keeps_events(self):
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'AGREE')
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'DISAGREE')
        record = self.review()
        self.assertEqual(record['cases']['AI-TC-001']['decision'], 'DISAGREE')
        self.assertEqual(len(record['events']), 2)

    def test_08_read_sees_stored_decision(self):
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'AGREE')
        self.assertEqual(self.read(self.folder, 'RUN-A', 'AI-TC-001')['review'], 'AGREE')

    # -- rejected links must disappear from later saved artifacts ---------
    def test_08b_disagree_clears_effective_link_but_keeps_claim(self):
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'DISAGREE')
        info = self.read(self.folder, 'RUN-A', 'AI-TC-001')
        # The raw claim stays visible for the audit trail...
        self.assertEqual(info['ac_ref'], '原文第2条')
        self.assertEqual(info['review'], 'DISAGREE')
        # ...but it is no longer effective.
        self.assertEqual(info['effective_ac_ref'], '')
        self.assertFalse(info['effective'])

    def test_08c_disagree_writes_effective_file_without_the_case(self):
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'DISAGREE')
        effective = json.loads((self.folder / 'bank_v1' / 'ac_effective.json')
                               .read_text(encoding='utf-8'))
        self.assertEqual(effective['cases'], {})
        self.assertEqual(effective['counts']['rejected'], 1)
        self.assertEqual(effective['counts']['effective'], 0)
        self.assertFalse(effective['original_uat_modified'])

    def test_08d_agree_keeps_case_in_effective_file(self):
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'AGREE')
        effective = json.loads((self.folder / 'bank_v1' / 'ac_effective.json')
                               .read_text(encoding='utf-8'))
        self.assertIn('AI-TC-001', effective['cases'])
        self.assertTrue(effective['cases']['AI-TC-001']['confirmed'])
        self.assertEqual(effective['counts']['confirmed'], 1)

    def test_08e_pending_keeps_link_but_unconfirmed(self):
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'PENDING')
        effective = json.loads((self.folder / 'bank_v1' / 'ac_effective.json')
                               .read_text(encoding='utf-8'))
        self.assertIn('AI-TC-001', effective['cases'])
        self.assertFalse(effective['cases']['AI-TC-001']['confirmed'])

    def test_08f_disagree_then_agree_restores_link(self):
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'DISAGREE')
        empty = json.loads((self.folder / 'bank_v1' / 'ac_effective.json')
                           .read_text(encoding='utf-8'))
        self.assertEqual(empty['cases'], {})
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'AGREE')
        restored = json.loads((self.folder / 'bank_v1' / 'ac_effective.json')
                              .read_text(encoding='utf-8'))
        self.assertIn('AI-TC-001', restored['cases'])

    def test_08g_disagree_does_not_touch_generator_claim_file(self):
        before = (self.folder / 'bank_v1' / 'ac_ref.json').read_text(encoding='utf-8')
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'DISAGREE')
        after = (self.folder / 'bank_v1' / 'ac_ref.json').read_text(encoding='utf-8')
        self.assertEqual(before, after)

    def test_08h_disagree_does_not_touch_any_uat_workbook(self):
        """Rejecting an AC link must never delete or edit a generated case."""
        (self.folder / 'UAT_Final.xlsx').write_bytes(b'PK\x03\x04placeholder')
        before = (self.folder / 'UAT_Final.xlsx').read_bytes()
        self.write(self.folder, 'RUN-A', 'AI-TC-001', 'DISAGREE')
        self.assertEqual((self.folder / 'UAT_Final.xlsx').read_bytes(), before)

    def test_09_wrong_workspace_refused(self):
        self.st.session_state['last_run_summary'] = {'run_id': 'OTHER'}
        with self.assertRaises(RuntimeError):
            self.write(self.folder, 'RUN-A', 'AI-TC-001', 'AGREE')

    def test_10_running_refused(self):
        self.st.session_state['last_run_status'] = 'running'
        with self.assertRaises(RuntimeError):
            self.write(self.folder, 'RUN-A', 'AI-TC-001', 'AGREE')

    def test_11_no_generator_record_refused(self):
        (self.folder / 'bank_v1' / 'ac_ref.json').unlink()
        with self.assertRaises(RuntimeError):
            self.write(self.folder, 'RUN-A', 'AI-TC-001', 'AGREE')

    def test_12_invalid_decision_refused(self):
        with self.assertRaises(ValueError):
            self.write(self.folder, 'RUN-A', 'AI-TC-001', 'MAYBE')

    # -- generation contract --------------------------------------------
    def test_13_schema_carries_ac_fields(self):
        from src.generation.ai_test_case_generator import AITestCaseGenerator

        case_schema = AITestCaseGenerator.OUTPUT_SCHEMA['properties']['test_cases']['items']
        self.assertIn('ac_ref', case_schema['properties'])
        self.assertIn('ac_reason', case_schema['properties'])
        # Optional: not required, so a model that omits them cannot fail an
        # otherwise valid batch.
        self.assertNotIn('ac_ref', case_schema['required'])
        self.assertNotIn('ac_reason', case_schema['required'])

        repair = AITestCaseGenerator.SELECTIVE_OUTPUT_SCHEMA['properties']['test_case']
        self.assertIn('ac_ref', repair['properties'])

    def test_14_testcase_model_has_fields(self):
        from src.models.test_case import TestCase

        case = TestCase(test_case_id='AI-TC-001', requirement_id='REQ-001', scenario='s')
        self.assertEqual(case.ac_ref, '')
        self.assertEqual(case.ac_reason, '')

    def test_15_excel_stays_ten_columns(self):
        import re as _re

        block = self.exporter_text[
            self.exporter_text.index('headers = ['):
            self.exporter_text.index(']', self.exporter_text.index('headers = ['))
        ]
        headers = _re.findall(r'"([^"]+)"', block)
        self.assertEqual(len(headers), 10)
        self.assertNotIn('AC', ' '.join(headers))

    # -- main page must stay clean --------------------------------------
    def test_16_results_page_hides_verdict(self):
        source = ast.get_source_segment(self.app_text, ast_fn('_uat_bank_show_evidence_audit'))
        self.assertNotIn('语义判断', source)
        self.assertNotIn('semantic_judge', source)

    def test_17_edit_form_shows_attribution_context(self):
        source = self.app_text
        self.assertIn('_uat_bank_case_ac_review_in_form(', source)
        self.assertNotIn('验收条件归属（生成案例时一并给出）', source)
        self.assertIn('**理由**', source)
        # Order inside the form: heading -> cards -> reason -> save button.
        head = source.index('**业务需求与验收条件**')
        cards = source.index('_uat_bank_case_ac_review_in_form(', head)
        reason = source.index('**理由**', head)
        save = source.index('保存当前案例修改', head)
        self.assertLess(cards, reason)
        self.assertLess(reason, save)

    def test_17b_review_cards_are_inside_the_form(self):
        source = self.app_text
        self.assertIn('**业务需求与验收条件**', source)
        self.assertIn('_uat_bank_case_ac_review_in_form(', source)
        # No expander header and no green state sentence any more.
        self.assertNotIn('人工审核 AC 关联（可选，默认无需操作）', source)
        self.assertNotIn('已确认</span>', source)
        self.assertNotIn('这条验收条件归属是否正确？', source)

    def test_17c_review_has_three_choices(self):
        source = self.app_text
        for text in ("'确认关联'", "'否决关联'", "'暂不判断'"):
            self.assertIn(text, source)
        # Glyphs are drawn by CSS so only they are coloured when unselected.
        for glyph in ('✓', '✕', '○'):
            self.assertIn(glyph, source)
        self.assertIn('.st-key-', source)
        for colour in ('#16a34a', '#dc2626', '#6b7280'):
            self.assertIn(colour, source)

    def test_17k_ac_click_needs_no_explicit_rerun(self):
        """Decisions persist in an on_click callback, so no st.rerun() is needed."""
        tree = ast.parse(self.app_text)
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                  and n.name == 'render_persistent_uat_table')
        self.assertIn('st.fragment', [ast.unparse(d) for d in fn.decorator_list])
        reruns = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
                  and isinstance(n.func, ast.Attribute) and n.func.attr == 'rerun']
        self.assertEqual(reruns, [])
        helper = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                      and n.name == '_uat_bank_case_ac_review_in_form')
        seg = ast.get_source_segment(self.app_text, helper)
        self.assertIn('on_click=_uat_ac_decision_callback', seg)
        self.assertIn('args=(run_id, case_id, requirement_id, item, value, note_key)', seg)

    def test_17m_callback_persists_decision_and_error(self):
        recorded = []

        class FakeST:
            session_state = {'my-note-key': 'why'}

        ns = {
            'st': FakeST,
            '_uat_bank_write_human_decision': lambda *a: recorded.append(a),
        }
        callback = compile_isolated('_uat_ac_decision_callback', ns)
        callback('RUN-A', 'AI-TC-001', 'REQ-001', {'label': 'x'}, 'CONFIRMED', 'my-note-key')
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0][4], 'CONFIRMED')
        self.assertEqual(recorded[0][5], 'why')
        self.assertNotIn('_uat_ac_decision_error', FakeST.session_state)

        def boom(*args):
            raise RuntimeError('disk full')

        ns2 = {'st': FakeST, '_uat_bank_write_human_decision': boom}
        callback2 = compile_isolated('_uat_ac_decision_callback', ns2)
        callback2('RUN-A', 'AI-TC-001', 'REQ-001', {'label': 'x'}, 'REJECTED', 'my-note-key')
        self.assertIn('disk full', FakeST.session_state['_uat_ac_decision_error'])

    def test_17l_default_state_is_not_decided(self):
        """With no stored decision the card reads 暂不判断, not 已确认."""
        source = self.app_text
        self.assertIn("state = str(decision.get('decision') or 'PENDING')", source)
        self.assertNotIn("state = str(decision.get('decision') or 'CONFIRMED')", source)

    def test_17j_form_submit_keys_are_unique_per_candidate(self):
        """Two cards repeat the same labels; Streamlit needs distinct keys."""

        class Context:
            def __init__(self, sink):
                self.sink = sink

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def form_submit_button(self, label, key=None, **kwargs):
                self.sink.append(key)
                return False

            def __getattr__(self, name):
                return lambda *a, **k: None

        class FakeST:
            def __init__(self):
                self.keys = []
                self.session_state = {}

            def container(self, **kwargs):
                return Context(self.keys)

            def columns(self, size):
                return [Context(self.keys) for _ in range(size)]

            def text_input(self, label, **kwargs):
                return ''

            def __getattr__(self, name):
                return lambda *a, **k: None

        st = FakeST()
        candidates = [
            {'label': '原文第1条', 'text': 'a', 'source_path': 'p1',
             'original_list_marker': '1'},
            {'label': '原文第2条', 'text': 'b', 'source_path': 'p2',
             'original_list_marker': '2'},
        ]
        ns = {
            'st': st,
            '_uat_bank_verified_folder': lambda run: self.folder,
            '_uat_bank_attribution_items': lambda *a, **k: candidates,
            '_uat_bank_read_human_review': lambda *a, **k: {'decisions': [], 'events': []},
            '_uat_bank_human_candidate_key': lambda case, req, item: hashlib.sha256(
                (case + req + item['source_path']).encode()).hexdigest(),
            '_uat_ac_decision_callback': lambda *a, **k: None,
        }
        render = compile_isolated('_uat_bank_case_ac_review_in_form', ns)
        self.assertIsNone(render('RUN-A', 'AI-TC-001', 'REQ-001', True))
        self.assertEqual(len(st.keys), 6)
        self.assertEqual(len(set(st.keys)), 6, st.keys)

    def test_17n_cards_follow_the_attribution_not_the_keyword_list(self):
        """The header and the cards must never disagree."""
        (self.folder / 'Requirements_Base.json').write_text(json.dumps({
            'requirements': [{
                'requirement_id': 'REQ-001',
                'description': 'Transfer money externally.',
                'acceptance_criteria': [
                    '1. A transfer transaction is created.',
                    '2. The transaction is marked SUCCESSFUL.',
                    '3. Wallet balance does not reduce.',
                    '4. The debit is reversed.',
                    '5. The transaction remains PENDING.',
                ],
            }],
        }, ensure_ascii=False), encoding='utf-8')
        ns = {
            'Path': Path, 'json': json, 're': __import__('re'),
            '_uat_parse_ac_markers': _parse_markers,
            '_uat_bank_read_ac_attribution': lambda *a, **k: {
                'ac_ref': '原文第1条、原文第5条', 'generated': True},
        }
        compile_isolated('_uat_bank_load_requirement_index', ns)
        items = compile_isolated('_uat_bank_attribution_items', ns)(
            self.folder, 'RUN-A', 'AI-TC-001', 'REQ-001')
        self.assertEqual([i['label'] for i in items], ['原文第1条', '原文第5条'])
        self.assertIn('remains PENDING', items[1]['text'])
        self.assertNotIn('原文第3条', [i['label'] for i in items])
        self.assertEqual(items[0]['source_path'],
                         'requirements[0].acceptance_criteria[0]')
        self.assertEqual(items[1]['source_path'],
                         'requirements[0].acceptance_criteria[4]')

    def _enricher(self, transform=None):
        if transform is not None:
            raise AssertionError('prose translation must not be applied any more')
        ns = {'Path': Path, 'json': json, 're': __import__('re'),
              '_uat_parse_ac_markers': _parse_markers,
              '_UAT_VALUE_LABELS': {
                  'Positive': '正向', 'Negative': '反向', 'Boundary': '边界',
                  'High': '高', 'Medium': '中', 'Low': '低'}}
        compile_isolated('_uat_bank_load_requirement_index', ns)
        compile_isolated('_uat_field_label', ns)
        return compile_isolated('_uat_bank_enrich_cases_with_ac', ns)

    def test_17d_preview_table_enriches_cases_with_ac(self):
        (self.folder / 'Requirements_Base.json').write_text(json.dumps({
            'requirements': [{
                'requirement_id': 'REQ-001',
                'description': 'Transfer money to an external account.',
                'acceptance_criteria': [
                    '1. Given sufficient balance, a transfer transaction is created.',
                    '2. Given confirmation is delayed, the transaction stays PENDING.',
                ],
            }],
        }, ensure_ascii=False), encoding='utf-8')
        (self.folder / 'bank_v1' / 'ac_ref.json').write_text(json.dumps({
            'cases': {'AI-TC-001': {'ac_ref': '原文第2条', 'ac_reason': '覆盖延迟挂起'}},
        }, ensure_ascii=False), encoding='utf-8')
        enrich = self._enricher()
        rows = enrich(self.folder, 'RUN-A', [{
            'Test Case ID': 'AI-TC-001', 'Requirement ID': 'REQ-001',
            'Scenario': 'delayed', 'Expected Result': 'PENDING',
        }])
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['对应 AC'], '原文第2条')
        self.assertEqual(row['关联需求原文'], 'Transfer money to an external account.')
        self.assertIn('stays PENDING', row['AC 原文'])
        self.assertIn('[2]', row['AC 原文'])
        self.assertEqual(row['AC 理由'], '覆盖延迟挂起')
        # original columns survive untouched
        self.assertEqual(row['Scenario'], 'delayed')

    def test_17e_enrichment_without_sidecars_is_safe(self):
        (self.folder / 'bank_v1' / 'ac_ref.json').unlink()
        enrich = self._enricher()
        rows = enrich(self.folder, 'RUN-A', [{
            'Test Case ID': 'AI-TC-001', 'Requirement ID': 'REQ-001',
        }])
        self.assertEqual(rows[0]['对应 AC'], '—')
        self.assertEqual(rows[0]['AC 原文'], '—')

    def test_17g_only_enums_are_localised_prose_is_verbatim(self):
        long_text = ('PASS: after the provider failure before debit the sender wallet '
                     'balance equals the recorded starting balance...')
        (self.folder / 'Requirements_Base.json').write_text(json.dumps({
            'requirements': [{'requirement_id': 'REQ-001',
                              'description': 'Transfer money externally.',
                              'acceptance_criteria': ['1. A transaction is created.']}],
        }, ensure_ascii=False), encoding='utf-8')
        (self.folder / 'bank_v1' / 'ac_ref.json').write_text(json.dumps({
            'cases': {'AI-TC-001': {'ac_ref': '原文第1条', 'ac_reason': 'covers creation'}},
        }, ensure_ascii=False), encoding='utf-8')
        rows = self._enricher()(self.folder, 'RUN-A', [{
            'Test Case ID': 'AI-TC-001', 'Requirement ID': 'REQ-001',
            'Scenario': long_text, 'Preconditions': 'pre',
            'Test Data': '{}', 'Test Steps': 'steps', 'Expected Result': long_text,
            'Test Type': 'Negative', 'Priority': 'High', 'Review Status': '待审核',
        }])
        row = rows[0]
        # Requirement-related prose stays exactly as generated.
        self.assertEqual(row['Scenario'], long_text)
        self.assertEqual(row['Expected Result'], long_text)
        self.assertEqual(row['关联需求原文'], 'Transfer money externally.')
        self.assertIn('[1] A transaction is created.', row['AC 原文'])
        self.assertEqual(row['AC 理由'], 'covers creation')
        # Only the closed enums are shown in Chinese.
        self.assertEqual(row['Test Type'], '反向')
        self.assertEqual(row['Priority'], '高')
        self.assertEqual(row['Test Case ID'], 'AI-TC-001')
        self.assertEqual(row['对应 AC'], '原文第1条')

    def test_17h_field_label_map_is_closed_vocabulary(self):
        ns = {}
        compile_isolated('_uat_field_label', ns)
        ns['_UAT_VALUE_LABELS'] = {
            'Positive': '正向', 'Negative': '反向', 'Boundary': '边界',
            'High': '高', 'Medium': '中', 'Low': '低',
        }
        label = compile_isolated('_uat_field_label', ns)
        self.assertEqual(label('Positive'), '正向')
        self.assertEqual(label('Low'), '低')
        # Unknown values are returned untouched, never machine-translated.
        self.assertEqual(label('some long sentence'),
                         'some long sentence')

    def test_17i_requirement_prose_is_never_machine_translated(self):
        """The offline model produced degenerate loops on long banking text."""
        source = self.app_text
        self.assertNotIn('_uat_display_text', source)
        self.assertNotIn('translate_display', source)
        translator = (ROOT / 'src' / 'utils' / 'offline_translator.py').read_text(encoding='utf-8')
        self.assertNotIn('def translate_display', translator)

    def test_17f_enrichment_never_writes_files(self):
        (self.folder / 'Requirements_Base.json').write_text('{"requirements": []}', encoding='utf-8')
        before = (self.folder / 'Requirements_Base.json').read_text(encoding='utf-8')
        enrich = self._enricher()
        enrich(self.folder, 'RUN-A', [{'Test Case ID': 'AI-TC-001',
                                       'Requirement ID': 'REQ-001'}])
        self.assertEqual(
            (self.folder / 'Requirements_Base.json').read_text(encoding='utf-8'), before)

    def test_18_generation_does_not_call_judge_by_default(self):
        ai_main = (ROOT / 'ai_main.py').read_text(encoding='utf-8')
        self.assertIn("os.environ.get('UAT_SEMANTIC_JUDGE', '0')", ai_main)


class BackfillTests(TestCase):
    """semantic_judge.json -> ac_ref.json conversion used for old Runs."""

    def setUp(self):
        import backfill_ac_ref

        self.mod = backfill_ac_ref
        self.folder = ROOT / ('.uat_backfill_' + uuid.uuid4().hex[:8])
        (self.folder / 'bank_v1').mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, str(self.folder), True)

    def _judge(self, rows):
        (self.folder / 'bank_v1' / 'semantic_judge.json').write_text(json.dumps({
            'schema_version': 'BANK_V1_SEMANTIC_JUDGE_V1',
            'judge_model': 'deepseek-v4.1-flash',
            'case_results': rows,
        }, ensure_ascii=False), encoding='utf-8')

    def test_19_maps_markers_to_original_numbering(self):
        self._judge([{
            'case_id': 'AI-TC-001', 'requirement_id': 'REQ-001',
            'matched_ac_texts': [
                {'id': 'AC2', 'marker': '2', 'text': 'x'},
                {'id': 'AC7', 'marker': '7', 'text': 'y'},
            ],
            'reason': '覆盖两条规则',
        }])
        out = self.mod.convert(self.folder)
        self.assertEqual(out['cases']['AI-TC-001']['ac_ref'], '原文第2条、原文第7条')
        self.assertEqual(out['source'], 'BACKFILLED_FROM_SEMANTIC_JUDGE')
        self.assertTrue(out['verified_by_independent_judge'])

    def test_20_no_markers_falls_back_to_handle(self):
        self.assertEqual(self.mod.ac_label({'id': 'AC3'}), 'AC3')
        self.assertEqual(self.mod.ac_label({'marker': '5', 'id': 'AC5'}), '原文第5条')

    def test_21_at_most_three_links(self):
        self._judge([{
            'case_id': 'AI-TC-001', 'requirement_id': 'REQ-001',
            'matched_ac_texts': [{'id': f'AC{i}', 'marker': str(i)} for i in range(1, 6)],
            'reason': '',
        }])
        out = self.mod.convert(self.folder)
        self.assertEqual(out['cases']['AI-TC-001']['ac_ref'].count('、'), 2)

    def test_22_empty_judgement_yields_blank_ref(self):
        self._judge([{'case_id': 'AI-TC-001', 'requirement_id': 'REQ-001',
                      'matched_ac_texts': [], 'reason': '无法判断'}])
        out = self.mod.convert(self.folder)
        self.assertEqual(out['cases']['AI-TC-001']['ac_ref'], '')
        self.assertEqual(out['_filled'], 0)

    def test_23_conversion_never_touches_the_workbook(self):
        (self.folder / 'UAT_Final.xlsx').write_bytes(b'PK\x03\x04keep-me')
        before = (self.folder / 'UAT_Final.xlsx').read_bytes()
        self._judge([{'case_id': 'AI-TC-001', 'requirement_id': 'REQ-001',
                      'matched_ac_texts': [{'marker': '1'}], 'reason': 'r'}])
        self.mod.convert(self.folder)
        self.assertEqual((self.folder / 'UAT_Final.xlsx').read_bytes(), before)


if __name__ == '__main__':
    main(verbosity=2)
