# -*- coding: utf-8 -*-
"""AI-UAT 历史记录专项检查（只读真实项目 + 临时虚拟 Run）。

用法：在包含 app.py / src/ 的项目根目录运行：
    python check_uat_history_safe.py
    python check_uat_history_safe.py --static-only

不会启动 Streamlit，不使用真实 API，不扫描旧 tests/，不修改 data/output/runs。
所有真实重命名/复制/聊天写入仅发生于 tempfile.TemporaryDirectory。
"""
from __future__ import annotations

import ast
import hashlib
import importlib
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
STATIC_ONLY = '--static-only' in sys.argv
if STATIC_ONLY:
    sys.argv.remove('--static-only')


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def source_file():
    path = ROOT / 'app.py'
    if not path.is_file():
        raise AssertionError('请将检查脚本放在项目根目录：应与 app.py 并列。')
    return path.read_text(encoding='utf-8-sig')


def function_block(text, name):
    tree = ast.parse(text)
    matches = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    if len(matches) != 1:
        raise AssertionError(f'在 app.py 中找不到唯一的 {name}() 函数，可能使用了不同的 app.py 版本。')
    lines = text.splitlines(keepends=True)
    node = matches[0]
    return ''.join(lines[node.lineno - 1:node.end_lineno])


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_run(root, run_id='20261101_081001', folder_name=None, model='deepseek-v4.1-flash'):
    folder = root / (folder_name or run_id)
    folder.mkdir(parents=True, exist_ok=False)
    manifest = {
        'run_id': run_id,
        'model': model,
        'generator_prompt_version': 'H2',
        'generator_prompt_sha256': 'a' * 64,
        'llm_backend': 'direct_api',
        'demo_mode': False,
        'input_file_name': 'synthetic_history_check.docx',
    }
    (folder / 'experiment_config.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    (folder / 'Requirements_Base.json').write_text(json.dumps({
        'requirements': [{'requirement_id': 'REQ-001', 'description': '纯虚构需求，仅用于历史检测'}]
    }, ensure_ascii=False), encoding='utf-8')
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = 'UAT'
    ws.append(['Test Case ID', 'Requirement ID', 'Scenario', 'Test Steps', 'Expected Result'])
    ws.append(['TC-SYN-001', 'REQ-001', '纯虚构测试案例', '提交虚构数据', '按虚构需求处理'])
    wb.save(folder / 'UAT_Final.xlsx')
    wb.close()
    return folder


