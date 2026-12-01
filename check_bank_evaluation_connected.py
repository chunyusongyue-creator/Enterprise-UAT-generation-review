# -*- coding: utf-8 -*-
"""Test evaluation-only bank benchmark with synthetic archived runs.
Never imports/runs Streamlit UI, invokes LLM, or reads real project Run folders.
"""
import ast
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from bank_uat.evaluation_benchmark import (
    requirement_fingerprint, evaluate_bank_risks, write_bank_benchmark,
    unavailable, read_gold,
)

S = (ROOT / 'evaluation_app.py').read_text(encoding='utf-8')
TREE = ast.parse(S)
FUNCTIONS = {node.name: node for node in TREE.body if isinstance(node, ast.FunctionDef)}
EXTRACT = ('_bank_eval_archive_inputs', '_bank_eval_generation_identity',
           '_bank_eval_report_for_run', '_bank_eval_existing_report')
for name in EXTRACT:
    assert name in FUNCTIONS, name


class EvalWiringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bank_eval_check_')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.eval = self.root / 'data' / 'evaluation' / 'runs' / '20261106_100000'
        self.eval.mkdir(parents=True)
        self.source = {'REQ-001': {
            'requirement_id': 'REQ-001',
            'description': '虚构业务：转账低于50元必须被拒绝。',
        }}
        self.cases = [{
            'test_case_id': 'AI-TC-001', 'requirement_id': 'REQ-001',
            'scenario': '低于50元的转账被拒绝', 'test_steps': '提交30元',
            'expected_result': '交易拒绝',
        }]
        self.gold = {
            'schema': 'BANK_RISK_GOLD_V1',
            'requirement_fingerprint': requirement_fingerprint(self.source),
            'risks': [{'requirement_id': 'REQ-001', 'risk_id': 'HUMAN-RISK-001',
                       'gold_expected': True, 'critical': True,
                       'evidence_quote': '转账低于50元必须被拒绝',
                       'match_rules': [{'all': ['低于50元', '拒绝']}]}],
        }
        (self.eval / 'UAT_Cases_CodeBuddy_Generated.json').write_text(
            json.dumps(self.cases, ensure_ascii=False), encoding='utf-8')
        (self.eval / 'Requirements_Base.json').write_text(
            json.dumps({'requirements': list(self.source.values())}, ensure_ascii=False),
            encoding='utf-8')
        # Extract only these 4 helper defs: avoids importing Streamlit or running scores.
        namespace = {'__file__': str(self.root / 'evaluation_app.py'),
                     'Path': Path, 'json': json, 're': __import__('re'),
                     '_bank_fingerprint': requirement_fingerprint,
                     '_bank_evaluate': evaluate_bank_risks,
                     '_bank_na': unavailable, '_bank_write': write_bank_benchmark,
                     '_bank_read_gold': read_gold}
        code = compile(ast.Module(body=[FUNCTIONS[n] for n in EXTRACT], type_ignores=[]),
                       'evaluation_helpers_only.py', 'exec')
        exec(code, namespace)
        self.fn = namespace

    def test_01_no_gold_keeps_na_without_touching_scores(self):
        r = self.fn['_bank_eval_report_for_run'](self.eval)
        self.assertEqual(r['status'], 'N/A_NO_GOLD')
        self.assertTrue((self.eval / 'bank_benchmark_results.json').is_file())
        self.assertFalse((self.eval / 'evaluation_results.json').exists())

    def test_02_upload_gold_generates_four_metrics(self):
        r = self.fn['_bank_eval_report_for_run'](self.eval,
                 uploaded_gold=json.dumps(self.gold, ensure_ascii=False).encode())
        self.assertEqual(r['status'], 'COMPLETE')
        self.assertEqual((r['risk_recall'],r['risk_precision'],r['critical_risk_recall'],r['evidence_rate']), (1,1,1,1))
        self.assertEqual(r['generation_provenance'], 'NOT_VERIFIED')

    def test_03_autodiscover_approved_gold_by_requirement_fingerprint(self):
        registry = self.root / 'data' / 'evaluation' / 'bank_gold'
        registry.mkdir(parents=True)
        (registry / (requirement_fingerprint(self.source) + '.json')).write_text(
            json.dumps(self.gold, ensure_ascii=False),encoding='utf-8')
        r = self.fn['_bank_eval_report_for_run'](self.eval)
        self.assertEqual(r['status'], 'COMPLETE')

    def test_04_different_requirement_cannot_reuse_old_gold(self):
        self.fn['_bank_eval_report_for_run'](self.eval,
               uploaded_gold=json.dumps(self.gold,ensure_ascii=False).encode())
        different = dict(self.source['REQ-001'], description='虚构业务：限制变成 600 元。')
        (self.eval / 'Requirements_Base.json').write_text(
            json.dumps({'requirements':[different]},ensure_ascii=False),encoding='utf-8')
        r = self.fn['_bank_eval_report_for_run'](self.eval)
        self.assertEqual(r['status'], 'N/A_NO_GOLD')

    def test_05_human_source_req_ids_use_saved_matching_file(self):
        human = [dict(self.cases[0], requirement_id='T1')]
        (self.eval / 'UAT_Cases_CodeBuddy_Generated.json').write_text(
            json.dumps(human,ensure_ascii=False),encoding='utf-8')
        with (self.eval / 'Requirement_Matching.csv').open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=('Case ID','Requirement Match','Requirement ID'))
            w.writeheader();w.writerow({'Case ID':'AI-TC-001','Requirement Match':'Matched','Requirement ID':'REQ-001'})
        r = self.fn['_bank_eval_report_for_run'](self.eval,
             uploaded_gold=json.dumps(self.gold,ensure_ascii=False).encode())
        self.assertEqual(r['risk_recall'], 1)
        original=json.loads((self.eval/'UAT_Cases_CodeBuddy_Generated.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(original[0]['requirement_id'], 'T1')

    def test_06_original_model_provenance_from_unique_verified_run(self):
        gen = self.root / 'data' / 'output' / 'runs' / 'renamed-folder'
        gen.mkdir(parents=True)
        (gen/'experiment_config.json').write_text(json.dumps({
            'run_id':'20261106_080000','model':'glm-5.3',
            'generator_prompt_version':'H3','bank_v1_enabled':True,
            'llm_backend':'direct_api'}), encoding='utf-8')
        (self.eval/'generation_source_provenance.json').write_text(json.dumps({
            'source_run_id_verified':True,'status':'VERIFIED',
            'generation_run_id':'20261106_080000'}), encoding='utf-8')
        r=self.fn['_bank_eval_report_for_run'](self.eval)
        self.assertEqual(r['generation_model'],'glm-5.3')
        self.assertEqual(r['generator_prompt_version'],'H3')
        (gen.parent/'duplicate').mkdir()
        (gen.parent/'duplicate'/'experiment_config.json').write_text((gen/'experiment_config.json').read_text(encoding='utf-8'), encoding='utf-8')
        r=self.fn['_bank_eval_report_for_run'](self.eval)
        self.assertEqual(r['generation_provenance'],'NOT_VERIFIED')


if __name__=='__main__':
    print('Bank Evaluation smoke check: synthetic temporary archives only; no real API/Streamlit.')
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(EvalWiringTests)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
