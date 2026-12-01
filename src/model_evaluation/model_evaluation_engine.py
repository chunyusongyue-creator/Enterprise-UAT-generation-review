"""Deterministic model evaluation based on Streamlit UploadedFile objects.
No network, no LLM. Existing historical semantic evaluation is reused, not rerun.
"""
import json
import math
import re
from collections import defaultdict, Counter
from io import BytesIO
from pathlib import Path
import pandas as pd


_ID_RE = re.compile(r"REQ[-_ ]?\d+", flags=re.I)


def _norm_key(key):
    return re.sub(r"[^a-z0-9]", "", str(key).strip().lower())


def _get(row, *names, default=None):
    if not isinstance(row, dict):
        return default
    mapping = {_norm_key(k): v for k, v in row.items()}
    for name in names:
        v = mapping.get(_norm_key(name))
        if v is not None and str(v).strip() != "":
            return v
    return default


def _ids(v):
    if isinstance(v, list):
        return {r for item in v for r in _ids(item)}
    if v is None:
        return set()
    if isinstance(v, dict):
        return _ids(list(v.values()))
    return {m.group(0).replace('_', '-').replace(' ', '-').upper() for m in _ID_RE.finditer(str(v))}


def _number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def _good(value):
    if value is None or isinstance(value, float) and math.isnan(value):
        return False
    s = str(value).strip().lower()
    return bool(s) and s not in ('none','null','nan','n/a','tbd','待定','待补充')


def _read_bytes(file):
    if file is None:
        return None
    if hasattr(file, 'getvalue'):
        return file.getvalue()
    if isinstance(file, bytes):
        return file
    raise ValueError('请从网页上传文件，不能仅传文件名或本地路径。')


def _json_load(file, label):
    data = _read_bytes(file)
    if data is None:
        return None
    try:
        return json.loads(data.decode('utf-8-sig'))
    except (ValueError, UnicodeError) as e:
        raise ValueError(f'{label} 解析失败：{e}') from e


def _jsonl_load(file, label):
    data = _read_bytes(file)
    if data is None:
        return []
    records = []
    try:
        for lineno, line in enumerate(data.decode('utf-8-sig').splitlines(),1):
            if not line.strip():
                continue
            obj=json.loads(line)
            if not isinstance(obj,dict):
                raise ValueError(f'第 {lineno} 行不是 JSON 对象')
            records.append(obj)
    except (ValueError, UnicodeError) as e:
        raise ValueError(f'{label} 解析失败：{e}') from e
    return records


