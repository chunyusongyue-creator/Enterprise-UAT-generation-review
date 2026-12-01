"""History picker regression without a Streamlit server or AI network calls."""
from __future__ import annotations
import json
import ast
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from openpyxl import Workbook

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.uat_chat.archive import list_recent_successful_runs
from src.uat_chat.workspace import (save_workspace, read_run_workspace,
                                    restore_active_workspace, clear_active_workspace)


def make_run(root:Path, name:str, *, manifest:bool=False, rows=2):
    run = root/'data'/'output'/'runs'/name
    run.mkdir(parents=True)
    w=Workbook()
    s=w.active
    s.append(['Test Case ID','Requirement ID','Scenario','Test Steps','Expected Result'])
    for i in range(rows):
        s.append([f'AI-TC-{i+1:03d}','REQ-001',f'Scenario {i+1}',f'Step {i+1}','OK'])
    w.save(run/'UAT_Final.xlsx')
    if manifest:
        (run/'experiment_config.json').write_text(json.dumps({
            'run_id':name,'model':'glm-5.3',
            'generator_prompt_version':'H2',
            'demo_mode':False,
        }),encoding='utf-8')
    return run


def state_for(run:Path, marker:str):
    return {
       'demo_mode':False,
       'last_run_status':'success',
       'last_run_summary': {
           'pipeline_completed':True,'run_id':run.name,
           'run_output_dir':str(run),
           'final_excel_file':str(run/'UAT_Final.xlsx'),
           'final_test_case_count':2,
       },
       '_uat_review_initialized':True,
       'review_uat_rows':[{'Test Case ID':'AI-TC-001',
                           'Requirement ID':'REQ-001','Scenario':marker}],
       'review_requirement_ids':['REQ-001'],
    }


class HistoricalFullWorkspaceTests(unittest.TestCase):
    def test_legacy_without_chat_restores_and_can_be_edited_persistently(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            run=make_run(root,'20261001_120000',manifest=False)
            self.assertEqual([r.run_id for r in list_recent_successful_runs(root/'data'/'output'/'runs')], [run.name])
            snap=state_for(run,'manual edit of legacy run')
            self.assertIsNotNone(save_workspace(root,snap))
            self.assertEqual(read_run_workspace(root,run.name)['review_uat_rows'][0]['Scenario'], 'manual edit of legacy run')
            reopened={}
            self.assertTrue(restore_active_workspace(root,reopened))
            self.assertEqual(reopened['review_uat_rows'][0]['Scenario'], 'manual edit of legacy run')
            self.assertFalse((run/'uat_chat'/'chat_history.db').exists())
            self.assertTrue((run/'UAT_Final.xlsx').is_file())

    def test_cannot_read_other_run_snapshot(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            a=make_run(root,'20261001_120000')
            b=make_run(root,'20261002_120000')
            save_workspace(root,state_for(a,'A'))
            self.assertIsNone(read_run_workspace(root,b.name))
            save_workspace(root,state_for(b,'B'))
            self.assertEqual(read_run_workspace(root,a.name)['review_uat_rows'][0]['Scenario'],'A')
            self.assertEqual(read_run_workspace(root,b.name)['review_uat_rows'][0]['Scenario'],'B')
            forged=json.loads((a/'uat_chat'/'workspace_state.json').read_text())
            forged['run_id']=b.name
            (b/'uat_chat'/'workspace_state.json').write_text(json.dumps(forged))
            self.assertIsNone(read_run_workspace(root,b.name))
            self.assertEqual(read_run_workspace(root,a.name)['review_uat_rows'][0]['Scenario'],'A')

    def test_invalid_manifest_is_rejected(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            run=make_run(root,'20261001_120000',manifest=True)
            self.assertIsNotNone(save_workspace(root,state_for(run,'A')))
            self.assertEqual(read_run_workspace(root,run.name)['review_uat_rows'][0]['Scenario'],'A')
            (run/'experiment_config.json').write_text(json.dumps({'run_id':'another_run'}))
            self.assertIsNone(read_run_workspace(root,run.name))
            clear_active_workspace(root)
            self.assertFalse(restore_active_workspace(root,{}))

    def test_app_routes_history_selection_to_original_review_and_download(self):
        code=(Path(__file__).resolve().parents[1]/'app.py').read_text(encoding='utf-8')
        # 历史下拉框列出全部 Run（含失败/未生成 Final），只读且不调用模型。
        self.assertIn('list_all_runs(RUNS_DIR, limit=40)',code)
        self.assertIn('_uat_render_failed_history_details(record)',code)
        self.assertIn('_restore_selected_history_run(record)',code)
        self.assertIn('render_persistent_uat_table()',code)
        self.assertIn('render_last_run_summary()',code)
        self.assertIn('st.download_button(',code)
        self.assertNotIn('_render_recent_generated_cases_readonly()',code)
        self.assertIn('_uat_history_selected_changed',code)
        ast.parse(code)

if __name__=='__main__': unittest.main()
