"""Only the selected LLM classifies actions; Python checks referential integrity.

No network, CodeBuddy CLI, browser, or LLM is called here.
"""
from __future__ import annotations
import sys
import types
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import streamlit
except ImportError:
    sys.modules['streamlit'] = types.ModuleType('streamlit')
from src.uat_chat.intent import validate_intent_plan
from src.uat_chat.actions import plan_demo_tasks

ROWS = [dict(case_id=f'AI-TC-{i:03d}', requirement_id='REQ-002') for i in range(1, 10)]
REQUIREMENTS = ['REQ-001','REQ-002','REQ-003']

def plan(*specs):
    return {'tasks': [dict(action=action, target_case_id=cid, requirement_id=rid,
               instruction='模型确认：'+(cid or rid), uncertain=uncertain, note='')
               for action,cid,rid,uncertain in specs], 'message':'已识别'}

class RealModelSemanticsTests(unittest.TestCase):
    def validate(self, p, text):
        return validate_intent_plan(p, text, ROWS, REQUIREMENTS)

    def test_add_without_keyword_whitelist(self):
        texts = [
            '给我额外生成一条REQ-002的正向测试，内容用中文',
            '补一个 REQ-002 的正向场景',
            '给REQ-002多搞一个通过的案例吧',
            '另外来个 REQ-002 正向用例',
            'REQ-002 再来个正向的，步骤写中文',
            'Generate an additional positive case for REQ-002',
        ]
        p = plan(('add','', 'REQ-002',False))
        for message in texts:
            with self.subTest(message=message):
                tasks, confirm, _ = self.validate(p, message)
                self.assertEqual(tasks[0]['action'], 'add')
                self.assertEqual(tasks[0]['requirement_id'], 'REQ-002')
                self.assertFalse(confirm)

    def test_unrelated_question_is_not_forced_to_create_tasks(self):
        parsed, confirm, message = self.validate(
            {'tasks':[],'message':'这是 REQ-002 的说明'},
            '请解释一下 REQ-002 的正常交易规则')
        self.assertEqual(parsed, [])
        self.assertFalse(confirm)
        self.assertEqual(message, '这是 REQ-002 的说明')
        parsed,_,_ = self.validate({'tasks':[],'message':'第5条覆盖了...'},
                                   '第5条有什么问题?')
        self.assertEqual(parsed, [])

    def test_no_source_language_verb_gates_delete(self):
        for message in ('把 AI-TC-005 去掉', 'REQ-002 的第五条用例不要了'):
            with self.subTest(message=message):
                tasks, confirm, _ = self.validate(plan(('delete','AI-TC-005','',False)), message)
                self.assertEqual(tasks[0]['action'], 'delete')
                self.assertFalse(confirm)

    def test_cannot_edit_or_delete_unknown_case(self):
        with self.assertRaisesRegex(ValueError, '不存在'):
            self.validate(plan(('edit','AI-TC-099','',False)), '把第99条改一下')
        with self.assertRaisesRegex(ValueError, '不存在'):
            self.validate(plan(('delete','AI-TC-005','',False)), '去掉第10条')

    def test_explicit_target_coverage_and_no_substitution(self):
        with self.assertRaisesRegex(ValueError,'漏掉'):
            self.validate(plan(('edit','AI-TC-005','',False)), '修改第5条和第2条')
        with self.assertRaisesRegex(ValueError,'自行增加未指定'):
            self.validate(plan(('edit','AI-TC-005','',False),('edit','AI-TC-007','',False)), '修改第五条')
        tasks,confirm,_ = self.validate(plan(('edit','AI-TC-005','',False),('edit','AI-TC-002','',False)),
                                        '改进第五条并重新生成第二条')
        self.assertEqual(len(tasks),2)
        self.assertFalse(confirm)

    def test_typo_requires_confirmation_regardless_of_model_confidence(self):
        tasks,confirm,_ = self.validate(plan(('edit','AI-TC-009','',False)), '修改第九天')
        self.assertEqual(tasks[0]['target_case_id'],'AI-TC-009')
        self.assertIn('第九天',confirm)
        with self.assertRaisesRegex(ValueError,'当前只有'):
            self.validate(plan(('edit','AI-TC-009','',False)), '修改第十天')

    def test_chat_context_inference_requires_confirmation(self):
        _, confirm, _ = self.validate(plan(('edit','AI-TC-005','',False)), '继续完善刚才那个')
        self.assertIn('确认',confirm)
        _, confirm, _ = self.validate(plan(('add','','REQ-002',False)), '再补一个')
        self.assertIn('Requirement',confirm)

    def test_reference_and_negated_targets_not_mandatory(self):
        tasks,confirm,_ = self.validate(plan(('edit','AI-TC-002','',False)),
                                        '参考第5条，只修改第2条，不要删除第3条')
        self.assertEqual([x['target_case_id'] for x in tasks],['AI-TC-002'])
        self.assertFalse(confirm)
        tasks,confirm,_ = self.validate(plan(('add','','REQ-002',False)),
                                        '按照第5条的格式，额外给REQ-002生成一条')
        self.assertEqual(tasks[0]['action'],'add')
        self.assertFalse(confirm)

    def test_existing_req_cannot_be_swapped(self):
        with self.assertRaisesRegex(ValueError, '不一致'):
            self.validate(plan(('add','','REQ-003',False)), '再给REQ-002做一个')
        with self.assertRaisesRegex(ValueError, '不属于当前 Run'):
            self.validate(plan(('add','','REQ-002',False)), '再给REQ-999做一个')

    def test_chinese_adjacent_explicit_case_id_does_not_trigger_context_confirmation(self):
        tasks,confirm,_ = self.validate(plan(('delete','AI-TC-005','',False)),
                                        '删除AI-TC-005')
        self.assertEqual(tasks[0]['target_case_id'], 'AI-TC-005')
        self.assertFalse(confirm)

    def test_multi_requirement_request_requires_confirmation(self):
        tasks,confirm,_ = self.validate(plan(('add','','REQ-002',False)),
                                        '参考REQ-001，给REQ-002再补一条')
        self.assertEqual(tasks[0]['requirement_id'],'REQ-002')
        self.assertIn('多个 Requirement',confirm)

    def test_mixed_delete_edit_add_are_independent(self):
        p = plan(('edit','AI-TC-005','',False),
                 ('delete','AI-TC-002','',False),
                 ('add','','REQ-002',False))
        tasks,confirm,_ = self.validate(p, '修改第5条，并去掉第2条，再给REQ-002补一条')
        self.assertEqual([t['action'] for t in tasks],['edit','delete','add'])
        self.assertFalse(confirm)

    def test_two_independent_adds_same_requirement_are_allowed(self):
        tasks,confirm,_ = self.validate(plan(('add','','REQ-002',False),('add','','REQ-002',False)),
                                        'REQ-002 再补2个正向场景')
        self.assertEqual(len(tasks), 2)
        self.assertFalse(confirm)

    def test_demo_parser_stays_unchanged(self):
        demo_tasks=plan_demo_tasks('删除第5条，并修改第2条',ROWS)
        self.assertEqual([(x['action'],x.get('target_case_id')) for x in demo_tasks],
                         [('delete','AI-TC-005'),('edit','AI-TC-002')])

if __name__=='__main__':
    unittest.main(verbosity=2)
