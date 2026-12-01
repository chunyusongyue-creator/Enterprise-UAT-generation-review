# -*- coding: utf-8 -*-
"""独立、离线的历史预览/取消生成/切换编辑专项检查。

Run: python check_uat_history_navigation.py
只执行提取出的安全状态函数，使用模拟 Streamlit 和模拟取消器；
不调用真实 API、不启用 Streamlit、不触碰真实 Runs、历史聊天或 Excel。
"""
from __future__ import annotations
import ast
from pathlib import Path
import types
import unittest

ROOT = Path(__file__).resolve().parent
APP = ROOT / 'app.py'
CODE = APP.read_text(encoding='utf-8-sig')
TREE = ast.parse(CODE)


def source_fn(name):
    matches = [x for x in TREE.body if isinstance(x, ast.FunctionDef) and x.name == name]
    if len(matches) != 1:
        raise AssertionError(f'期望仅一个顶级函数 {name}，实际有 {len(matches)} 个')
    return ast.get_source_segment(CODE, matches[0])


def load_fn(name, globals_):
    node = next(x for x in TREE.body if isinstance(x, ast.FunctionDef) and x.name == name)
    module = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
    exec(compile(module, f'<synthetic:{name}>', 'exec'), globals_)
    return globals_[name]


class State(dict):
    def __getattr__(self, key):
        return self[key]


