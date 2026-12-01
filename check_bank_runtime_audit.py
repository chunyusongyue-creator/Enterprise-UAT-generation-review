# -*- coding: utf-8 -*-
"""BANK_V1: offline regression + read-only audit of one real Run.

Usage:
    python check_bank_runtime_audit.py
    python check_bank_runtime_audit.py --inspect-run 20261106_200426
    python check_bank_runtime_audit.py --live-model deepseek-v4.1-flash

Default tests create only temporary directories; --inspect-run is read-only.
--live-model makes charged real API calls, with a fictitious Requirement only.
"""
from __future__ import annotations
import argparse
import ast
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from bank_uat.integration import prepare_bank_v1, BankV1GeneratorClient, BankV1ReviewerClient
from bank_uat.validation import validate_cases, audit_case_evidence
from bank_uat.planner import render_generator_context
from bank_uat.react import BoundedBankReAct, get_react_model_profile

REQ = {'requirements': [{'requirement_id': 'REQ-001',
        'description': 'The system should create a transfer transaction when a sender initiates an external transfer. Minimum transfer amount is 50 RMB. 最低转账金额为人民币50元。'},
        {'requirement_id': 'REQ-002',
        'description': 'An account should not allow withdrawal when the available balance is insufficient.'}]}
QUOTE = 'The system should create a transfer transaction when a sender initiates an external transfer.'


def row(*, quote='', rid='REQ-001', expected='The system should create a transfer transaction.', amount='50'):
    return {'Test Case ID':'AI-TC-001', 'Requirement ID':rid,
            'Scenario':'Initiate external transfer', 'Test Steps':'Submit transfer of 50 RMB',
            'Test Data':f'amount: {amount}', 'Expected Result':expected,
            **({'evidence_quote':quote} if quote else {})}


class FakeClient:
    def __init__(self):
        self.timeout = 100
        self.calls=[]
    def generate_structured(self,prompt,schema):
        self.calls.append((str(prompt), copy.deepcopy(schema)))
        return {'test_cases':[{'test_case_id':'AI-TC-001', 'requirement_id':'REQ-001',
                               'scenario':'Initiate transfer','test_data':'amount: 50',
                               'expected_result':'success', 'evidence_quote':QUOTE}]}


def fake_react(selected, mode='tools'):
    seen={'requests':[], 'selected':[], 'closed':0}
    config = {'hy4-preview':('hy4-preview','high'),
              'glm-5.3':('glm-5.3','max'),
              'deepseek-v4.1-flash':('deepseek-flash','max')}
    def get_conf(key):
        seen['selected'].append(key)
        return types.SimpleNamespace(provider='offline-'+key, api_model=config[key][0],
                                     base_url='https://fake.invalid/'+key)
    def get_key(key):
        return 'OFFLINE-NOT-A-SECRET-'+key
    class Completion:
        def create(self, **kwargs):
            seen['requests'].append(copy.deepcopy(kwargs))
            number=len(seen['requests'])
            if number==1 and mode!='none':
                name = ('unknown_dangerous_tool' if mode=='invalid' else 'check_explicit_amount_limits')
                tool = types.SimpleNamespace(id='req-1',function=types.SimpleNamespace(
                    name=name,arguments='{"requirement_id":"REQ-001"}'))
                msg=types.SimpleNamespace(content='',reasoning_content='NOT_TO_BE_ARCHIVED',tool_calls=[tool])
                finish='tool_calls'
            else:
                msg=types.SimpleNamespace(content='A brief public note.',reasoning_content='PRIVATE',tool_calls=[])
                finish='stop'
            return types.SimpleNamespace(model=config[selected][0],
                choices=[types.SimpleNamespace(message=msg,finish_reason=finish)],
                usage=types.SimpleNamespace(prompt_tokens=1,completion_tokens=2))
    class OpenAI:
        def __init__(self,**kwargs):
            seen['client_config']=kwargs
            self.chat=types.SimpleNamespace(completions=Completion())
        def close(self):seen['closed']+=1
    mock_registry=types.ModuleType('src.llm.model_registry')
    mock_registry.get_api_model_config=get_conf
    mock_registry.get_api_key=get_key
    with patch.dict(sys.modules, {'openai':types.SimpleNamespace(OpenAI=OpenAI),
                                  'src':types.ModuleType('src'),
                                  'src.llm':types.ModuleType('src.llm'),
                                  'src.llm.model_registry':mock_registry}):
        with contextlib.redirect_stdout(io.StringIO()):
            report=BoundedBankReAct(REQ,max_tool_rounds=3).run(model=selected,max_tokens=1000)
    return report, seen


