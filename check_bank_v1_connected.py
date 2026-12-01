# -*- coding: utf-8 -*-
"""Independent BANK_V1 wiring smoke check; does not run actual DeepSeek or touch historical Runs.

Put next to app.py/ai_main.py/bank_uat and run: python check_bank_v1_connected.py
"""
from __future__ import annotations
import ast
import dataclasses
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def text(name):
    return (ROOT/name).read_text(encoding='utf-8-sig')


class FakeClient:
    def __init__(self):
        self.timeout=37
        self.prompts=[]
        self.schemas=[]
    def generate_structured(self,prompt,schema):
        self.prompts.append(prompt)
        self.schemas.append(schema)
        return {'test_cases': [
            {'test_case_id':'T-01','requirement_id':'REQ-1',
             'test_data':'金额: 30','expected_result':'交易成功'},
        ]}


class TestWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=text('app.py')
        cls.main=text('ai_main.py')
        ast.parse(cls.app); ast.parse(cls.main)

    def test_01_ui_has_explicit_separate_toggle(self):
        self.assertIn('uat_bank_v1_enabled',self.app)
        self.assertIn('uat_bank_v1_react_enabled',self.app)
        self.assertIn('UAT_BANK_V1_ENABLED',self.app)
        self.assertIn('UAT_BANK_V1_REACT_ENABLED',self.app)

    def test_02_no_unconditional_bank_v1_switch(self):
        self.assertIn('bank_v1_enabled = os.environ.get("UAT_BANK_V1_ENABLED", "0") == "1"',self.main)
        self.assertIn('selected_generation_model == "deepseek-v4.1-flash"', self.main)
        self.assertIn('if bank_v1_enabled:', self.main)

    def test_03_planner_actually_used_before_graph(self):
        self.assertLess(self.main.index('bank_v1_plan = prepare_bank_v1('),
                        self.main.index('    graph = build_uat_workflow('))
        self.assertIn('BankV1GeneratorClient(',self.main)
        self.assertIn('BankV1ReviewerClient(',self.main)
        self.assertIn('BoundedBankReAct(',self.main)

    def test_04_generator_validator_runs_but_benchmark_is_evaluation_only(self):
        self.assertIn('initial_validation.json',self.main)
        self.assertIn('final_validation.json',self.main)
        self.assertNotIn('compare_groups(',self.main)
        self.assertNotIn('benchmark_candidate_final.json',self.main)
        self.assertNotIn('write_comparison(',self.main)
        self.assertIn('_bank_eval_report_for_run(', text('evaluation_app.py'))

    def test_05_file_prompt_logs_present(self):
        self.assertIn('[Pipeline Files]',self.main)
        self.assertIn('[Pipeline Prompts]',self.main)

    def test_06_requirement_wins_and_original_schema_unchanged(self):
        from bank_uat.integration import prepare_bank_v1, BankV1GeneratorClient
        requirements=[{'requirement_id':'REQ-1','description':'转账最低金额为人民币50元。'}]
        with tempfile.TemporaryDirectory(prefix='bank_v1_wiring_') as td:
            plan=prepare_bank_v1(requirements,run_dir=td)
            self.assertEqual(plan['mock_conflicts'][0]['resolution'],'REQUIREMENT_WINS')
            client=FakeClient()
            wrapper=BankV1GeneratorClient(client,plan,run_dir=td)
            schema={'type':'object','properties':{'test_cases':{'type':'array'}}}
            result=wrapper.generate_structured('原始 Generator Prompt',schema)
            self.assertEqual(result['test_cases'][0]['test_case_id'],'T-01')
            self.assertEqual(client.schemas,[schema]); self.assertEqual(wrapper.timeout,37)
            wrapper.timeout=39
            self.assertEqual(client.timeout,39)
            self.assertIn('BANK_V1 RISK SCENARIO PLAN',client.prompts[0])
            self.assertIn('原始 Generator Prompt',client.prompts[0])
            report=json.loads((Path(td)/'bank_v1/latest_generator_check.json').read_text(encoding='utf-8'))
            self.assertEqual(report['counts']['FAIL'],1)

    def test_07_runtime_requirement_prompt_provenance_and_timeout(self):
        from bank_uat.integration import BankV1AuditClient
        f=FakeClient()
        wrapper=BankV1AuditClient(f,'AI Requirement Enhancement')
        wrapper.timeout=88
        self.assertEqual(f.timeout,88)
        wrapper.generate_structured('原始语义增强 Prompt',{'type':'object'})
        self.assertEqual(f.prompts,['原始语义增强 Prompt'])

    def test_08_reviewer_reference_does_not_mutate_schema(self):
        from bank_uat.integration import BankV1ReviewerClient,save_bank_v1_json
        with tempfile.TemporaryDirectory(prefix='bank_v1_review_') as td:
            save_bank_v1_json(Path(td)/'bank_v1/latest_generator_check.json',
                              {'counts':{'FAIL':1,'PASS':0},'case_results':[]})
            f=FakeClient()
            w=BankV1ReviewerClient(f,td)
            schema={'type':'object','properties':{'review':{'type':'string'}}}
            w.generate_structured('Reviewer 原始检查 Prompt',schema)
            self.assertEqual(f.schemas,[schema])
            self.assertIn('BANK_V1_DETERMINISTIC_VALIDATION',f.prompts[0])

    def test_09_testcase_dataclass_conversion(self):
        from bank_uat.integration import bank_v1_case_records
        @dataclasses.dataclass
        class Case:
            requirement_id:str
            test_case_id:str
            expected_result:str
        result=bank_v1_case_records([Case('REQ-1','TC-1','拒绝')])
        self.assertEqual(result[0]['test_case_id'],'TC-1')

    def test_11_three_model_prompt_families_preserved(self):
        # 版本列表来自 model_registry 单一来源，不再在 app.py 里硬编码。
        self.assertIn('get_generator_prompt_versions(', self.app)
        self.assertIn('AITestCaseGeneratorH2DeepSeek', self.main)
        self.assertIn('AITestCaseGeneratorH3GLM53', self.main)
        self.assertIn('AITestCaseGeneratorH4', self.main)
        self.assertIn('("hy4-preview", "glm-5.3", "deepseek-v4.1-flash")', self.app)

    def test_12_resume_rejects_model_prompt_or_mode_change(self):
        self.assertIn('续跑的模型 / Backend / Prompt 版本 / BANK_V1 / ReAct',self.main)
        self.assertIn('不能以不同模型 / Generator Prompt 版本继续同一 Run',self.app)

    def test_14_original_prompt_logging_forwards_without_mutation(self):
        tree = ast.parse(self.main)
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                   and node.name == '_PipelinePromptAuditClient')
        namespace = {'selected_generation_model': 'glm-5.3', 'generator_prompt_version': 'H3'}
        exec(compile(ast.Module(body=[cls], type_ignores=[]), 'isolated_prompt_audit.py', 'exec'), namespace)
        client = FakeClient()
        wrapper = namespace['_PipelinePromptAuditClient'](client, 'Generator')
        original = '原始 H3 prompt 不做修改'
        schema = {'type': 'object'}
        wrapper.generate_structured(original, schema)
        self.assertEqual(client.prompts, [original])
        self.assertEqual(client.schemas, [schema])
        wrapper.timeout = 49
        self.assertEqual(client.timeout, 49)

    def test_13_bank_benchmark_outputs_separate_from_100_point_rules(self):
        eval_app=text('evaluation_app.py')
        self.assertIn('bank_benchmark_results.json',eval_app)
        self.assertIn('bank_benchmark_results.csv',eval_app)
        self.assertIn('🏦 5. 银行专项 Benchmark（可选）',eval_app)
        self.assertIn('BANK_RISK_GOLD_V1',text('bank_uat/evaluation_benchmark.py'))

    def test_10_generator_prompt_sources_unmodified_by_bank(self):
        main=self.main
        self.assertIn('GeneratorClass.SYSTEM_PROMPT',main)
        self.assertIn('generator_prompt_version',main)
        self.assertIn('"bank_v1_enabled": bank_v1_enabled',main)


if __name__=='__main__':
    print('BANK_V1 wired smoke check: mock API only, synthetic rules only, no real Runs modified.')
    ok=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(TestWiring))
    sys.exit(0 if ok.wasSuccessful() else 1)
