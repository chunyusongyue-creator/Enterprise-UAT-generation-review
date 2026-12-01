"""Run-scoped, multi-action, reversible Streamlit assistant.

A user's single message may create several independent proposals. No case is
mutated by model output. Explicit '保存' updates only the Run workspace;
Excel export has a distinct button. The history column persists all replies.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from uuid import uuid4

import streamlit as st

from . import memory
from .actions import (make_pending, pending_for_persistent_proposal,
                      plan_tasks, plan_demo_tasks, validate_task_result, explicit_ordinals,
                      row_fingerprint)
from .assistant import generate_reply
from .intent import interpret_real_request


def _assistant_css():
    """A visibly large, fixed robot button and a wide responsive chat workspace.

    Popover DOM nesting varies across Streamlit versions. Apply sizing to the
    actual trigger button *and* its markdown content, so the emoji doesn't stay
    tiny even if the outer circle grows.
    """
    st.markdown('''<style>
    /* Floating entry: the entire circle is clickable, not only the emoji. */
    div[data-testid="stPopover"] {
      position: fixed !important;
      right: 28px !important;
      bottom: 26px !important;
      z-index: 999998 !important;
      width: 74px !important;
      height: 74px !important;
    }
    div[data-testid="stPopover"] > button,
    div[data-testid="stPopover"] > div > button,
    div[data-testid="stPopover"] button[data-testid="stPopoverButton"] {
      width: 72px !important;
      height: 72px !important;
      min-width: 72px !important;
      min-height: 72px !important;
      max-height: 72px !important;
      border-radius: 999px !important;
      background: linear-gradient(145deg, #155E75, #0B354A) !important;
      color: #FFFFFF !important;
      border: 4px solid #FFFFFF !important;
      padding: 0 !important;
      font-size: 40px !important;
      line-height: 1 !important;
      box-shadow: 0 10px 34px rgba(5,40,60,.35) !important;
      display: flex !important;
      align-items: center !important;
      justify-content: center !important;
    }
    div[data-testid="stPopover"] > button p,
    div[data-testid="stPopover"] > button span,
    div[data-testid="stPopover"] > button [data-testid="stMarkdownContainer"],
    div[data-testid="stPopover"] > div > button p,
    div[data-testid="stPopover"] > div > button span,
    div[data-testid="stPopover"] > div > button [data-testid="stMarkdownContainer"],
    div[data-testid="stPopover"] button[data-testid="stPopoverButton"] p,
    div[data-testid="stPopover"] button[data-testid="stPopoverButton"] [data-testid="stMarkdownContainer"] {
      font-size: 40px !important;
      line-height: 1.15 !important;
      margin: 0 !important;
    }
    div[data-testid="stPopover"] > button:hover,
    div[data-testid="stPopover"] > div > button:hover {
      transform: translateY(-2px);
      box-shadow: 0 13px 40px rgba(5,40,60,.48) !important;
    }
    /* Room for original + revised Case details beside conversation history. */
    div[data-testid="stPopoverBody"] {
      width: min(1380px, 96vw) !important;
      min-width: min(980px, 96vw) !important;
      max-width: 96vw !important;
      max-height: 89vh !important;
      overflow-y: auto !important;
      padding: 1rem 1.2rem !important;
      border-radius: 18px !important;
    }
    div[data-testid="stPopoverBody"] div[data-testid="stChatMessage"] {
      padding: .45rem .65rem !important;
      margin-bottom: .5rem !important;
      border-radius: 12px !important;
    }
    div[data-testid="stPopoverBody"] div[data-testid="stChatMessage"] p {
      overflow-wrap: anywhere;
      line-height: 1.55;
    }
    @media (max-width: 750px) {
      div[data-testid="stPopover"] {
        right: 13px !important;
        bottom: 13px !important;
        width: 54px !important;
        height: 54px !important;
      }
      div[data-testid="stPopover"] > button,
      div[data-testid="stPopover"] > div > button,
      div[data-testid="stPopover"] button[data-testid="stPopoverButton"] {
        width: 52px !important;
        height: 52px !important;
        min-width: 52px !important;
        min-height: 52px !important;
        max-height: 52px !important;
        font-size: 30px !important;
      }
      div[data-testid="stPopover"] > button p,
      div[data-testid="stPopover"] > button span,
      div[data-testid="stPopover"] > button [data-testid="stMarkdownContainer"],
      div[data-testid="stPopover"] > div > button p,
      div[data-testid="stPopover"] > div > button span,
      div[data-testid="stPopover"] > div > button [data-testid="stMarkdownContainer"],
      div[data-testid="stPopover"] button[data-testid="stPopoverButton"] p,
      div[data-testid="stPopover"] button[data-testid="stPopoverButton"] [data-testid="stMarkdownContainer"] {
        font-size: 30px !important;
      }
      div[data-testid="stPopoverBody"] {
        width: 96vw !important;
        min-width: 0 !important;
        max-width: 96vw !important;
        padding: .7rem !important;
      }
    }
    /* Three independently animated dots: shown only while CodeBuddy/Demo
       is actually processing a submitted request. It is UI only; no model
       calls, timers or Streamlit session writes are added. */
    @keyframes uatChatDotBounce {
      0%, 65%, 100% { transform: translateY(0) scale(.82); opacity:.44; }
      32% { transform: translateY(-7px) scale(1.08); opacity:1; }
    }
    .uat-chat-working-state {
      pointer-events: none !important;
      height: 0 !important;
      position: relative !important;
      z-index: 1000001 !important;
    }
    .uat-chat-working-dots { display:flex; align-items:center; justify-content:center; gap:7px; }
    .uat-chat-working-dots > i {
      width: 10px; height: 10px; display:block; flex:none;
      background: #147D9D; border-radius:50%;
      animation: uatChatDotBounce 1.08s ease-in-out infinite;
    }
    .uat-chat-working-dots > i:nth-child(2) { animation-delay:.16s; }
    .uat-chat-working-dots > i:nth-child(3) { animation-delay:.32s; }
    /* The indicator always stays on the bottom-right avatar, regardless of
       whether the chat popover is open. Do not move it to the screen center. */
    .uat-chat-working-badge {
      position: fixed !important;
      z-index: 2147483000 !important;
      right: 34px; bottom: 41px; width: 54px; height: 30px;
      border-radius: 99px; display: flex !important;
      visibility: visible !important; opacity: 1 !important;
      align-items: center; justify-content: center;
      background: #fff; box-shadow: 0 2px 11px rgba(0,0,0,.24);
      border: 2px solid #167E9A;
      pointer-events: none !important;
    }
    .uat-chat-working-badge .uat-chat-working-dots { gap: 5px; }
    .uat-chat-working-badge .uat-chat-working-dots > i { width: 7px; height: 7px; }
    @media(max-width:750px) {
      .uat-chat-working-badge { right:18px; bottom:25px; width:45px; height:27px; }
    }
    </style>''', unsafe_allow_html=True)


def _running_dots_html() -> str:
    """A pure browser-side status indicator (three staggered bouncing dots).

    The badge stays in the bottom-right corner regardless of popover state.
    It is only mounted while the assistant is processing a request.
    """
    dots = '<i></i><i></i><i></i>'
    return (
        '<div class="uat-chat-working-state" role="status" '
        'aria-label="AI 正在处理，请稍候">'
        '<div class="uat-chat-working-badge" aria-hidden="true">'
        '<div class="uat-chat-working-dots">' + dots + '</div></div></div>'
    )


def _case_table(rows, columns):
    """Delegate to the shared no-UI implementation (single source of truth)."""
    from .chat_service import case_table
    return case_table(rows, columns)


def _scope_check(run_dir, model, version, demo_mode):
    scope = memory.assert_requested_scope(run_dir, model, version)
    if scope['demo'] != bool(demo_mode):
        raise RuntimeError('Run 模式不匹配：禁止把 Demo 聊天记忆用于真实生成，反之亦然。')
    return scope


def _visible_conversation_messages(messages):
    """Hide redundant saved acknowledgments from chat; never delete audit data.

    The Saved/Undo event, proposal history and JSON export stay intact. This
    only removes legacy UI clutter such as '已保存 AI-TC-005 ... 尚未导出 Excel'.
    """
    def is_saved_notification(msg):
        if msg.get('role') != 'assistant':
            return False
        text = str(msg.get('content') or '').strip()
        return bool(re.match(r'^已保存\s+[^\n；;]+\s*(?:到当前\s*Run|；尚未导出\s*Excel)', text)
                    or (text.startswith('已保存 ') and '尚未导出 Excel' in text))
    return [item for item in messages if not is_saved_notification(item)]


def _history_left(run_dir, widget_prefix, ui_language='中文'):
    en = str(ui_language).lower().startswith('en')
    st.markdown('**📜 Conversation history for this Run**' if en else '**📜 本次 Run 的历史问答**')
    # Filter UI only: full messages and events remain on disk for auditing.
    all_messages = memory.list_messages(run_dir)
    messages = _visible_conversation_messages(all_messages)
    range_labels = (['Last 30', 'Last 100', 'All history'] if en
                    else ['最近30条', '最近100条', '全部历史'])
    view = st.selectbox('History range' if en else '历史问答范围', range_labels,
                        key=f'{widget_prefix}_history_range', label_visibility='collapsed')
    visible = (messages if view==range_labels[2] else messages[-(30 if view==range_labels[0] else 100):])
    with st.container(height=495, border=True):
        if not messages:
            st.info('Questions and answers are preserved here.' if en else '历史问题和回答会在这里持续保存。')
        for item in visible:
            role = 'user' if item['role']=='user' else 'assistant'
            with st.chat_message(role):
                st.write(item['content'])
                st.caption(item['created_at'][:16].replace('T',' '))
    fixed_run_id = memory.run_scope(run_dir)['run_id']
    archive = {'run_id':fixed_run_id,'messages':all_messages,
               'proposals':memory.list_proposals(run_dir,limit=100000),
               'operations':memory.list_events(run_dir,limit=100000)}
    st.download_button('⬇️ Export all chat and operation history (JSON)' if en else '⬇️ 导出全部问答和操作历史（JSON）',
        data=json.dumps(archive,ensure_ascii=False,indent=2).encode('utf-8'),
        file_name=f'{fixed_run_id}_uat_chat_history.json',mime='application/json',
        key=f'{widget_prefix}_history_download',use_container_width=True)


def _proposal_widget(run_dir, p, on_save, on_undo, prefix, ui_language='中文'):
    en = str(ui_language).lower().startswith('en')
    code = p['id'][:8]
    name = p['target_case_id'] if p['action'] in ('edit','delete') else ('New case' if en else '新案例')
    status = ({'draft':'Draft','saved':'Saved','reverted':'Undone','discarded':'Discarded'} if en else
              {'draft':'待保存','saved':'已保存','reverted':'已撤回','discarded':'已放弃'}).get(p['status'],p['status'])
    action_label=({'edit':'Edit','add':'Add','delete':'Delete'} if en else
                  {'edit':'修改','add':'新增','delete':'删除'}).get(p['action'],p['action'])
    with st.expander(f"{status} · {action_label} {name} · {code}", expanded=p['status']=='draft'):
        st.caption(('Original request: ' if en else '原始指令：') + p['question'])
        _review = p.get('_local_review') if isinstance(p, dict) else None
        if isinstance(_review, dict):
            _decision = str(_review.get('decision') or '')
            _labels = {
                'LOCAL_REVIEW_PASSED': 'Local review passed; human save still required (not Official Pass)',
                'LOCAL_REVIEW_NEEDS_EVIDENCE': 'Local review needs evidence/human confirmation; not verified',
                'LOCAL_REVIEW_REJECTED': 'Local review rejected; this draft cannot be saved',
                'LOCAL_REVIEW_TECHNICAL_FAILURE': 'Local review technical failure; no PASS granted',
                'LOCAL_VALIDATION_FAILED_AFTER_RETRY': 'Two generations completed; Python validation still failed; saving is blocked',
            }
            _label = _labels.get(_decision, _decision or 'unreviewed')
            st.caption(('Local review: ' if en else '局部审核：') + _label)
            _source = str(_review.get('source_status') or '')
            if _source:
                st.caption(('Source status: ' if en else '来源状态：') + _source)
            _reviewer = _review.get('reviewer') if isinstance(_review.get('reviewer'), dict) else {}
            if _reviewer.get('summary'):
                st.caption(('Reviewer: ' if en else 'Reviewer 意见：') + str(_reviewer.get('summary'))[:1500])
            if _reviewer.get('issues'):
                st.caption(('Reviewer issues: ' if en else 'Reviewer 问题：') +
                           str(_reviewer.get('issues'))[:1500])
        if p['action']=='delete':
            st.warning((f"Delete {name}? It is removed only after saving; use Undo to restore the original case."
                        if en else f"待确认删除 {name}。点击保存后才会从工作台移除；可用该任务的撤回按钮恢复原案例。"))
            st.write('**Original case snapshot to delete**' if en else '**将删除的原始案例（完整快照）**')
            st.json(p['before'],expanded=False)
        else:
            st.write('**Case draft**' if en else '**案例草稿**')
            st.json(p['case'],expanded=False)
        if p['before'] is not None and p['action']!='delete':
            with st.expander('View the previous version for comparison' if en else '查看保存前的旧版本（可用于比较）'):
                st.json(p['before'],expanded=False)
        if p['status']=='draft':
            a,b=st.columns(2)
            if a.button('✅ Save this draft' if en else '✅ 保存这一条', key=f'{prefix}_save_{p["id"]}', use_container_width=True):
                try:
                    _scope_check(run_dir, *(_current_model_version(run_dir)), memory.run_scope(run_dir)['demo'])
                    case_id, row = on_save(p)
                    memory.set_proposal_status(run_dir,p['id'],expected='draft',status='saved',saved_case_id=case_id,saved_row=row)
                    # Only write the save event to the operation ledger, not
                    # a repetitive '已保存...' message in the conversation.
                    st.rerun()
                except Exception as exc:
                    st.error(('Save failed: ' if en else '保存失败：') + str(exc))
            if b.button('❌ Discard this draft' if en else '❌ 放弃这条草稿', key=f'{prefix}_discard_{p["id"]}', use_container_width=True):
                memory.set_proposal_status(run_dir,p['id'],expected='draft',status='discarded')
                st.rerun()
        elif p['status']=='saved':
            if st.button('↩️ Undo this save' if en else '↩️ 撤回这一条的保存',key=f'{prefix}_undo_{p["id"]}',use_container_width=True):
                try:
                    on_undo(p)
                    memory.set_proposal_status(run_dir,p['id'],expected='saved',status='reverted')
                    memory.add_message(run_dir,'assistant',
                        (f"Undid the {'delete' if p['action']=='delete' else 'edit'} of {p.get('saved_case_id') or name}; other cases are unaffected."
                         if en else f"已撤回 {p.get('saved_case_id') or name} 的{'删除' if p['action']=='delete' else '修改'}操作；其他 Case 不受影响。"))
                    st.rerun()
                except Exception as exc:
                    st.error(('Undo failed: ' if en else '撤回失败：') + str(exc))
        if p['status'] in ('saved','reverted','discarded'):
            if st.button('📋 Reuse this old version as a draft' if en else '📋 把这个旧版本重新作为草稿',key=f'{prefix}_reuse_{p["id"]}',use_container_width=True):
                try:
                    fresh = on_save.prepare_reuse(p)  # callback wired by app.py
                    proposal_id=memory.create_proposal(run_dir,request_id=uuid4().hex,
                        question=(f'Restore version from history {code}' if en else f'从历史 {code} 恢复版本'),pending=fresh)
                    memory.record_event(run_dir,'reused',detail=f'源版本 {code}',proposal_id=proposal_id,
                                        case_id=p.get('target_case_id') or '')
                    st.rerun()
                except Exception as exc:
                    st.error(('Failed to reuse the historical version: ' if en else '复用历史版本失败：') + str(exc))


def _current_model_version(run_dir):
    scope = memory.run_scope(run_dir)
    return scope['model'],scope['version']


def _execute_task_list(*, run_dir, user_text, tasks, current_rows, columns,
                       valid_ids, model, version, demo_mode, demo_reference_rows,
                       ui_language='中文'):
    """Delegate to the shared no-UI orchestration in chat_service."""
    from .chat_service import execute_task_list
    execute_task_list(run_dir=run_dir, user_text=user_text, tasks=tasks,
        current_rows=current_rows, columns=columns, valid_ids=valid_ids,
        model=model, version=version, demo_mode=demo_mode,
        demo_reference_rows=demo_reference_rows, ui_language=ui_language)


def _send_message(*, run_dir, user_text, current_rows, columns, valid_ids,
                  model, version, demo_mode, demo_reference_rows,
                  ui_language='中文'):
    """Delegate to the shared no-UI orchestration in chat_service."""
    from .chat_service import send_message
    send_message(run_dir=run_dir, user_text=user_text,
        current_rows=current_rows, columns=columns, valid_ids=valid_ids,
        model=model, version=version, demo_mode=demo_mode,
        demo_reference_rows=demo_reference_rows, ui_language=ui_language)


def _render_intent_confirmation(*,run_dir,current_rows,columns,valid_ids,
                                model,version,demo_mode,demo_reference_rows,prefix,
                                show_busy=None,hide_busy=None,ui_language='中文'):
    """Explicit approval for typo-inferred real model intent; persisted per Run."""
    saved=memory.get_intent_confirmation(run_dir)
    if not saved:
        return
    en = str(ui_language).lower().startswith('en')
    st.warning('⚠️ The AI detected a possible input error. Confirm the target before a draft is generated.'
               if en else '⚠️ AI 判断到可能的输入错误，先确认目标，才会生成修改草稿。')
    st.caption(saved.get('reason') or ('Please confirm these targets' if en else '请确认以下目标'))
    labels=({'edit':'Edit/regenerate','add':'Add','delete':'Delete'} if en else
            {'edit':'修改/重新生成','add':'新增','delete':'删除'})
    for j,t in enumerate(saved['tasks'],1):
        st.write(f"{j}. {labels.get(t['action'],t['action'])}："
                 f"{t.get('target_case_id') or t.get('requirement_id')}"
                 f"　—　{t.get('text','')}")
    yes,no=st.columns(2)
    if yes.button(('✅ Confirm targets and generate drafts' if en else '✅ 确认这些目标并生成草稿'),key=f'{prefix}_confirm_intent',use_container_width=True):
        try:
            _scope_check(run_dir,model,version,demo_mode)
            if (saved['model'],saved['version'])!=(model,version):
                raise RuntimeError('Model or Generator version changed; send the request again.'
                                   if en else '模型或 Generator 版本发生变化，请重新发送请求。')
            if row_fingerprint(current_rows)!=saved.get('row_fingerprint'):
                raise RuntimeError('The current cases changed; re-enter the request to avoid editing the wrong target.'
                                   if en else '当前案例已发生变化；请重新输入，避免改错位置。')
            memory.set_intent_confirmation(run_dir,None)
            memory.record_event(run_dir,'intent_confirmed',detail=saved['user_text'])
            if show_busy is not None:
                show_busy()
            # Keep the animated avatar badge mounted until Streamlit reruns:
            # clearing it in the same synchronous execution can hide it before
            # the browser has a chance to display the animation.
            _execute_task_list(run_dir=run_dir,user_text=saved['user_text'],
                tasks=saved['tasks'],current_rows=current_rows,columns=columns,
                valid_ids=valid_ids,model=model,version=version,demo_mode=demo_mode,
                demo_reference_rows=demo_reference_rows,
                ui_language=ui_language)
            st.rerun()
        except Exception as exc:
            if hide_busy is not None:
                hide_busy()
            st.error(('Confirmation failed: ' if en else '确认失败：')+str(exc))
    if no.button(('❌ Cancel and re-enter' if en else '❌ 取消，重新输入'),key=f'{prefix}_cancel_intent',use_container_width=True):
        memory.set_intent_confirmation(run_dir,None)
        memory.record_event(run_dir,'intent_cancelled',detail=saved['user_text'])
        memory.add_message(run_dir,'assistant',
            'The previous ambiguous instruction was cancelled; no case was modified.'
            if en else '已取消上一次模糊指令，未修改任何案例。')
        st.rerun()


def render_assistant(*, run_dir, current_rows, columns, known_requirement_ids,
                     model, version, on_save, on_undo, on_export,
                     demo_mode=False, demo_reference_rows=None,
                     floating=True, widget_key=None, ui_language='中文'):
    run_dir=Path(run_dir).resolve()
    en = str(ui_language).lower().startswith('en')
    prefix=widget_key or 'uat_chat_'+memory.run_scope(run_dir)['run_id']
    try:
        _scope_check(run_dir,model,version,demo_mode)
        # Force SQLite to validate the immutable scope before rendering history.
        memory.list_messages(run_dir,limit=1)
        memory.migrate_legacy_pending(run_dir)
    except Exception as exc:
        st.error(('The AI assistant was blocked by the isolation guard: '
                  if en else 'AI 助手被隔离保护拦截：') + str(exc))
        return
    if floating:
        _assistant_css()
    # This slot MUST be outside the popover: it remains visible as a small
    # three-dot badge on the robot when the user closes the popover mid-call.
    busy_slot = st.empty()

    def show_busy():
        busy_slot.markdown(_running_dots_html(), unsafe_allow_html=True)

    def hide_busy():
        busy_slot.empty()

    if floating:
        pane = st.popover('🤖',help=('Open the chat assistant for this Run' if en else '打开本次 Run 的对话式案例助手 / Chat Assistant'))
    else:
        pane = st.container(border=True)
    with pane:
        st.markdown('### 🤖 ' + (
            ('Demo assistant (local simulation)' if demo_mode else 'UAT AI Case Assistant')
            if en else
            ('Demo 案例助手（本地模拟）' if demo_mode else 'UAT AI 案例助手')))
        st.caption(
            (f"🔒 Current Run: {memory.run_scope(run_dir)['run_id']} | Model: {model} | Generator: {version} | History never crosses Runs")
            if en else
            f"🔒 当前 Run：{memory.run_scope(run_dir)['run_id']}　|　模型：{model}　|　Generator：{version}　|　历史绝不跨 Run 读取")
        if demo_mode:
            st.info('Demo uses local simulation only; real mode uses the model and original Generator Prompt bound to this Run.'
                    if en else
                    'Demo 只进行本地模拟；真实模式使用该 Run 最初选定的大模型和原 Generator Prompt。')
        left,right=st.columns([0.78,1.8], gap='medium')
        with left:
            _history_left(run_dir,prefix,ui_language=ui_language)
        with right:
            st.markdown('**📝 Task drafts, save and undo**' if en else '**📝 分任务草稿、保存和撤回**')
            _render_intent_confirmation(run_dir=run_dir,current_rows=current_rows,
                columns=columns,valid_ids=known_requirement_ids,model=model,
                version=version,demo_mode=demo_mode,
                demo_reference_rows=demo_reference_rows,prefix=prefix,
                show_busy=show_busy,hide_busy=hide_busy,ui_language=ui_language)
            st.caption('Add, edit, regenerate or delete; save/undo each draft separately. Saving updates this Run only and does not auto-export Excel.'
                       if en else
                       '支持新增、修改、重生成与删除；每条分别保存或撤回。保存仅更新当前 Run，不自动导出 Excel。')
            proposal_range=st.selectbox('Draft range' if en else '草稿范围',
                ['Last 30' if en else '最近30条',
                 'Last 100' if en else '最近100条',
                 'All history' if en else '全部历史'],
                key=f'{prefix}_proposal_range',label_visibility='collapsed')
            _range_labels = ('Last 30' if en else '最近30条',
                             'Last 100' if en else '最近100条')
            proposal_limit=30 if proposal_range==_range_labels[0] else (100 if proposal_range==_range_labels[1] else 100000)
            proposals=memory.list_proposals(run_dir,limit=proposal_limit)
            with st.container(height=495,border=True):
                if not proposals:
                    st.info('No case drafts yet. Example: edit case 5 and regenerate case 2.' if en else '还没有案例草稿。例：同时修改第5条，并重新生成第2条。')
                for p in proposals:
                    _proposal_widget(run_dir,p,on_save,on_undo,prefix,
                                     ui_language=ui_language)
            file=run_dir/'UAT_Final_Regenerated.xlsx'
            is_latest=bool(file.is_file() and memory.export_fingerprint(run_dir)==row_fingerprint(current_rows))
            if file.is_file() and not is_latest:
                st.warning('The last exported Excel may be older than the latest save/undo. Export again if needed.'
                           if en else
                           '上次导出的 Excel 可能早于最新保存或撤回操作。需要时请点击重新导出。')
            if st.button('📄 Export the currently saved cases to Excel' if en else '📄 手动导出当前已保存案例为 Excel',key=f'{prefix}_export',use_container_width=True):
                try:
                    out=on_export()
                    memory.set_export_fingerprint(run_dir,row_fingerprint(current_rows))
                    memory.record_event(run_dir,'exported',detail=str(out.name))
                    st.success('Exported: '+out.name if en else '导出成功：'+out.name)
                    st.rerun()
                except Exception as exc:
                    st.error('Excel export failed: '+str(exc) if en else 'Excel 导出失败：'+str(exc))
            if file.is_file():
                st.download_button('⬇️ Download last exported Excel' if en else '⬇️ 下载上次导出的 Excel',data=file.read_bytes(),
                    file_name=file.name,mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    key=f'{prefix}_download',use_container_width=True)
            with st.form(key=f'{prefix}_question_form',clear_on_submit=True):
                message=st.text_area('Request / Message' if en else '输入要求 / Message',height=90,
                    placeholder=('Example: edit case 5 steps and regenerate case 2; keep separate versions.' if en else
                                 '例：同时修改第5条的测试步骤，并重新生成第2条；两个都要保留独立版本。'))
                sent=st.form_submit_button(('Send (Demo local simulation)' if demo_mode else 'Send to the selected AI') if en else
                                           ('发送（Demo 本地模拟）' if demo_mode else '发送给选中的 AI'),use_container_width=True)
            if sent and message.strip():
                # Show the bouncing dots on the bottom-right robot avatar.
                # Do not clear the marker before the next rerun; Streamlit
                # otherwise may coalesce the show/hide deltas into no display.
                show_busy()
                try:
                    _send_message(run_dir=run_dir,user_text=message.strip(),current_rows=current_rows,
                        columns=columns,valid_ids=known_requirement_ids,model=model,version=version,
                        demo_mode=demo_mode,demo_reference_rows=demo_reference_rows,
                        ui_language=ui_language)
                except Exception:
                    hide_busy()
                    raise
                st.rerun()