class IndependentBankRuntimeChecks(unittest.TestCase):
    def test_01_python_sources_parse(self):
        for name in ('ai_main.py','app.py','bank_uat/react.py',
                     'bank_uat/validation.py','bank_uat/planner.py',
                     'bank_uat/integration.py'):
            with self.subTest(name=name):
                ast.parse((ROOT/name).read_text(encoding='utf-8-sig'))

    def test_02_no_explicit_quote_stays_needs_evidence(self):
        r=audit_case_evidence(REQ,[row()])
        self.assertEqual(r['counts']['NEEDS_EVIDENCE'],1)
        self.assertEqual(r['counts']['PASS'],0)
        self.assertIn(r['case_results'][0]['evidence']['mapping_status'],
                      ('CANDIDATE_ONLY','NO_SOURCE_MAPPING'))

    def test_03_exact_supplied_quote_and_source_line(self):
        r=audit_case_evidence(REQ,[row(quote=QUOTE)])
        item=r['case_results'][0]
        self.assertEqual(item['status'],'PASS')
        self.assertEqual(item['evidence']['mapping_status'],'EXACT_QUOTE_VERIFIED')
        self.assertEqual(item['evidence']['source_line'],1)
        self.assertIsNone(item['acceptance_criterion_id'])

    def test_04_invented_quote_fails(self):
        report=audit_case_evidence(REQ,[row(quote='The bank guarantees immediate settlement.')])
        self.assertEqual(report['case_results'][0]['status'],'FAIL')
        self.assertEqual(report['case_results'][0]['evidence']['mapping_status'],'INVALID_SOURCE_QUOTE')

    def test_05_cross_requirement_quote_not_accepted(self):
        r=audit_case_evidence(REQ,[row(quote=QUOTE,rid='REQ-002')])
        self.assertEqual(r['case_results'][0]['status'],'FAIL')

    def test_06_missing_expected_not_passed(self):
        r=audit_case_evidence(REQ,[row(quote=QUOTE,expected='')])
        self.assertEqual(r['case_results'][0]['status'],'NEEDS_EVIDENCE')

    def test_07_no_simulated_thresholds_in_generator(self):
        plan=prepare_bank_v1(REQ)
        prompt=render_generator_context(plan)
        self.assertNotIn('"value":"1000"',prompt)
        self.assertEqual(plan['source_policy'],'REQUIREMENT_WINS')
        for r in plan['requirements']:
            for c in r['scenario_candidates']:
                self.assertIn('status_reason',c)
                if c['status']=='SUPPORTED':
                    self.assertIn(c['evidence_quote'],r['source_text'])

    def test_08_planner_run_local_sidecar(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)
            one,two=p/'RunA',p/'RunB'
            prepare_bank_v1(REQ,run_dir=one)
            self.assertTrue((one/'bank_v1'/'scenario_plan.json').is_file())
            self.assertFalse((two/'bank_v1'/'scenario_plan.json').exists())

    def test_09_generator_forwarded_context_and_schema(self):
        client=FakeClient()
        plan=prepare_bank_v1(REQ)
        schema={'type':'object','properties':{'test_cases':{'type':'array'}}}
        with tempfile.TemporaryDirectory() as temp:
            with contextlib.redirect_stdout(io.StringIO()):
                result=BankV1GeneratorClient(client,plan,run_dir=temp).generate_structured('ORIGINAL',schema)
            self.assertEqual(client.calls[0][1],schema)
            self.assertIn('ORIGINAL',client.calls[0][0])
            self.assertIn('SCENARIO_PLAN_JSON',client.calls[0][0])
            self.assertEqual(len(result['test_cases']),1)
            self.assertTrue((Path(temp)/'bank_v1'/'latest_generator_check.json').is_file())

    def test_10_reviewer_report_is_hint_not_original_case_mutation(self):
        client=FakeClient()
        with tempfile.TemporaryDirectory() as temp:
            bank=Path(temp)/'bank_v1';bank.mkdir()
            (bank/'latest_generator_check.json').write_text(json.dumps({'counts':{'NEEDS_EVIDENCE':1}}),encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                BankV1ReviewerClient(client,temp).generate_structured('REVIEW_ORIGINAL',{'type':'object'})
            self.assertIn('BANK_V1_DETERMINISTIC_VALIDATION',client.calls[0][0])
            self.assertIn('REVIEW_ORIGINAL',client.calls[0][0])

    def test_11_three_models_independent_keys_and_top_efforts(self):
        for model in ('hy4-preview','glm-5.3','deepseek-v4.1-flash'):
            with self.subTest(model=model):
                result,seen=fake_react(model)
                self.assertEqual(result['requested_model'],model)
                self.assertEqual(seen['selected'],[model])
                self.assertEqual(result['verified_tool_observations'],1)
                self.assertEqual(result['tool_actions_executed'],1)
                self.assertIn('OFFLINE-NOT-A-SECRET-'+model,seen['client_config']['api_key'])
                self.assertEqual(seen['requests'][0]['model'],result['api_model'])
                effort=get_react_model_profile(model)['reasoning_effort']
                self.assertEqual(effort,'high' if model=='hy4-preview' else 'max')
                self.assertNotIn('NOT_TO_BE_ARCHIVED',json.dumps(result))
                self.assertEqual(seen['closed'],1)

    def test_12_model_can_respond_without_a_tool(self):
        result,seen=fake_react('deepseek-v4.1-flash',mode='none')
        self.assertEqual(result['status'],'MODEL_RESPONDED_NO_TOOLS')
        self.assertEqual(result['tool_actions_executed'],0)
        self.assertEqual(result['verified_tool_observations'],0)

    def test_13_invalid_tool_is_not_verified(self):
        result,seen=fake_react('glm-5.3',mode='invalid')
        self.assertEqual(result['tool_actions_executed'],1)
        self.assertEqual(result['verified_tool_observations'],0)
        self.assertEqual(result['tool_trace'][0]['observation']['error'],'TOOL_NOT_ALLOWED')

    def test_14_app_reads_real_run_status_not_route_marker_only(self):
        text=(ROOT/'app.py').read_text(encoding='utf-8')
        self.assertIn("react_status.json",text)
        self.assertIn('COMPLETED_WITH_VERIFIED_TOOLS',text)
        self.assertNotIn('"已调用" if _bank_react_lines',text)

    def test_15_ai_main_emits_verifiable_state(self):
        src=(ROOT/'ai_main.py').read_text(encoding='utf-8')
        self.assertIn('STARTED_NOT_YET_VERIFIED',src)
        self.assertIn('COMPLETED_WITH_VERIFIED_TOOLS',src)
        self.assertIn('FAILED_FALLBACK_TO_DETERMINISTIC_PLANNER',src)
        self.assertIn('benchmark=EVALUATION_ONLY',src)
        self.assertNotIn('compare_groups(',src)

    def test_16_posthoc_report_version_bumps_cache(self):
        src=(ROOT/'app.py').read_text(encoding='utf-8')
        self.assertIn('BANK_V1_EVIDENCE_AUDIT_V3',src)
        self.assertIn('audit_case_evidence(requirements',src)
        self.assertIn('original',src.lower())

    def test_17_exact_structured_ac_id_only(self):
        requirement={'requirements':[{'requirement_id':'REQ-001',
            'source_text':'AC-004: The system should reject blocked withdrawals.',
            'acceptance_criteria':[{'id':'AC-004',
                                    'text':'The system should reject blocked withdrawals.'}]}]}
        record=row(quote='The system should reject blocked withdrawals.',
                   expected='The system should reject blocked withdrawals.')
        record['Test Data']=''
        report=audit_case_evidence(requirement,[record])
        self.assertEqual(report['case_results'][0]['acceptance_criterion_id'],'AC-004')

    def test_18_inspect_existing_run_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'data'/'output'/'runs'/'CustomFolder'
            (folder/'bank_v1').mkdir(parents=True)
            (folder/'experiment_config.json').write_text(json.dumps({
                'run_id':'RUN-001','model':'glm-5.3','generator_prompt_version':'H2',
                'bank_v1_enabled':True,'bank_v1_react_enabled':True}),encoding='utf-8')
            (folder/'bank_v1'/'react_status.json').write_text(json.dumps({
                'run_id':'RUN-001','status':'FAILED_FALLBACK_TO_DETERMINISTIC_PLANNER',
                'requested_model':'glm-5.3','error_type':'FakeError'}),encoding='utf-8')
            original_hashes={str(f):hashlib.sha256(f.read_bytes()).hexdigest()
                for f in folder.rglob('*') if f.is_file()}
            globals_before=globals()['ROOT']
            try:
                globals()['ROOT']=root
                output=io.StringIO()
                with contextlib.redirect_stdout(output):
                    code=inspect_run('RUN-001')
                self.assertEqual(code,0)
                self.assertIn('FAILED_FALLBACK_TO_DETERMINISTIC_PLANNER',output.getvalue())
                self.assertIn('glm-5.3',output.getvalue())
            finally:
                globals()['ROOT']=globals_before
            self.assertEqual(original_hashes,{str(f):hashlib.sha256(f.read_bytes()).hexdigest()
                for f in folder.rglob('*') if f.is_file()})

    def test_19_original_initial_final_bytes_never_modified_by_planner(self):
        with tempfile.TemporaryDirectory() as temp:
            run=Path(temp)
            for basename in ('UAT_Initial.xlsx','UAT_Final.xlsx'):
                (run/basename).write_bytes(b'IMMUTABLE-TEST-'+basename.encode())
            before={x:hashlib.sha256((run/x).read_bytes()).hexdigest()
                    for x in ('UAT_Initial.xlsx','UAT_Final.xlsx')}
            prepare_bank_v1(REQ,run_dir=run)
            for x,h in before.items():
                self.assertEqual(hashlib.sha256((run/x).read_bytes()).hexdigest(),h)



class LatestUploadedFiveFilesChecks(unittest.TestCase):
    """Additional regression for the five uploaded source snapshots."""

    def test_20_generator_validator_does_not_pass_posthoc_quote(self):
        # The validator itself must not treat a quote found AFTER generation
        # as though it was supplied by the generator in the 10-column Excel.
        r=validate_cases(REQ,[row()])
        self.assertEqual(r['counts']['PASS'],0)
        self.assertEqual(r['counts']['NEEDS_EVIDENCE'],1)
        case=r['case_results'][0]
        self.assertEqual(case['evidence_provenance'],'POST_HOC_AUTOMATIC')
        self.assertNotEqual(case['evidence']['mapping_status'],'SOURCE_MATCHED')

    def test_21_planner_keeps_pending_reasons_and_source_lines(self):
        from bank_uat.planner import plan_requirements
        req={'requirements':[{'requirement_id':'REQ-001',
            'description':'AC-001: The system should create a transfer transaction.\n'
                          'The sender may initiate an external transfer.'}]}
        plan=plan_requirements(req)
        cases=[r for x in plan['requirements'] for r in x['scenario_candidates']]
        self.assertTrue(cases)
        self.assertTrue(all('status_reason' in x for x in cases))
        self.assertTrue(all('pending_reason' in x for x in cases))
        self.assertTrue(all('evidence_source_line' in x for x in cases))
        # A prior AC from a different clause may not be silently assigned.
        self.assertTrue(all(x['acceptance_criterion_id'] in ('', 'AC-001') for x in cases))

    def test_22_planner_does_not_borrow_previous_unrelated_ac(self):
        from bank_uat.planner import plan_requirements
        req={'requirements':[{'requirement_id':'REQ-001',
            'source_text':'AC-001: Account login must succeed.\n'
                          'When a duplicate transfer is requested the bank should reject duplicates.'}]}
        plan=plan_requirements(req)
        matches=[r for x in plan['requirements'] for r in x['scenario_candidates']
                 if r['risk_id']=='TRANSFER_DUPLICATE']
        self.assertTrue(matches)
        self.assertTrue(all(x.get('acceptance_criterion_id') == '' for x in matches))
        self.assertTrue(any(x.get('evidence_source_line') is not None for x in matches))

    def test_23_app_rejects_cross_model_react_status(self):
        source=(ROOT/'app.py').read_text(encoding='utf-8')
        self.assertIn("experiment_config.json",source)
        self.assertIn("_bank_expected_model",source)
        self.assertIn("ReAct 状态模型与本 Run",source)
        self.assertIn("_allowed_tools",source)
        self.assertIn("_trace_file.is_symlink()",source)
        self.assertIn('_bank_react_label = "无调用证据"',source)

    def test_25_long_verbatim_quote_remains_consistent(self):
        # Verbatim original citations are not discarded for arbitrary length;
        # never show PASS paired with an invalid or fabricated source quote.
        quote='AC-005: The system should create a transfer transaction. ' + 'Audit note. '*120
        requirements={'requirements':[{'requirement_id':'REQ-001','source_text':quote}]}
        case=row(quote=quote)
        audited=audit_case_evidence(requirements,[case])
        checked=audited['case_results'][0]
        self.assertNotEqual(checked['evidence']['mapping_status'],'INVALID_SOURCE_QUOTE')
        if checked['status']=='PASS':
            self.assertEqual(checked['evidence']['mapping_status'],'EXACT_QUOTE_VERIFIED')

    def test_24_no_generator_eval_and_original_review_export_kept(self):
        main=(ROOT/'ai_main.py').read_text(encoding='utf-8')
        app=(ROOT/'app.py').read_text(encoding='utf-8')
        self.assertIn('benchmark=EVALUATION_ONLY',main)
        self.assertIn('UAT_Reviewed_v',app)
        self.assertIn('_generated.xlsx',app)
        self.assertIn('UAT_Initial.xlsx',main)
        self.assertIn('UAT_Final.xlsx',main)


def inspect_run(run_id:str):
    runs=ROOT/'data'/'output'/'runs'
    if not runs.is_dir():
        print('Run folder is absent. Run this inside your Windows project root.')
        return 2
    candidates=[]
    for folder in runs.iterdir():
        if not folder.is_dir() or folder.is_symlink():continue
        conf=folder/'experiment_config.json'
        if not conf.is_file() or conf.is_symlink():continue
        try:
            data=json.loads(conf.read_text(encoding='utf-8-sig'))
            if data.get('run_id')==run_id:candidates.append((folder,data))
        except (OSError,ValueError,TypeError):continue
    if len(candidates)!=1:
        print(f'Run {run_id}: found {len(candidates)} matching manifest folders. '
              'Need exactly one verified identity; no guess or changes made.')
        return 3
    folder,conf=candidates[0]
    print('READ-ONLY Run inspection:',run_id,'folder:',folder.name)
    print('Config: model=',conf.get('model'),'prompt=',conf.get('generator_prompt_version'),
          'bank_v1_enabled=',conf.get('bank_v1_enabled'),
          'react_enabled=',conf.get('bank_v1_react_enabled'))
    bank=folder/'bank_v1'
    for name in ('scenario_plan.json','react_status.json','react_tool_trace.json',
                 'initial_validation.json','final_validation.json',
                 'final_evidence_audit.json'):
        f=bank/name
        if not f.is_file() or f.is_symlink():
            print('MISSING:',name)
            continue
        try:
            doc=json.loads(f.read_text(encoding='utf-8-sig'))
            if name=='react_status.json':
                print('ReAct status:',{k:doc.get(k) for k in ('status','requested_model','requested_effort',
                       'model_turns_used','tool_actions_executed','verified_tool_observations','error_type')})
            elif name=='react_tool_trace.json':
                print('ReAct trace:',{k:doc.get(k) for k in ('status','requested_model','response_model',
                      'model_turns_used','tool_actions_executed','verified_tool_observations')})
            elif name=='scenario_plan.json':
                print('Planner stats:',doc.get('stats',{}))
            else:print(name,'counts:',doc.get('counts',{}))
        except (OSError,ValueError,TypeError):print('CORRUPT:',name)
    interesting=('[BANK_V1][ReAct]','[BANK_V1][Planner]','[BANK_V1][Validator]',
                 '[BANK_V1][Generator]','[BANK_V1][Reviewer]', '[Pipeline Prompts]')
    candidates_logs=[folder/'generation_history'/'pipeline.log',folder/'pipeline.log',folder/'run.log']
    found=False
    for log in candidates_logs:
        if not log.is_file() or log.is_symlink():continue
        found=True
        print('Log source:',log.relative_to(folder))
        lines=log.read_text(encoding='utf-8-sig',errors='replace').splitlines()
        for line in lines[-1500:]:
            if any(tag in line for tag in interesting):
                print('  ',line[:700])
    if not found:print('No run-local full log detected. Inspect the Streamlit complete-generation log.')
    print('No API calls performed and no Run files changed.')
    return 0


def live_react(model:str):
    print('LIVE API test requested; may incur cost. Synthetic requirement only; no real Run touched.')
    profile=get_react_model_profile(model)
    print('Requested model:',model,'highest configured effort:',profile['reasoning_effort'])
    req=[{'requirement_id':'REQ-TEST-001','description':
         'Minimum transfer amount is 50 RMB. The system should reject an external transfer below 50 RMB.'}]
    result=BoundedBankReAct(req,max_tool_rounds=3).run(model=model,max_tokens=8192)
    print('LIVE RESULT:',{key:result.get(key) for key in ('status','requested_model',
          'response_model','model_turns_used','tool_actions_executed','verified_tool_observations')})
    return 0 if result.get('model_turns_used',0)>0 else 4


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='BANK_V1 deterministic, read-only diagnostic')
    parser.add_argument('--inspect-run',help='read-only inspect a verified existing Run ID')
    parser.add_argument('--live-model',choices=['hy4-preview','glm-5.3','deepseek-v4.1-flash'],
                        help='opt-in actual paid API request; only synthetic test text')
    args=parser.parse_args()
    print('BANK_V1 regression: temporary files + mock API only. No real Run modified.')
    suite=unittest.TestSuite([
        unittest.defaultTestLoader.loadTestsFromTestCase(IndependentBankRuntimeChecks),
        unittest.defaultTestLoader.loadTestsFromTestCase(LatestUploadedFiveFilesChecks),
    ])
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():sys.exit(1)
    if args.inspect_run:
        status=inspect_run(args.inspect_run)
        if status:sys.exit(status)
    if args.live_model:sys.exit(live_react(args.live_model))
    print('PASS: offline wiring, evidence conservatism, trace status, model isolation.')