class ModelEvaluationEngine:
    def __init__(self, standards_path=None, requirement_count=None):
        p=Path(standards_path) if standards_path else Path(__file__).with_name('evaluation_standards.json')
        if not p.is_file():
            raise ValueError(f'评分规则不存在：{p}')
        data=json.loads(p.read_text(encoding='utf-8'))
        self.weights=dict(data['weights'])
        if sum(self.weights.values()) != 100:
            raise ValueError('evaluation_standards.json 中 weights 总和必须为 100。')
        self.requirement_count=int(requirement_count or data.get('requirement_count',0))
        if self.requirement_count <= 0:
            raise ValueError('共同 Requirement 数量必须大于 0。')
        self.eff_ref=data.get('efficiency_references',{})

    def load_uat(self, uploaded_file):
        payload=_read_bytes(uploaded_file)
        if payload is None:
            raise ValueError('缺少 UAT 文件。')
        name=getattr(uploaded_file,'name','uat.json').lower()
        if name.endswith('.xlsx'):
            try:
                sheets=pd.read_excel(BytesIO(payload),sheet_name=None,dtype=object)
            except Exception as e:
                raise ValueError(f'UAT Excel 读取失败：{e}') from e
            # Choose the actual test-case sheet, not RTM, Gap, or instructions.
            for sheet_name,df in sheets.items():
                normalized={_norm_key(x) for x in df.columns}
                if ('testcaseid' in normalized or 'caseid' in normalized) and ('requirementid' in normalized or 'requirementids' in normalized):
                    rows=df.where(pd.notna(df),None).to_dict('records')
                    rows=[x for x in rows if _good(_get(x,'test_case_id','case_id'))]
                    if rows:
                        return rows
            raise ValueError('UAT Excel 未找到含 Test Case ID 和 Requirement ID 的有效案例工作表。')
        elif name.endswith('.json'):
            data=_json_load(uploaded_file,'UAT JSON')
            if isinstance(data,dict):
                for key in ('cases','test_cases','uat_cases','results','testcases'):
                    if isinstance(data.get(key),list):
                        data=data[key]
                        break
            if not isinstance(data,list):
                raise ValueError('UAT JSON 应为案例数组，或包含 cases/test_cases 列表的对象。')
            rows=[x for x in data if isinstance(x,dict) and _good(_get(x,'test_case_id','case_id'))]
            if not rows:
                raise ValueError('UAT JSON 中没有有效的 Test Case ID。')
            return rows
        raise ValueError('UAT 仅支持 XLSX 或 JSON。')

    @staticmethod
    def _eval_rows(evaluation):
        if isinstance(evaluation,list):
            return evaluation
        if isinstance(evaluation,dict):
            for k in ('results','cases','evaluations','case_scores','scores'):
                if isinstance(evaluation.get(k),list):
                    return evaluation[k]
        raise ValueError('evaluation_results.json 未找到案例评分数组。')

    def _semantic(self, rows, cases):
        by_case={}
        rubrics=set()
        for row in rows:
            if not isinstance(row,dict):
                continue
            if str(row.get('score_status','SCORED')).upper() != 'SCORED':
                continue
            case_id=str(_get(row,'case_id','test_case_id',default='')).strip()
            score=_number(_get(row,'percentage'))
            if score is None:
                val=_number(_get(row,'total_score','score'))
                maximum=_number(_get(row,'max_score')) or 100
                score=100*val/maximum if val is not None else None
            if not case_id or score is None or not 0<=score<=100:
                continue
            if case_id in by_case:
                raise ValueError(f'evaluation_results.json 存在重复 Case ID：{case_id}')
            by_case[case_id]=row | {'_normalized_score':score}
            rubrics.add((str(row.get('evaluation_rubric_name','')),str(row.get('evaluation_rubric_version',''))))
        groups=defaultdict(list)
        matched=[]
        mismatch=[]
        rubric_dimensions=defaultdict(list)
        for c in cases:
            cid=str(_get(c,'test_case_id','case_id',default='')).strip()
            if cid in by_case:
                erow=by_case[cid]
                req_uat=_ids(_get(c,'requirement_id','requirement_ids'))
                req_eval=_ids(_get(erow,'requirement_ids','requirement_id'))
                if req_uat and req_eval and not (req_uat & req_eval):
                    mismatch.append(cid)
                    continue
                reqset=req_uat or req_eval
                for req in reqset:
                    groups[req].append(erow['_normalized_score'])
                matched.append(cid)
                for dim in erow.get('dimensions',[]):
                    if isinstance(dim,dict):
                        score=_number(dim.get('score'))
                        maximum=_number(dim.get('max_score'))
                        if score is not None and maximum and maximum>0:
                            rubric_dimensions[str(dim.get('name','Unknown'))].append((score,maximum))
        if not matched:
            raise ValueError('UAT Case ID 与 evaluation_results.json 的 case_id 没有匹配项。请上传同一次 Run 的文件。')
        req_macro=sum(sum(vals)/len(vals) for vals in groups.values())/len(groups) if groups else None
        # Discount unscored/mismatched cases: do not reward a high score on only a small subset.
        match_ratio=len(matched)/len(cases)
        objective_score=req_macro*match_ratio if req_macro is not None else None
        return objective_score, {'semantic_requirement_macro':req_macro,
            'semantic_case_mean':sum(by_case[c]['_normalized_score'] for c in matched)/len(matched),
            'matched_scored_cases':len(matched), 'unmatched_cases':len(cases)-len(matched),
            'id_mismatches':mismatch,'rubrics':sorted(rubrics),'evaluated_requirement_count':len(groups),
            'case_score_coverage':match_ratio*100,
            'rubric_dimensions':[{
                'Dimension':name,
                'Mean Score':round(sum(v for v,_ in arr)/len(arr),2),
                'Max Score':round(sum(m for _,m in arr)/len(arr),2),
                'Mean Percent':round(sum(v/m*100 for v,m in arr)/len(arr),2)
            } for name,arr in rubric_dimensions.items()]}

    def _gap_metric(self, generation_plan, eval_rows, cases):
        gaps=None
        if isinstance(generation_plan,dict):
            g=generation_plan.get('requirement_gaps')
            if isinstance(g,list):
                gaps=g
        if gaps is not None and isinstance(generation_plan,dict):
            plan_total=_number(generation_plan.get('requirement_count'))
            if plan_total is not None and int(plan_total)!=self.requirement_count:
                return None, {'gap_evidence':f'N/A：Generation Plan 需求数 {int(plan_total)} 与共同基准 {self.requirement_count} 不一致'}
        if gaps is None:
            g=[r for r in eval_rows if isinstance(r,dict) and str(r.get('gap_type','')).upper() in ('FULL','FULL_GAP','PARTIAL','PARTIAL_GAP')]
            gaps=g if g else None
        if gaps is None:
            return None, {'gap_evidence':'N/A：未提供可核验的 Gap 记录（推荐上传 generation_plan.json）'}
        if not gaps:
            covered={rid for c in cases for rid in _ids(_get(c,'requirement_id','requirement_ids'))}
            return (100.0 if len(covered)>=self.requirement_count else None), {'gap_records':0, 'gap_evidence':'已确认没有 Gap，且需求覆盖完整' if len(covered)>=self.requirement_count else 'Gap 记录为空且存在未覆盖需求，无法确认缺口处理'}
        confirmed=0
        for g in gaps:
            if not isinstance(g,dict):
                continue
            id_ok=bool(_ids(_get(g,'requirement_id','requirement_ids','id')))
            reason_ok=any(_good(_get(g,k)) for k in ('reason','gap_reason','missing_information','description','details','message','reason_text'))
            scope=str(_get(g,'gap_scope','gap_type','type','status',default='')).lower()
            type_ok=scope in ('full','partial','full_gap','partial_gap')
            gap_ids=_ids(_get(g,'requirement_id','requirement_ids','id'))
            generated={rid for case in cases for rid in _ids(_get(case,'requirement_id','requirement_ids'))}
            full_conflict=scope in ('full','full_gap') and bool(gap_ids & generated)
            confirmed += bool(id_ok and reason_ok and type_ok and not full_conflict)
        return 100*confirmed/len(gaps),{'gap_records':len(gaps),'verified_gap_records':confirmed}

    @staticmethod
    def _model_family(value):
        s=re.sub(r'[^a-z0-9]', '',str(value).lower())
        if 'deepseek' in s: return 'deepseek'
        if 'glm' in s: return 'glm'
        if 'hunyuan' in s or s.startswith('hy4'): return 'hy'
        if 'kimi' in s: return 'kimi'
        if 'claude' in s: return 'claude'
        return None

    def _efficiency(self, usage, covered_count, model_label=None):
        if not usage:
            return None,{'efficiency_evidence':'N/A：缺少生成阶段 token 日志'}
        tokens=0;duration_s=0; tokens_found=0; duration_found=0; model_names=set()
        for row in usage:
            use=row.get('usage',row.get('token_usage',{}))
            if not isinstance(use,dict):
                use={}
            in_t=_number(_get(use,'input_tokens','prompt_tokens'))
            out_t=_number(_get(use,'output_tokens','completion_tokens'))
            if in_t is None and out_t is None:
                in_t=_number(_get(row,'input_tokens','prompt_tokens'))
                out_t=_number(_get(row,'output_tokens','completion_tokens'))
            if in_t is not None or out_t is not None:
                tokens += max(0,in_t or 0)+max(0,out_t or 0)
                tokens_found+=1
            ms=_number(_get(row,'duration_ms','elapsed_ms'))
            sec=_number(_get(row,'duration_seconds','elapsed_seconds'))
            if ms is not None:
                duration_s += max(0,ms)/1000
                duration_found+=1
            elif sec is not None:
                duration_s += max(0,sec)
                duration_found+=1
            mod=_get(row,'model_argument','model')
            if mod: model_names.add(str(mod))
        detail={'usage_call_count':len(usage), 'token_call_count':tokens_found,
            'total_tokens':int(tokens),'usage_duration_seconds':round(duration_s,2) if duration_found else None,
            'usage_models':sorted(model_names),
            'cost_note':'zero/unreported cost field is not proof of free service'}
        expected_family=self._model_family(model_label) if model_label else None
        observed_families={self._model_family(m) for m in model_names}
        observed_families.discard(None)
        if expected_family and observed_families and observed_families != {expected_family}:
            detail['efficiency_evidence']=(f'N/A：当前模型为 {expected_family}，上传日志的模型包含 {sorted(observed_families)}，请上传对应生成模型的日志。')
            return None,detail
        if not tokens_found or tokens <= 0 or covered_count<=0:
            detail['efficiency_evidence']='N/A：无法确定 token 或已覆盖 Requirement 数'
            return None,detail
        tpr=tokens/covered_count
        ref_t=_number(self.eff_ref.get('tokens_per_covered_requirement')) or 8000
        tscore=min(100,100*ref_t/tpr)
        detail['tokens_per_covered_requirement']=round(tpr,2)
        detail['token_efficiency_score']=round(tscore,2)
        if duration_found and duration_s>0:
            spr=duration_s/covered_count
            ref_s=_number(self.eff_ref.get('seconds_per_covered_requirement')) or 90
            sscore=min(100,100*ref_s/spr)
            detail['seconds_per_covered_requirement']=round(spr,2)
            detail['time_efficiency_score']=round(sscore,2)
            token_share=_number(self.eff_ref.get('token_component')) or 0.7
            return tscore*token_share+sscore*(1-token_share),detail
        detail['time_efficiency_score']=None
        return tscore,detail

    def _reliability(self, timing):
        if not timing:
            return None,{'reliability_evidence':'N/A：未提供 agent_timing_run.jsonl'}
        events=0; success=0; fail=0; timeout=0; retry=0
        for row in timing:
            event=str(_get(row,'event','status','result','outcome',default='')).lower()
            s=_get(row,'success','is_success')
            error=_get(row,'error','exception')
            if event or isinstance(s,bool) or _good(error):
                events+=1
            if s is True or event in ('success','succeeded','completed','complete','pass','ok'):
                success+=1
            if s is False or event in ('failed','failure','error','exception') or _good(error):
                fail+=1
            if event in ('timeout','timed_out','hard_timeout') or _get(row,'timed_out','timeout_occurred') is True:
                timeout+=1
            if event in ('retry','retried'):
                retry+=1
            retry_n=_number(_get(row,'retry_count','retries'))
            if retry_n is not None: retry+=max(0,int(retry_n))
        stats={'timing_event_count':len(timing), 'status_observations':events,
            'success_events':success,'failure_events':fail,'timeout_events':timeout,'retry_events':retry}
        if not events:
            stats['reliability_evidence']='N/A：日志缺少明确成功/失败/超时状态'
            return None,stats
        attempts=max(events,1)
        return max(0,100*(1-(fail+timeout+0.25*retry)/attempts)),stats

    def evaluate_run(self, files):
        cases=self.load_uat(files.get('uat_file'))
        case_ids=[str(_get(c,'test_case_id','case_id',default='')).strip() for c in cases]
        if len(case_ids)!=len(set(case_ids)):
            raise ValueError('UAT 存在重复 Test Case ID，无法可靠计分。')
        evaluation=_json_load(files.get('evaluation_results'),'evaluation_results.json')
        if evaluation is None:
            raise ValueError('必须上传已有的 evaluation_results.json。')
        eval_rows=self._eval_rows(evaluation)
        semantic, semstats=self._semantic(eval_rows,cases)
        allreq={req for c in cases for req in _ids(_get(c,'requirement_id','requirement_ids'))}
        trace_valid=0
        bycase={str(_get(r,'case_id','test_case_id')):r for r in eval_rows if isinstance(r,dict)}
        for c in cases:
            cid=str(_get(c,'test_case_id','case_id'))
            cidreq=_ids(_get(c,'requirement_id','requirement_ids'))
            assessed=bycase.get(cid)
            e_ids=_ids(_get(assessed,'requirement_ids','requirement_id')) if assessed else set()
            trace_valid+=bool(cidreq and (not e_ids or cidreq & e_ids))
        completeness_fields=[('scenario',),('preconditions','precondition'),('test_data','testdata'),('test_steps','steps'),('expected_result','expected')]
        completeness=100*sum(sum(_good(_get(c,*aliases)) for aliases in completeness_fields)/len(completeness_fields) for c in cases)/len(cases)
        typelist=[str(_get(c,'test_type','type',default='')).lower() for c in cases]
        counts=Counter(t for raw in typelist for t in ('positive','negative','boundary') if t in raw)
        presence=sum(bool(counts[t]) for t in ('positive','negative','boundary'))
        risky=(counts['negative']+counts['boundary'])/len(cases)
        boundary=counts['boundary']/len(cases)
        diversity=60*presence/3+20*min(1,risky/.35)+20*min(1,boundary/.10)
        plan=_json_load(files.get('generation_plan'),'generation_plan.json')
        gap,gapstats=self._gap_metric(plan,eval_rows,cases)
        usage=_jsonl_load(files.get('usage_log'),'usage log')
        efficiency,effstats=self._efficiency(usage,len(allreq),files.get('model_label'))
        timing=_jsonl_load(files.get('timing_log'),'timing log')
        reliability,relstats=self._reliability(timing)
        metrics={
            'semantic_quality':semantic,
            'coverage':min(100,100*len(allreq)/self.requirement_count),
            'traceability':100*trace_valid/len(cases),
            'completeness':completeness,
            'scenario_diversity':diversity,
            'gap_handling':gap,
            'efficiency':efficiency,
            'reliability':reliability,
        }
        weighted={k:(round(v*self.weights[k]/100,2) if v is not None else None) for k,v in metrics.items()}
        earned=round(sum(v for v in weighted.values() if v is not None),2)
        available_weight=sum(self.weights[k] for k,v in metrics.items() if v is not None)
        notes=[]
        if len(allreq)>self.requirement_count:
            notes.append('已覆盖 Requirement 数量大于设置的共同 Requirement 总数，请核对基准。')
        if semstats['unmatched_cases']:
            notes.append(f"有 {semstats['unmatched_cases']} 条 UAT 未匹配到有效案例评分，语义质量已按匹配率扣减。")
        if len(semstats['rubrics'])>1:
            notes.append('本 Run 内含不同评分规则版本，结果仅供参考。')
        if gap is None: notes.append('Gap Handling 缺乏有效证据，标记 N/A。')
        if effstats.get('usage_models'):
            notes.append('Efficiency 仅适用于生成阶段日志；请核对 usage_models，勿将评分器 Kimi 等调用与被测生成模型的 Token 混合。')
        if efficiency is None: notes.append('Efficiency 缺乏可用生成阶段 token 证据，标记 N/A。')
        if reliability is None: notes.append('Reliability 缺乏可判定的成功/失败证据，标记 N/A。')
        return {
            'final_score':earned,'score_is_provisional':available_weight<100,
            'scored_weight':available_weight,'unscored_weight':100-available_weight,
            'raw_metrics':{k:round(v,2) if v is not None else None for k,v in metrics.items()},
            'weighted_scores':weighted, 'case_count':len(cases),
            'requirement_covered_count':len(allreq),'requirement_count':self.requirement_count,
            'details':{'semantic':semstats,'gap':gapstats,'efficiency':effstats,
                       'reliability':relstats,'scenario_counts':dict(counts),'notes':notes},
        }