class HistoryNavigationTests(unittest.TestCase):
    def test_01_source_compiles(self):
        compile(CODE, str(APP), 'exec')

    def test_02_click_generate_keeps_expanded_history_and_selection(self):
        state = State({
            '_uat_history_panel_open': True,
            'uat_chat_history_run_picker': '20260101_111111',
            'last_run_summary': {'run_id': '20260102_222222', 'pipeline_completed': True},
            'review_uat_rows': [{'Test Case ID': 'SAMPLE-OLD'}],
            'last_run_status': 'success',
            'review_editor_version': 7,
        })
        calls=[]
        env={'st':types.SimpleNamespace(session_state=state),
             '_uat_checkpoint':lambda: calls.append('checkpoint'),
             '_uat_clear_active_workspace':lambda root: calls.append('clear_workbench_pointer'),
             '_uat_clear_active_job':lambda root: calls.append('clear_completed_job_pointer'),
             '_UAT_PROJECT_ROOT':'FAKE_ROOT'}
        load_fn('_uat_prepare_for_new_generation_click',env)()
        self.assertEqual(state['_uat_history_panel_open'],True)
        self.assertEqual(state['uat_chat_history_run_picker'],'20260101_111111')
        self.assertIsNone(state['last_run_summary'])
        self.assertEqual(state['last_run_status'],'running')
        self.assertEqual(state['review_uat_rows'],[])
        self.assertEqual(state['review_editor_version'],8)
        self.assertEqual(calls[0],'checkpoint')

    def test_03_manual_open_without_selection_stays_open(self):
        state=State({'_uat_history_panel_open':True,'review_editor_version':0})
        env={'st':types.SimpleNamespace(session_state=state),
             '_uat_checkpoint':lambda:None,
             '_uat_clear_active_workspace':lambda root: None,
             '_uat_clear_active_job':lambda root:None,
             '_UAT_PROJECT_ROOT':'FAKE_ROOT'}
        load_fn('_uat_prepare_for_new_generation_click',env)()
        self.assertTrue(state['_uat_history_panel_open'])
        self.assertNotIn('uat_chat_history_run_picker',state)

    def test_04_full_run_completes_without_history_reset(self):
        code=source_fn('_uat_recover_detached_job')
        for marker in ('_uat_history_panel_open',"'uat_chat_history_run_picker'",'_uat_history_picker_reset'):
            self.assertNotIn(marker,code)
        self.assertIn('_uat_clear_active_job(PROJECT_ROOT)',code)

    def test_05_history_selection_is_fragment_local(self):
        self.assertRegex(CODE,r'@st\.fragment\s+def _uat_render_history_preview_only\(')
        history=source_fn('_render_historical_uat_cases_and_chats')
        self.assertIn('_uat_render_readonly_history_details(record)',history)
        self.assertIn('return \'preview\'',history)
        self.assertIn('keep_picker_open = has_historical_workbench or has_picker_selection', history)
        self.assertIn("uat_history_panel_toggle", history)
        self.assertIn("'_uat_history_panel_open'", history)

    def test_06_edit_button_available_while_generation_running(self):
        history=source_fn('_render_historical_uat_cases_and_chats')
        self.assertIn('✏️ 修改历史',history)
        self.assertNotIn('disabled=is_generating',history)
        self.assertIn('_uat_cancel_for_explicit_history_edit()',history)
        self.assertIn('_restore_selected_history_run(record)',history)
        self.assertLess(history.index('_uat_cancel_for_explicit_history_edit()'),
                        history.index('_restore_selected_history_run(record)'))

    def test_07_invalid_selected_history_cannot_cancel_job(self):
        history=source_fn('_render_historical_uat_cases_and_chats')
        self.assertLess(history.index('_uat_verified_folder_id(RUNS_DIR, record.run_dir.resolve())'),
                        history.index('_uat_cancel_for_explicit_history_edit()'))
        self.assertIn('not record.final_excel.is_file()',history)

    def test_08_cancellation_stops_actual_processes_not_just_pointer(self):
        fn=source_fn('_uat_cancel_for_explicit_history_edit')
        self.assertIn('_uat_stop_all_generation_tasks(PROJECT_ROOT)',fn)
        self.assertIn('_uat_read_active_job(PROJECT_ROOT)',fn)
        self.assertNotIn('subprocess.Popen(',fn)
        self.assertNotIn('st.rerun()',fn)

    def test_09_cancellation_isolated_to_project_and_preserves_chat(self):
        state=State({'_uat_pending_pipeline_execute':'new',
                     '_uat_clean_generation_view_ready':True,
                     '_uat_live_generation_config':{'model':'SYNTHETIC'},
                     '_uat_live_generation_started_at':'fake',
                     '_uat_live_estimate_key':'x', '_uat_live_estimate_range':(1,2),
                     '_uat_history_panel_open':True,
                     'uat_chat_history_run_picker':'FAKE-OLD',
                     'last_run_summary':{'run_id':'CURRENT-PLACEHOLDER'},
                     'review_uat_rows':[{'Test Case ID':'FAKE-CASE'}]})
        events=[]
        env={'st':types.SimpleNamespace(session_state=state),
             'PROJECT_ROOT':'FAKE_ROOT',
             '_uat_stop_all_generation_tasks':lambda root:(events.append(('stop',root)) or 3),
             '_uat_read_active_job':lambda root:(events.append(('verify',root)) or None)}
        result=load_fn('_uat_cancel_for_explicit_history_edit',env)()
        self.assertEqual(result,3)
        self.assertEqual([event[0] for event in events],['stop','verify'])
        for key in ('_uat_pending_pipeline_execute','_uat_clean_generation_view_ready',
                    '_uat_live_generation_config','_uat_live_generation_started_at',
                    '_uat_live_estimate_key','_uat_live_estimate_range'):
            self.assertNotIn(key,state)
        self.assertTrue(state['_uat_history_panel_open'])
        self.assertEqual(state['uat_chat_history_run_picker'],'FAKE-OLD')
        self.assertEqual(state['review_uat_rows'],[{'Test Case ID':'FAKE-CASE'}])

    def test_10_failed_termination_blocks_switch_and_keeps_pending(self):
        state=State({'_uat_pending_pipeline_execute':'resume'})
        def fail(root): raise RuntimeError('FAKE: no permission')
        env={'st':types.SimpleNamespace(session_state=state),
             'PROJECT_ROOT':'FAKE_ROOT','_uat_stop_all_generation_tasks':fail,
             '_uat_read_active_job':lambda root:None}
        with self.assertRaisesRegex(RuntimeError,'no permission'):
            load_fn('_uat_cancel_for_explicit_history_edit',env)()
        self.assertEqual(state['_uat_pending_pipeline_execute'],'resume')

    def test_11_still_running_after_termination_blocks_switch(self):
        state=State({'_uat_pending_pipeline_execute':'new'})
        env={'st':types.SimpleNamespace(session_state=state),
             'PROJECT_ROOT':'FAKE_ROOT','_uat_stop_all_generation_tasks':lambda root:1,
             '_uat_read_active_job':lambda root:{'status':'running'}}
        with self.assertRaisesRegex(RuntimeError,'尚未确认停止'):
            load_fn('_uat_cancel_for_explicit_history_edit',env)()
        self.assertIn('_uat_pending_pipeline_execute',state)

    def test_12_verified_history_restore_remains_run_scoped(self):
        body=source_fn('_restore_selected_history_run')
        for part in ('_uat_verified_folder_id(RUNS_DIR, run_path)',
                     "manifest.get('run_id')", 'read_run_workspace(PROJECT_ROOT, fixed_run_id)',
                     'run_path / \'uat_chat\' / \'case_workspace.json\'',
                     "summary['_uat_history_selection'] = True"):
            self.assertIn(part,body)
        self.assertIn('if job and job.get(\'status\') in (\'starting\', \'running\')',body)

    def test_13_after_switch_chat_uses_archived_model_prompt(self):
        body=source_fn('_render_run_scoped_chat_assistant')
        self.assertIn('run_manifest(run_path)',body)
        self.assertIn('_uat_verified_folder_id(RUNS_DIR, run_path)',body)
        self.assertIn("model=config.get('model','')",body)
        self.assertIn("version=config.get('generator_prompt_version','')",body)
        self.assertIn('AI Chat 暂不可操作',body)

    def test_14_new_success_chat_still_current_run_not_preview(self):
        body=source_fn('_render_historical_uat_cases_and_chats')
        self.assertIn('selected_is_active_history',body)
        self.assertIn('_uat_render_readonly_history_details(record)',body)
        self.assertIn('_uat_render_current_run_results()',body)
        self.assertIn("summary['_uat_history_selection'] = True",source_fn('_restore_selected_history_run'))
        self.assertIn("if not (st.session_state.get('last_run_summary') or {}).get('_uat_history_selection')",CODE)

    def test_15_only_explicit_edit_forces_full_page_refresh(self):
        history=source_fn('_render_historical_uat_cases_and_chats')
        self.assertIn('st.rerun()',history)
        self.assertIn('st.rerun(scope=\'fragment\')',history) # folder rename remains fragment-local
        self.assertIn('st.session_state[\'_uat_history_panel_open\'] = True',history)
        self.assertNotIn('process.wait(',history)

    def test_16_active_run_generation_is_nonblocking(self):
        body=source_fn('_uat_launch_nonblocking_generation')
        self.assertIn('_uat_launch_job(PROJECT_ROOT, command, env',body)
        self.assertNotIn('_iter_process_output(',body)
        self.assertNotIn('process.wait(',body)
        self.assertIn('@st.fragment(run_every=1)',CODE)

    def test_17_same_model_and_excel_formats_preserved(self):
        code=source_fn('_uat_launch_nonblocking_generation')
        self.assertIn("'UAT_CODEBUDDY_MODEL': selected_generation_model",code)
        self.assertIn("'--generator-version', generator_prompt_version",code)
        self.assertNotIn('UAT_Final.xlsx',source_fn('_uat_cancel_for_explicit_history_edit'))
        self.assertNotIn('chat_history.db',source_fn('_uat_cancel_for_explicit_history_edit'))

    def test_18_rename_and_duplicates_remain_guarded(self):
        history=source_fn('_render_historical_uat_cases_and_chats')
        self.assertIn("if selected in duplicate_lookup:",history)
        self.assertIn('重命名历史文件夹',history)
        self.assertIn('st.session_state.pop(\'_uat_history_index_cache\', None)',history)

    def test_19_background_stop_is_project_scoped_and_no_other_app_kill(self):
        # Capture nested function source without executing PowerShell.
        text=CODE
        self.assertIn('def _uat_stop_all_generation_tasks(project_root):',text)
        self.assertIn('str(project_root / "ai_main.py")',text)
        self.assertIn('"pipeline_worker.py"',text)
        self.assertIn('command_line',text)
        self.assertIn('remaining = list_owned_processes()',text)
        self.assertNotIn('taskkill /IM python.exe',text)

    def test_20_upload_preserves_existing_history_preview(self):
        code=source_fn('_uat_detach_previous_run_for_new_upload')
        self.assertIn("'_uat_history_panel_open': history_panel_was_open",code)
        self.assertIn("st.session_state.get('uat_chat_history_run_picker')",code)
        # 上传新文件不再重置/收起历史下拉框：自动收起机制已删除。
        self.assertNotIn("'_uat_history_picker_reset'",code)

    def test_21_real_stop_function_mock_windows_process_tree(self):
        """Emulate Windows CIM/taskkill with a temporary FAKE status archive."""
        import json
        import os
        import re
        import tempfile
        from datetime import datetime
        import types
        root_node = [x for x in ast.walk(TREE) if isinstance(x,ast.FunctionDef)
                     and x.name == '_uat_stop_all_generation_tasks']
        self.assertEqual(len(root_node),1)
        with tempfile.TemporaryDirectory(prefix='synthetic_history_stop_') as temp:
            root=Path(temp)
            own_cmd=str(root/'src'/'uat_chat'/'pipeline_worker.py').replace('/','\\')
            status=(root/'data'/'output'/'pipeline_jobs'/'fakejob'/'status.json')
            status.parent.mkdir(parents=True,exist_ok=True)
            status.write_text(json.dumps({'status':'running','job_id':'FAKE'}),encoding='utf-8')
            log=status.with_name('pipeline.log')
            log.write_text('FAKE LOG; NEVER DELETE',encoding='utf-8')
            fake_running={111:{'ProcessId':111,'CommandLine':f'python.exe -u "{own_cmd}"'},
                          222:{'ProcessId':222,'CommandLine':'python.exe some_unrelated_script.py'}}
            calls=[]
            def fake_run(args,**kwargs):
                if args[0]=='powershell.exe':
                    return types.SimpleNamespace(stdout=json.dumps(list(fake_running.values())),
                                                 returncode=0,stderr='')
                if args[0]=='taskkill':
                    calls.append(int(args[args.index('/PID')+1]))
                    fake_running.pop(calls[-1],None)
                    return types.SimpleNamespace(stdout='',stderr='',returncode=0)
                raise AssertionError('unexpected fake command')
            real_os=__import__('os')
            env={'os':types.SimpleNamespace(name='nt',replace=real_os.replace,getpid=real_os.getpid),
                 'Path':Path,'json':json,'re':re,'datetime':datetime,
                 'time':types.SimpleNamespace(sleep=lambda duration:None),
                 'subprocess':types.SimpleNamespace(run=fake_run,CREATE_NO_WINDOW=0,TimeoutExpired=TimeoutError),
                 '_uat_clear_active_job':lambda root:calls.append('clear_active_pointer')}
            node=ast.fix_missing_locations(ast.Module(body=[root_node[0]],type_ignores=[]))
            exec(compile(node,'<synthetic-windows-stop>','exec'),env)
            stopped=env['_uat_stop_all_generation_tasks'](root)
            self.assertEqual(stopped,1)
            self.assertEqual(calls,[111,'clear_active_pointer'])
            record=json.loads(status.read_text(encoding='utf-8'))
            self.assertEqual(record['status'],'cancelled')
            self.assertEqual(record['return_code'],-1)
            self.assertEqual(log.read_text(encoding='utf-8'),'FAKE LOG; NEVER DELETE')
            self.assertIn(222,fake_running)  # unrelated process never killed

    def test_22_chat_edit_guard_rechecks_active_run_id(self):
        body=source_fn('_uat_chat_callbacks')
        self.assertIn("active_summary = st.session_state.get('last_run_summary')",body)
        self.assertIn("str(active_summary.get('run_id') or '')",body)
        self.assertIn("str(locked.get('run_id') or '')",body)
        self.assertIn("AI Chat 目标 Run 已切换或正在生成",body)

    def test_23_denied_process_scan_does_not_block_idle_project(self):
        """A restricted token (no WMI/CIM) must not freeze an idle project.

        The real failure was: Get-CimInstance -> '拒绝访问' in a sandboxed
        terminal, so the edit-history button always aborted even though every
        job record was finished. The scan may only stay mandatory when a job
        still claims to be running.
        """
        node=[x for x in ast.walk(TREE) if isinstance(x,ast.FunctionDef)
              and x.name=='_uat_stop_all_generation_tasks']
        self.assertEqual(len(node),1)
        body=ast.get_source_segment(CODE,node[0])
        self.assertIn('jobs_marked_running()',body)
        self.assertIn('_ProcessScanDenied',body)
        self.assertLess(body.index('except _ProcessScanDenied'),
                        body.index('_uat_clear_active_job(project_root)'))
        self.assertIn('"starting", "running"',body)

        denied=('Get-CimInstance : 拒绝访问\n所在位置 行:1 字符: 88\n'
                '+ CategoryInfo : PermissionDenied: (:) [Get-CimInstance], CimException')
        calls=[]
        def fake_run(args,**kwargs):
            if args[0]=='powershell.exe':
                return types.SimpleNamespace(stdout='',stderr=denied,returncode=1)
            raise AssertionError('must not kill anything without a process list')
        env={'os':__import__('os'),'Path':Path,'json':__import__('json'),
             're':__import__('re'),'datetime':__import__('datetime').datetime,
             'time':types.SimpleNamespace(sleep=lambda duration:None),
             'subprocess':types.SimpleNamespace(run=fake_run,CREATE_NO_WINDOW=0,
                                                TimeoutExpired=TimeoutError),
             '_uat_clear_active_job':lambda root:calls.append('clear_active_pointer')}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node[0]],type_ignores=[])),
                     '<synthetic-denied-stop>','exec'),env)
        # Path that does not exist: no job archive, so nothing can be running.
        stopped=env['_uat_stop_all_generation_tasks'](ROOT/'__synthetic_absent_project__')
        self.assertEqual(stopped,0)
        self.assertEqual(calls,['clear_active_pointer'])


if __name__ == '__main__':
    print('OFFLINE/SYNTHETIC only — no real Run, API, history or process is touched.')
    unittest.main(verbosity=2)
