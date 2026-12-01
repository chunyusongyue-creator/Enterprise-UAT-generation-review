"""Independent, all-synthetic evaluation-only BANK_V1 regression tests."""
import json
import tempfile
import unittest
from pathlib import Path
from bank_uat.evaluation_benchmark import (
    requirement_fingerprint, blank_gold_template, evaluate_bank_risks,
    write_bank_benchmark,
)


class BankRiskBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.requirements = {
            'REQ-001': {
                'requirement_id': 'REQ-001',
                'description': '虚构测试：单笔金额不得低于50元；余额不足时交易应被拒绝。',
            },
        }
        self.gold = {
            'schema': 'BANK_RISK_GOLD_V1',
            'requirement_fingerprint': requirement_fingerprint(self.requirements),
            'risks': [
                {'requirement_id': 'REQ-001', 'risk_id': 'RISK-MIN',
                 'gold_expected': True, 'critical': True,
                 'evidence_quote': '单笔金额不得低于50元',
                 'match_rules': [{'all': ['低于50元'], 'any': ['拒绝', '失败']}]},
                {'requirement_id': 'REQ-001', 'risk_id': 'RISK-BAL',
                 'gold_expected': True, 'critical': False,
                 'evidence_quote': '余额不足时交易应被拒绝',
                 'match_rules': [{'all': ['余额不足', '拒绝']}]},
                {'requirement_id': 'REQ-001', 'risk_id': 'RISK-NONAPPLICABLE',
                 'gold_expected': False, 'critical': False,
                 'evidence_quote': '余额不足时交易应被拒绝',
                 'match_rules': [{'all': ['无效汇率', '拒绝']}]},
            ],
        }
        self.cases = [
            {'test_case_id': 'AI-TC-001', 'requirement_id': 'REQ-001',
             'scenario': '低于50元转账', 'test_steps': '提交40元交易',
             'expected_result': '交易被拒绝'},
            {'test_case_id': 'AI-TC-002', 'requirement_id': 'REQ-001',
             'scenario': '余额不足', 'test_steps': '提交交易',
             'expected_result': '应拒绝交易'},
        ]

    def test_01_no_gold_is_na_not_bad_model(self):
        r = evaluate_bank_risks(self.cases, self.requirements, None)
        self.assertEqual(r['status'], 'N/A_NO_GOLD')
        self.assertIsNone(r['risk_recall'])

    def test_02_bound_to_exact_original_requirement(self):
        wrong = dict(self.gold, requirement_fingerprint='f' * 64)
        r = evaluate_bank_risks(self.cases, self.requirements, wrong)
        self.assertEqual(r['status'], 'N/A_GOLD_MISMATCH')

    def test_03_full_risk_recall_and_precision(self):
        r = evaluate_bank_risks(self.cases, self.requirements, self.gold)
        self.assertEqual(r['status'], 'COMPLETE')
        self.assertEqual((r['risk_recall'], r['risk_precision'], r['critical_risk_recall'], r['evidence_rate']),
                         (1, 1, 1, 1))

    def test_04_unmapped_cases_are_warned_not_failures(self):
        test = self.cases + [{'test_case_id': 'AI-TC-003', 'requirement_id': 'REQ-001',
                              'scenario': '与人工风险目录无关但可能有效的场景',
                              'test_steps': '检查页面', 'expected_result': '展示数据'}]
        r = evaluate_bank_risks(test, self.requirements, self.gold)
        self.assertEqual(r['status'], 'PARTIAL_MAPPING')
        self.assertEqual(r['unmapped_cases'], 1)
        self.assertTrue(any('未映射不代表案例质量差' in v for v in r['warnings']))

    def test_05_zero_risk_mapping_is_na_not_zero(self):
        r = evaluate_bank_risks([{'test_case_id':'Z','requirement_id':'REQ-001',
                                  'scenario':'未映射'}], self.requirements, self.gold)
        self.assertEqual(r['status'], 'N/A_UNMAPPED')
        self.assertIsNone(r['risk_recall'])

    def test_06_false_positive_reduces_precision(self):
        cases = self.cases + [{'test_case_id':'Z','requirement_id':'REQ-001',
                               'scenario':'无效汇率', 'test_steps':'测试',
                               'expected_result':'拒绝'}]
        r = evaluate_bank_risks(cases, self.requirements, self.gold)
        self.assertEqual(r['risk_recall'], 1)
        self.assertEqual(r['risk_precision'], 0.6667)

    def test_07_golden_evidence_cannot_be_invented(self):
        gold = json.loads(json.dumps(self.gold))
        gold['risks'][0]['evidence_quote'] = '本地银行需要一个不存在于需求的规则'
        r = evaluate_bank_risks(self.cases, self.requirements, gold)
        self.assertEqual(r['status'], 'PARTIAL_MAPPING')
        self.assertEqual(r['evidence_rate'], 0.5)

    def test_08_template_has_only_manual_blank_risks(self):
        template = blank_gold_template(self.requirements)
        self.assertEqual(template['risks'], [])
        self.assertEqual(template['requirement_fingerprint'], self.gold['requirement_fingerprint'])

    def test_09_export_writes_only_independent_sidecars(self):
        r = evaluate_bank_risks(self.cases, self.requirements, self.gold)
        with tempfile.TemporaryDirectory() as td:
            a, b = write_bank_benchmark(r, td)
            self.assertTrue(a.is_file() and b.is_file())
            self.assertFalse((Path(td)/'evaluation_results.json').exists())
            self.assertFalse((Path(td)/'UAT_Final.xlsx').exists())


if __name__=='__main__':
    unittest.main()
