"""Deterministic tests for Demo assistant and Demo's Run-scoped persistence.

Run with: python tests/test_demo_assistant.py
This file never invokes CodeBuddy, Streamlit, or LangGraph.
"""
from __future__ import annotations
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.uat_chat import memory
from src.uat_chat.actions import apply_pending, make_pending
from src.uat_chat.demo import generate_demo_reply
from src.uat_chat.workspace import save_workspace, restore_active_workspace, clear_active_workspace

COLS = dict(case_id='Test Case ID', requirement_id='Requirement ID',scenario='Scenario',
    preconditions='Preconditions', test_data='Test Data', steps='Test Steps',
    expected='Expected Result', test_type='Test Type', priority='Priority', review_status='审核状态')


def case(index, rid='REQ-002'):
    return {'Test Case ID':f'AI-TC-{index:03d}', 'Requirement ID':rid,
        'Scenario':f'第{index}条场景', 'Preconditions':'员工已登录',
        'Test Data':'{}', 'Test Steps':'打开记录\n查询',
        'Expected Result':'只显示自己的数据', 'Test Type':'Positive',
        'Priority':'High', '审核状态':'待审核', '_选择':False}


def table(rows):
    result=[]
    for n,r in enumerate(rows,1):
        result.append({'number':n, 'case_id':r['Test Case ID'],
            'requirement_id':r['Requirement ID'], 'scenario':r['Scenario'],
            'preconditions':r['Preconditions'], 'test_data':r['Test Data'],
            'test_steps':r['Test Steps'], 'expected_result':r['Expected Result'],
            'test_type':r['Test Type'], 'priority':r['Priority']})
    return result


class DemoAssistantTests(unittest.TestCase):
    def test_two_turn_draft_confirmation_and_isolation(self):
        rows=[case(n) for n in range(1,7)]
        first=generate_demo_reply(user_text='修改第5条的测试步骤', rows=table(rows))
        self.assertEqual(first['target_case_id'],'AI-TC-005')
        self.assertEqual(first['action'],'edit')
        pending=make_pending(first,rows,COLS,['REQ-002'])
        self.assertEqual(rows[4]['Test Steps'],'打开记录\n查询')  # no early mutation
        follow=generate_demo_reply(user_text='再补充前置条件，不要修改测试步骤',
              rows=table(rows),pending=pending)
        self.assertEqual(follow['action'],'edit')
        self.assertEqual(follow['target_case_id'],'AI-TC-005')
        self.assertEqual(len(follow['case']['test_steps']),3)
        self.assertEqual(len(follow['case']['preconditions']),2)
        updated, cid, _ = apply_pending(make_pending(follow,rows,COLS,['REQ-002']),
                  rows,COLS,'MANUAL-TC-001')
        self.assertEqual(cid,'AI-TC-005')
        self.assertNotEqual(updated[4]['Test Steps'],rows[4]['Test Steps'])
        self.assertEqual(updated[3],rows[3])
        self.assertEqual(updated[5],rows[5])

    def test_demo_add_and_ambiguity(self):
        rows=[case(1,rid='REQ-001'),case(2)]
        result=generate_demo_reply(user_text='根据 REQ-002 新增一条 Case',rows=table(rows))
        self.assertEqual(result['action'],'add')
        self.assertEqual(result['case']['requirement_id'],'REQ-002')
        pending=make_pending(result,rows,COLS,['REQ-001','REQ-002'])
        updated,cid,_=apply_pending(pending,rows,COLS,'MANUAL-TC-001')
        self.assertEqual(cid,'MANUAL-TC-001')
        self.assertEqual(len(updated),3)
        self.assertEqual(len(rows),2)
        invalid=generate_demo_reply(user_text='修改第9条', rows=table(rows))
        self.assertEqual(invalid['action'],'reply')
        no_target=generate_demo_reply(user_text='帮我修改测试步骤',rows=table(rows))
        self.assertEqual(no_target['action'],'reply')
        save=generate_demo_reply(user_text='保存',rows=table(rows),pending=pending)
        self.assertEqual(save['action'],'reply')
        # Deleted every current row: use the immutable Demo fixture only for
        # proposing a new draft, not as an automatic undelete mechanism.
        after_delete=generate_demo_reply(user_text='根据 REQ-002 新增一条 Case',
            rows=[],reference_rows=table(rows))
        self.assertEqual(after_delete['action'],'add')
        self.assertEqual(after_delete['case']['requirement_id'],'REQ-002')

    def test_demo_memory_and_page_restore(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            first=root/'data'/'output'/'runs'/'demo_one'
            second=root/'data'/'output'/'runs'/'demo_two'
            for d in (first,second):
                d.mkdir(parents=True)
                (d/'experiment_config.json').write_text(json.dumps({'run_id':d.name,'demo_mode':True}),encoding='utf-8')
                (d/'UAT_Final.xlsx').write_bytes(b'fixture')
            st={'demo_mode':True,'last_run_status':'success',
                'last_run_summary':{'pipeline_completed':True,'run_id':'demo_one',
                    'run_output_dir':str(first),'final_excel_file':str(first/'UAT_Final.xlsx')},
                'review_uat_rows':[case(1)],'review_requirement_ids':['REQ-002']}
            memory.add_message(first,'user','修改第1条')
            self.assertIsNotNone(save_workspace(root,st))
            reopened={}
            self.assertTrue(restore_active_workspace(root,reopened))
            self.assertTrue(reopened['demo_mode'])
            self.assertEqual(reopened['review_uat_rows'][0]['Scenario'],'第1条场景')
            self.assertEqual(memory.list_messages(first)[0]['content'],'修改第1条')
            self.assertFalse(memory.list_messages(second))
            reopened['review_uat_rows']=[]
            self.assertIsNotNone(save_workspace(root,reopened))
            after_delete={}
            self.assertTrue(restore_active_workspace(root,after_delete))
            self.assertEqual(after_delete['review_uat_rows'],[])
            self.assertEqual(len(memory.list_messages(first)),1)
            clear_active_workspace(root)
            self.assertFalse(restore_active_workspace(root,{}))
            self.assertTrue((first/'uat_chat'/'chat_history.db').is_file())

    def test_real_run_cannot_fake_demo(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            actual=root/'data'/'output'/'runs'/'normal'
            actual.mkdir(parents=True)
            (actual/'experiment_config.json').write_text(json.dumps({'run_id':'normal','model':'glm-5.3'}),encoding='utf-8')
            (actual/'UAT_Final.xlsx').write_bytes(b'fixture')
            st={'demo_mode':True,'last_run_summary':{'pipeline_completed':True,
                'run_id':'normal','run_output_dir':str(actual),'final_excel_file':str(actual/'UAT_Final.xlsx')}}
            self.assertIsNone(save_workspace(root,st))

if __name__=='__main__':
    unittest.main(verbosity=2)