class TestHistoryPageStatic(unittest.TestCase):
    """只读取项目 app.py；验证确定性的页面结构，不能替代浏览器点击。"""

    @classmethod
    def setUpClass(cls):
        cls.source = source_file()
        cls.tree = ast.parse(cls.source)

    def test_01_app_python_syntax(self):
        self.assertTrue(self.source.strip())

    def test_02_normal_results_before_history_selector(self):
        """Validate render order from top-level AST, including fragment wrappers.

        Do not require a literal footer call: newer Streamlit versions route
        normal history viewing through @st.fragment to avoid full-page reruns.
        """
        def calls(node, function_name):
            return any(isinstance(child, ast.Call)
                       and isinstance(child.func, ast.Name)
                       and child.func.id == function_name
                       for child in ast.walk(node))

        nodes = self.tree.body
        current_results = [node for node in nodes if isinstance(node, ast.If)
                           and calls(node, '_uat_render_current_run_results')]
        self.assertEqual(len(current_results), 1,
                         '主页面应恰好存在一次“当前生成结果”的顶层渲染门控。')
        normal = current_results[0]
        gate = ast.get_source_segment(self.source, normal.test) or ''
        self.assertIn('_uat_history_selection', gate,
                      '不能因成功/失败状态隐藏当前生成结果。')
        self.assertNotIn('last_run_status', gate)
        self.assertTrue(any(isinstance(node, ast.Expr)
                            and isinstance(node.value, ast.Call)
                            and isinstance(node.value.func, ast.Attribute)
                            and node.value.func.attr == 'divider'
                            and node.lineno > normal.lineno
                            for node in nodes), '当前结果后应有历史区域分界。')
        history_blocks = [node for node in nodes if isinstance(node, ast.If)
                          and node.lineno > normal.lineno
                          and (calls(node, '_render_historical_uat_cases_and_chats')
                               or calls(node, '_uat_render_history_preview_only'))]
        direct_calls = [node for node in nodes if isinstance(node, ast.Expr)
                        and node.lineno > normal.lineno
                        and calls(node, '_render_historical_uat_cases_and_chats')]
        self.assertTrue(history_blocks or direct_calls,
                        '页面底部必须实际调用历史渲染，而不能只有函数定义。')
        if history_blocks:
            footer = history_blocks[-1]
            self.assertGreater(footer.lineno, normal.end_lineno)
            if calls(footer, '_uat_render_history_preview_only'):
                wrapper = [node for node in nodes
                           if isinstance(node, ast.FunctionDef)
                           and node.name == '_uat_render_history_preview_only']
                self.assertEqual(len(wrapper), 1)
                self.assertTrue(calls(wrapper[0], '_render_historical_uat_cases_and_chats'),
                                '历史 fragment 必须实际渲染历史选择框。')
            else:
                self.assertTrue(calls(footer, '_render_historical_uat_cases_and_chats'))
        else:
            self.assertGreater(direct_calls[-1].lineno, normal.end_lineno)

    def test_03_history_picker_stays_open_after_selection(self):
        block = function_block(self.source, '_render_historical_uat_cases_and_chats')
        for marker in ('uat_chat_history_run_picker', 'has_picker_selection', 'keep_picker_open',
                       "st.session_state['_uat_history_panel_open'] = True", 'st.selectbox('):
            self.assertIn(marker, block, f'未发现保留历史选择框的代码：{marker}')
        self.assertIn('has_historical_workbench or has_picker_selection', block)

    def test_04_history_summary_is_below_same_selector(self):
        block = function_block(self.source, '_render_historical_uat_cases_and_chats')
        self.assertLess(block.find('selected = st.selectbox('),
                        block.find('_uat_render_readonly_history_details(record)'),
                        '历史摘要必须在历史下拉框之后。')
        preview = function_block(self.source, '_uat_render_readonly_history_details')
        self.assertIn('render_last_run_summary(summary_override=summary)', preview)
        self.assertIn('_render_selected_history_original_cases(selected_record=record)', preview)

    def test_05_duplicate_id_only_shows_conflict(self):
        block = function_block(self.source, '_render_historical_uat_cases_and_chats')
        fragment = block[block.find('if selected in duplicate_lookup:'):block.find('record = lookup[selected]')]
        self.assertIn("return 'duplicate'", fragment)
        self.assertNotIn('_uat_render_readonly_history_details', fragment)

    def test_06_rename_widget_not_reassigned_after_creation(self):
        block = function_block(self.source, '_render_historical_uat_cases_and_chats')
        after_input = block.split('new_folder_name = st.text_input(', 1)[1]
        after_input = after_input.split("return 'preview'", 1)[0]
        self.assertNotRegex(after_input, r'st\.session_state\[rename_key\]\s*=',
                            '已创建的文本框 key 不可在同一轮 rerun 中直接赋值。')
        self.assertIn('_uat_rename_history_run_folder(', block)

    def test_07b_reviewed_cases_after_original_preview_with_red_edits(self):
        """已审核案例框必须在原始预览之后，且人工改动要标红。"""
        block = function_block(self.source, '_render_selected_history_original_cases')
        self.assertLess(block.find('本次原始成功生成的 Test Case'),
                        block.find('已保存的审核案例'),
                        '审核案例框必须放在原始预览之后。')
        self.assertIn('_uat_ui_review_diff_table(', block)
        helper = function_block(self.source, '_uat_ui_review_diff_table')
        self.assertIn('已修改', helper)
        self.assertIn('#dc2626', helper)

    def test_07_readonly_history_preview_not_replace_active_run(self):
        block = function_block(self.source, '_uat_render_readonly_history_details')
        self.assertNotIn("st.session_state['last_run_summary'] =", block)
        self.assertIn('summary_override=summary', block)
        picker = function_block(self.source, '_render_historical_uat_cases_and_chats')
        self.assertIn('_uat_render_readonly_history_details(record)', picker)
        # 生成进行中时：历史预览保持只读，只有用户显式点击“修改历史”才会
        # 终止当前生成；代码用显式警告而非按钮禁用来表达这一点。
        self.assertIn('is_generating', picker)
        self.assertIn('生成正在运行：历史可只读查看。', picker)
        self.assertNotIn('disabled=is_generating', picker)


