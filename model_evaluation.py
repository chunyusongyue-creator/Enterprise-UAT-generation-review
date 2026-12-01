import streamlit as st
import pandas as pd
from src.model_evaluation.model_evaluation_engine import ModelEvaluationEngine

st.set_page_config(page_title='Model Evaluation', layout='wide')
st.title('Model Evaluation · 模型综合评估')
st.caption('直接上传文件，读取历史 Test Case 语义评分 + Python 工程指标；不调用任何大模型。')

st.markdown('**统一比较基准**')
req_count=st.number_input('共同原始 Requirement 数量（所有模型使用相同分母）',min_value=1,max_value=10000,value=20,step=1)

runs=[]
for i in range(1,4):
    with st.expander(f'Run {i} · 上传模型文件',expanded=(i==1)):
        model_name=st.text_input('模型 / Prompt 名称（可留空）',key=f'model_name_{i}')
        ev=st.file_uploader('evaluation_results.json（必需：已有的 Case 评分）',type=['json'],key=f'ev_{i}')
        uat=st.file_uploader('UAT Final（必需：XLSX / JSON）',type=['xlsx','json'],key=f'uat_{i}')
        usage=st.file_uploader('codebuddy_usage_run.jsonl（可选：请上传生成阶段日志）',type=['jsonl'],key=f'usage_{i}')
        timing=st.file_uploader('agent_timing_run.jsonl（可选）',type=['jsonl'],key=f'timing_{i}')
        plan=st.file_uploader('generation_plan.json（可选：用于核验 Gap Handling）',type=['json'],key=f'plan_{i}')
        if ev is not None or uat is not None:
            if ev is not None and uat is not None:
                runs.append({'run':i,'model':model_name.strip() or f'Model {i}',
                             'model_label':model_name.strip() or f'Model {i}', 'evaluation_results':ev,'uat_file':uat,
                             'usage_log':usage,'timing_log':timing,'generation_plan':plan})
            else:
                st.warning('这一组需要同时上传 evaluation_results.json 和 UAT Final。')

DIMENSIONS={
    'semantic_quality':'Semantic Quality（已有案例语义评分）',
    'coverage':'Coverage（需求覆盖）',
    'traceability':'Traceability（可追溯性）',
    'completeness':'Completeness（字段完整性）',
    'scenario_diversity':'Scenario Diversity（场景多样性）',
    'gap_handling':'Gap Handling（需求缺口处理）',
    'efficiency':'Efficiency（Token / 时间）',
    'reliability':'Reliability（运行可靠性）',
}

def fmt(value):
    return 'N/A' if value is None else f'{float(value):.2f}'

if st.button('Calculate Model Score',type='primary'):
    if not runs:
        st.error('请至少上传一个模型的 evaluation_results.json 和 UAT Final。')
    else:
        engine=ModelEvaluationEngine(requirement_count=int(req_count))
        outcomes=[]
        for r in runs:
            try:
                score=engine.evaluate_run(r)
            except Exception as exc:
                st.error(f"Run {r['run']} 读取或评分失败：{exc}")
                continue
            outcomes.append({'name':r['model'],'run':r['run'],'score':score})
        if outcomes:
            st.divider()
            st.subheader('Evaluation Result' if len(outcomes)==1 else 'Model Comparison')
            if len(outcomes)>1:
                rubrics={tuple(x['score']['details']['semantic']['rubrics'][0]) if len(x['score']['details']['semantic']['rubrics'])==1 else ('mixed',) for x in outcomes}
                if len(rubrics)>1:
                    st.warning('不同 Run 使用的 Test Case 评分标准版本不一致，语义评分不能直接公平比较。')
                st.caption('每列对应一个 Run；数字为已获得的加权分数。未提供证据的指标标为 N/A，不推断满分。')
            rows=[('Final Score / 100',lambda x:fmt(x['final_score'])),
                  ('已核验权重 / 100',lambda x:f"{x['scored_weight']}/100"),
                  ('Cases Loaded',lambda x:str(x['case_count'])),
                  ('Requirements Covered',lambda x:f"{x['requirement_covered_count']}/{x['requirement_count']}")]
            rows += [(f'{label}（满分 {engine.weights[key]}）',lambda x,k=key:fmt(x['weighted_scores'][k]))
                      for key,label in DIMENSIONS.items()]
            columns={}
            for item in outcomes:
                label=f"Model {item['run']}"
                if item['name'] != label: label += f" · {item['name']}"
                columns[label]=[getter(item['score']) for _,getter in rows]
            matrix=pd.DataFrame({'评分项目':[name for name,_ in rows],**columns})
            if len(outcomes)==1:
                x=outcomes[0]['score']
                st.metric('Final Score',f"{x['final_score']:.2f} / 100")
                matrix=matrix.iloc[1:].reset_index(drop=True)
            st.dataframe(matrix,hide_index=True,use_container_width=True)
            if any(x['score']['score_is_provisional'] for x in outcomes):
                st.warning('部分模型的 Gap / Efficiency / Reliability 缺少有效证据，当前总分为已证实得分（未评分项目不会自动补满），属于暂定结果。补齐证据后再正式排名。')
            with st.expander('评分来源与诊断明细',expanded=False):
                for item in outcomes:
                    st.markdown(f"**Model {item['run']} · {item['name']}**")
                    details=item['score']['details']
                    sem=details['semantic']
                    st.write(f"语义质量：按 Requirement 等权平均 {fmt(sem['semantic_requirement_macro'])} /100；匹配评分的案例 {sem['matched_scored_cases']}/{item['score']['case_count']}；Case 均分 {fmt(sem['semantic_case_mean'])}")
                    eff=details['efficiency']
                    st.write('效率：',f"Tokens: {eff.get('total_tokens','N/A')}; Calls: {eff.get('usage_call_count','N/A')}; Tokens/Requirement: {eff.get('tokens_per_covered_requirement','N/A')}")
                    if details['semantic']['rubrics']:
                        st.write('评分标准版本：',details['semantic']['rubrics'])
                    if sem.get('rubric_dimensions'):
                        st.dataframe(pd.DataFrame(sem['rubric_dimensions']),hide_index=True,use_container_width=True)
                    for note in details['notes']:
                        st.info(note)
            csv=matrix.to_csv(index=False,encoding='utf-8-sig').encode('utf-8-sig')
            st.download_button('下载模型对比 CSV',data=csv,file_name='model_evaluation_comparison.csv',mime='text/csv')