@unittest.skipIf(STATIC_ONLY, '仅运行页面静态检查')
class TestHistoryWithTemporaryRuns(unittest.TestCase):
    """使用真实 src.uat_chat 模块，但测试数据只创建在系统临时目录。"""

    def setUp(self):
        if not (ROOT / 'src' / 'uat_chat').is_dir():
            self.skipTest('未找到 src/uat_chat，无法进行真实模块测试；请放到原项目根目录运行。')
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest('缺少 openpyxl；请先进入你平时运行项目的虚拟环境。')
        self.temp = tempfile.TemporaryDirectory(prefix='uat_history_safe_')
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name) / '虚构项目_仅用于检查'
        self.runs = self.project / 'data' / 'output' / 'runs'
        self.runs.mkdir(parents=True)
        self.rid = '20261101_081001'
        self.initial = make_run(self.runs, self.rid)

    def module(self, name):
        try:
            return importlib.import_module('src.uat_chat.' + name)
        except ImportError as exc:
            self.fail(f'项目模块 src.uat_chat.{name} 无法加载：{exc}')

    def test_08_windows_rename_does_not_change_run_id(self):
        identity = self.module('run_identity')
        before = digest(self.initial / 'experiment_config.json')
        excel = digest(self.initial / 'UAT_Final.xlsx')
        changed = self.initial.rename(self.initial.with_name('手动改名_测试'))
        self.assertEqual(identity.verified_folder_id(self.runs, changed), self.rid)
        self.assertEqual(Path(identity.resolve_run_folder(self.runs, self.rid)).resolve(), changed.resolve())
        self.assertEqual(digest(changed / 'experiment_config.json'), before)
        self.assertEqual(digest(changed / 'UAT_Final.xlsx'), excel)

    def test_09_web_backend_rename_changes_only_folder_name(self):
        workspace = self.module('workspace')
        before = digest(self.initial / 'experiment_config.json')
        excel = digest(self.initial / 'UAT_Final.xlsx')
        changed = Path(workspace.rename_history_run_folder(self.project, self.rid, '网页改名_测试'))
        self.assertTrue(changed.is_dir())
        self.assertEqual(changed.name, '网页改名_测试')
        self.assertFalse(self.initial.exists())
        self.assertEqual(digest(changed / 'experiment_config.json'), before)
        self.assertEqual(digest(changed / 'UAT_Final.xlsx'), excel)
        self.assertEqual(json.loads((changed / 'experiment_config.json').read_text(encoding='utf-8'))['run_id'], self.rid)

    def test_10_history_list_after_windows_rename(self):
        archive = self.module('archive')
        changed = self.initial.rename(self.initial.with_name('直接在Windows改名'))
        items = archive.list_recent_successful_runs(self.runs, limit=20)
        matches = [x for x in items if x.run_id == self.rid]
        self.assertEqual(len(matches), 1, '改名后应仍有且只有 1 条历史记录。')
        self.assertEqual(Path(matches[0].run_dir).resolve(), changed.resolve())

    def test_11_duplicate_run_id_is_diagnostic_not_new_history(self):
        archive = self.module('archive')
        shutil.copytree(self.initial, self.runs / '复制的重复Run')
        duplicates = archive.list_duplicate_run_ids(self.runs)
        self.assertTrue(any(x.run_id == self.rid for x in duplicates), '复制的 Run ID 应被列为重复冲突。')
        items = archive.list_recent_successful_runs(self.runs, limit=20)
        self.assertEqual(len([x for x in items if x.run_id == self.rid]), 1,
                         '重复目录不允许新增第 2 条历史记录。')
        identity = self.module('run_identity')
        matches = [x for x in duplicates if x.run_id == self.rid]
        canonical = matches[0].original_folder
        resolved = identity.resolve_run_folder(self.runs, self.rid)
        self.assertEqual(Path(resolved).resolve(), Path(canonical).resolve())

    def test_12_chat_memory_survives_windows_rename(self):
        memory = self.module('memory')
        assistant = self.module('assistant')
        memory.add_message(self.initial, 'user', '只存在于虚构Run中的第一条聊天')
        changed = self.initial.rename(self.initial.with_name('聊天文件夹改名'))
        self.assertEqual(memory.run_scope(changed)['run_id'], self.rid)
        self.assertEqual(assistant.run_manifest(changed)['run_id'], self.rid)
        messages = memory.list_messages(changed)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]['content'], '只存在于虚构Run中的第一条聊天')

    def test_13_different_runs_do_not_mix_chat(self):
        memory = self.module('memory')
        other = make_run(self.runs, run_id='20261101_081002', model='glm-5.3')
        memory.add_message(self.initial, 'user', '虚构Run A 的消息')
        memory.add_message(other, 'user', '虚构Run B 的消息')
        texts_a = [x['content'] for x in memory.list_messages(self.initial)]
        texts_b = [x['content'] for x in memory.list_messages(other)]
        self.assertEqual(texts_a, ['虚构Run A 的消息'])
        self.assertEqual(texts_b, ['虚构Run B 的消息'])
        with self.assertRaises(RuntimeError):
            memory.assert_requested_scope(other, 'deepseek-v4.1-flash', 'H2')

    def test_14_duplicate_folder_cannot_borrow_chat(self):
        archive = self.module('archive')
        memory = self.module('memory')
        memory.add_message(self.initial, 'user', '只属于原版 Run')
        shutil.copytree(self.initial, self.runs / '第二个重复文件夹')
        conflicts = [x for x in archive.list_duplicate_run_ids(self.runs) if x.run_id == self.rid]
        self.assertTrue(conflicts)
        duplicate = conflicts[0].duplicate_folder
        with self.assertRaises(RuntimeError):
            memory.run_scope(duplicate)
        # 除项目源码缓存外，真实历史文件夹绝不受影响。

    def test_15_manifest_missing_cannot_activate_ai_chat(self):
        assistant = self.module('assistant')
        old = self.runs / '旧版无配置Run'
        old.mkdir()
        with self.assertRaises((RuntimeError, OSError, ValueError)):
            assistant.run_manifest(old)


def main():
    if not (ROOT / 'app.py').is_file():
        print('错误：请将 check_uat_history_safe.py 放在与 app.py 同级的项目根目录。')
        return 2
    print('AI-UAT 历史安全专项检查：不会读取或修改真实历史 Run / Excel / 聊天数据库。')
    print('真实改名、复制和聊天操作只在系统临时目录的虚构 Run 上进行。')
    suite = unittest.TestSuite()
    for cls in (TestHistoryPageStatic, TestHistoryWithTemporaryRuns):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(cls))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1
    if result.skipped:
        print(f'注意：跳过 {len(result.skipped)} 项。SKIP 不等于 PASS，请检查原因。')
    print('页面静态检查不等于浏览器交互验收，需按 README 在网页手动点击验证。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
