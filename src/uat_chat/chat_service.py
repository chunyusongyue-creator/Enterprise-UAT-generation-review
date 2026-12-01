"""UI-free AI Chat orchestration shared by the Streamlit page and FastAPI.

The model call, Local Reviewer, selective repair, proposal persistence and
deterministic Case validation all remain in their existing production modules
(``assistant``, ``intent``, ``actions``, ``memory``, ``local_review``).  This
module only holds the request orchestration that used to live inside
``src/uat_chat/ui.py`` so a second web UI can reuse it without Streamlit.
"""
from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

from . import memory
from .actions import (apply_independent_proposal, make_pending, next_manual_case_id,
                      plan_demo_tasks, plan_tasks, pending_for_persistent_proposal,
                      row_fingerprint, undo_independent_proposal, validate_task_result)
from .assistant import generate_reply
from .intent import interpret_real_request


class ChatError(RuntimeError):
    """A refused chat operation; the message is safe to show to the user."""


def case_table(rows, columns) -> list[dict]:
    listed = []
    for index, row in enumerate(rows, 1):
        item = {"number": index}
        for original, output in (("case_id", "case_id"), ("requirement_id", "requirement_id"),
                                 ("scenario", "scenario"), ("preconditions", "preconditions"),
                                 ("test_data", "test_data"), ("steps", "test_steps"),
                                 ("expected", "expected_result"), ("test_type", "test_type"),
                                 ("priority", "priority")):
            key = columns.get(original)
            item[output] = str(row.get(key, "") if key else "")[:9000]
        listed.append(item)
    return listed


def scope_check(run_dir, model, version, demo_mode):
    scope = memory.assert_requested_scope(run_dir, model, version)
    if bool(scope["demo"]) != bool(demo_mode):
        raise ChatError("Run 模式不匹配：禁止把 Demo 聊天记忆用于真实生成，反之亦然。")
    return scope


def _is_en(ui_language) -> bool:
    return str(ui_language or "").lower().startswith("en")


def _reply_language(user_text, ui_language) -> str:
    """Natural-language reply follows the latest user message, not the web UI."""
    text = str(user_text or "")
    if re.search(r"[\u3400-\u9fff]", text):
        return "zh"
    # Identifiers alone carry no language; use the UI fallback.
    language_text = re.sub(
        r"\b(?:AI|MANUAL|REQ)-?[A-Z0-9:-]+\b", " ", text, flags=re.I)
    if re.search(r"[A-Za-z]", language_text):
        return "en"
    return "en" if _is_en(ui_language) else "zh"


def execute_task_list(*, run_dir, user_text, tasks, current_rows, columns,
                      valid_ids, model, version, demo_mode=False,
                      demo_reference_rows=None, ui_language="中文") -> dict:
    """Apply NO writes: create one persistent human-review proposal per task."""
    scope_check(run_dir, model, version, demo_mode)
    en = _reply_language(user_text, ui_language) == "en"
    reply_language = "en" if en else "中文"
    base = case_table(current_rows, columns)
    open_drafts = [p for p in memory.list_proposals(run_dir) if p["status"] == "draft"]
    if len(tasks) == 1 and tasks[0]["action"] == "auto" and len(open_drafts) > 1:
        message = ("There are multiple pending drafts. Specify which one to continue "
                   "(e.g. \"continue case 5\")." if en else
                   "当前有多条待确认草稿，请明确要继续修改哪一条（如“继续修改第5条”），以免混淆。")
        memory.add_message(run_dir, "assistant", message)
        return {"messages": [message], "drafts": [], "completed": [], "failed": []}
    request_id = uuid4().hex
    completed: list[str] = []
    failed: list[str] = []
    drafts: list[dict] = []
    no_change = False
    for index, task in enumerate(tasks, 1):
        target_id = str(task.get("target_case_id") or "").strip().upper()
        if task["action"] in ("edit", "delete") and target_id:
            try:
                from uat_services import case_meta
                _run_id = str(memory.run_scope(run_dir).get("run_id") or "")
                prohibited = case_meta.is_human_added(_run_id, target_id, current_rows)
            except Exception:  # noqa: BLE001 - do not block on metadata read errors
                prohibited = target_id.startswith("MANUAL-TC-")
            if prohibited:
                failed.append(
                    ("Task %d/%d (%s): Human Added cases cannot be changed by AI."
                     % (index, len(tasks), target_id)) if en else
                    "任务 %d/%d（%s）：人工新增案例禁止 AI 修改或重新生成。"
                    % (index, len(tasks), target_id))
                continue
        selected_pending = None
        if task["action"] == "edit":
            for previous in open_drafts:
                if (previous["action"] == "edit"
                        and previous["target_case_id"] == task["target_case_id"]):
                    selected_pending = previous
                    break
        if (selected_pending is None and task["action"] == "auto"
                and len(tasks) == 1 and len(open_drafts) == 1):
            selected_pending = open_drafts[0]
        if selected_pending is not None:
            pending_target = str(selected_pending.get("target_case_id") or "").upper()
            if pending_target:
                try:
                    from uat_services import case_meta as _case_meta
                    _run_id = str(memory.run_scope(run_dir).get("run_id") or "")
                    pending_human = _case_meta.is_human_added(
                        _run_id, pending_target, current_rows)
                except Exception:  # noqa: BLE001
                    pending_human = pending_target.startswith("MANUAL-TC-")
                if pending_human:
                    failed.append(
                        ("Task %d/%d (%s): Human Added cases cannot be changed by AI."
                         % (index, len(tasks), pending_target)) if en else
                        "任务 %d/%d（%s）：人工新增案例禁止 AI 修改或重新生成。"
                        % (index, len(tasks), pending_target))
                    continue
        pending_context = ({"action": selected_pending["action"],
                            "target_case_id": selected_pending["target_case_id"],
                            "case": selected_pending["case"]}
                           if selected_pending else None)
        try:
            if task["action"] == "delete":
                result = {"action": "delete", "target_case_id": task["target_case_id"],
                          "case": {},
                          "message": ("Delete draft (awaiting confirmation)" if en
                                      else "删除草稿（等待人工确认）")}
            elif demo_mode:
                from .demo import generate_demo_reply
                demo_text = task["text"] if task["action"] != "auto" else user_text
                result = generate_demo_reply(
                    user_text=demo_text, rows=base,
                    history=memory.list_messages(run_dir, limit=12),
                    pending=pending_context, reference_rows=demo_reference_rows)
            else:
                result, _ = generate_reply(
                    run_dir=run_dir, model=model, version=version, user_text=user_text,
                    rows=base, history=memory.list_messages(run_dir, limit=12),
                    pending=pending_context,
                    task=task if task["action"] != "auto" else None,
                    ui_language=reply_language)
                memory.record_invocation(run_dir, model=model, version=version,
                                         user_text=user_text, result=result)
            validate_task_result(task, result, "en" if en else "zh")
            if result.get("_no_change"):
                no_change = True
                completed.append(str(result.get("message") or (
                    "No content change is needed." if en else "当前内容无需修改。")))
                continue
            pending = make_pending(result, current_rows, columns, valid_ids)
            if pending:
                pending = pending_for_persistent_proposal(pending)
                draft_id = memory.create_proposal(run_dir, request_id=request_id,
                                                  question=user_text, pending=pending)
                operation = ({"edit": "Edit", "add": "Add", "delete": "Delete"} if en else
                             {"edit": "修改", "add": "新增", "delete": "删除"})[pending["action"]]
                target = (pending["target_case_id"] if pending["action"] != "add"
                          else pending["case"]["requirement_id"])
                completed.append(
                    ("Task %d/%d: %s %s -> draft %s" % (index, len(tasks), operation, target,
                                                        draft_id[:8]) if en else
                     "任务 %d/%d：%s %s → 待确认草稿 %s" % (index, len(tasks), operation, target,
                                                         draft_id[:8])))
                drafts.append({"proposal_id": draft_id, "action": pending["action"],
                               "target_case_id": target, "case": pending["case"],
                               "local_review": pending.get("_local_review")})
            else:
                completed.append(
                    ("Task %d/%d: %s" % (index, len(tasks), result.get("message") or "Replied")
                     if en else
                     "任务 %d/%d：%s" % (index, len(tasks), result.get("message") or "已回复")))
        except Exception as exc:  # noqa: BLE001 - one task failure must not drop others
            failed.append(
                ("Task %d/%d (%s): %s" % (index, len(tasks),
                                          task.get("target_case_id") or task.get("requirement_id")
                                          or "chat", exc) if en else
                 "任务 %d/%d (%s)：%s" % (index, len(tasks),
                                         task.get("target_case_id") or task.get("requirement_id")
                                         or "对话", exc)))
    failure_note = []
    if failed:
        failure_note = (["The following tasks were not completed; specify them again:"]
                        if en else ["以下任务尚未完成，请重新指定："]) + failed
    summary = "\n".join(completed + failure_note)
    summary = summary or ("No draft was generated." if en else "未生成任何草稿。")
    memory.add_message(run_dir, "assistant", summary)
    return {"messages": [summary], "drafts": drafts, "completed": completed,
            "failed": failed, "no_change": no_change}


def send_message(*, run_dir, user_text, current_rows, columns, valid_ids, model,
                 version, demo_mode=False, demo_reference_rows=None,
                 ui_language="中文", selected_case=None) -> dict:
    """Interpret ALL tasks then create proposals. Demo uses the local parser."""
    scope_check(run_dir, model, version, demo_mode)
    reply_language = _reply_language(user_text, ui_language)
    en = reply_language == "en"
    result: dict = {"messages": [], "drafts": [], "completed": [], "failed": [],
                    "needs_confirmation": None, "rejected": []}
    if memory.get_intent_confirmation(run_dir) is not None:
        message = ("The previous instruction is awaiting confirmation. Confirm or cancel "
                   "it before sending a new task." if en else
                   "上一次指令的理解尚待确认，请先确认或取消，再发送新任务。")
        memory.add_message(run_dir, "assistant", message)
        result["messages"].append(message)
        return result
    memory.add_message(run_dir, "user", user_text)
    if re.search(r"撤回\s*(?:删除|删掉|移除)|undo\s*delete", user_text, re.I):
        message = ("Find the saved Delete task in the right panel and click \"Undo this save\". "
                   "The original case will be restored; Excel is not exported automatically."
                   if en else
                   "请在右侧找到对应“已保存 · 删除”任务并点击「↩️ 撤回这一条的保存」。"
                   "系统会恢复原始 Case，且不会自动导出 Excel。")
        memory.add_message(run_dir, "assistant", message)
        result["messages"].append(message)
        return result
    base = case_table(current_rows, columns)
    if demo_mode:
        try:
            tasks = plan_demo_tasks(user_text, base)
        except Exception as exc:  # noqa: BLE001
            message = ("Unable to decompose the request: " if en else "无法分解操作：") + str(exc)
            memory.add_message(run_dir, "assistant", message)
            result["messages"].append(message)
            return result
        outcome = execute_task_list(
            run_dir=run_dir, user_text=user_text, tasks=tasks,
            current_rows=current_rows, columns=columns, valid_ids=valid_ids,
            model=model, version=version, demo_mode=demo_mode,
            demo_reference_rows=demo_reference_rows, ui_language=reply_language)
        result.update(outcome)
        result["messages"] = outcome.get("messages", [])
        return result
    try:
        tasks, confirmation, message, raw = interpret_real_request(
            run_dir=run_dir, model=model, version=version, user_text=user_text,
            rows=base, history=memory.list_messages(run_dir, limit=12),
            valid_requirement_ids=valid_ids, partial=True,
            selected_case=selected_case)
        memory.record_invocation(run_dir, model=model, version=version,
                                 user_text=user_text,
                                 result={"kind": "intent_interpretation", "result": raw})
    except Exception as exc:  # noqa: BLE001
        message = ("AI intent parsing failed; unable to identify the task: " if en else
                   "AI 意图解析调用失败，无法识别任务：") + str(exc)
        memory.add_message(run_dir, "assistant", message)
        result["messages"].append(message)
        return result
    report = raw.get("_partial_validation", {}) if isinstance(raw, dict) else {}
    rejected = list(report.get("rejected") or [])
    needs_confirmation = list(report.get("needs_confirmation") or [])
    if not report and confirmation:
        needs_confirmation, tasks = tasks, []
    if tasks:
        outcome = execute_task_list(
            run_dir=run_dir, user_text=user_text, tasks=tasks,
            current_rows=current_rows, columns=columns, valid_ids=valid_ids,
            model=model, version=version, demo_mode=demo_mode,
            demo_reference_rows=demo_reference_rows, ui_language=ui_language)
        for key in ("drafts", "completed", "failed"):
            result[key] = outcome.get(key, [])
        result["messages"].extend(outcome.get("messages", []))
    if rejected:
        message = ((("The following tasks were not executed (valid tasks are unaffected):\n" if en
                     else "以下任务未执行（不影响其他有效任务）：\n")
                    + "\n".join("• " + str(reason) for reason in rejected)))
        memory.add_message(run_dir, "assistant", message)
        result["messages"].append(message)
        result["rejected"] = rejected
    if needs_confirmation:
        memory.set_intent_confirmation(run_dir, {
            "user_text": user_text, "tasks": needs_confirmation,
            "row_fingerprint": row_fingerprint(current_rows),
            "reason": confirmation or ("Please confirm these targets" if en else "请确认这些目标"),
            "model": model, "version": version})
        message = ((("The following tasks require confirmation before a draft is generated: "
                     if en else "以下任务需要你确认后才会生成草稿：")
                    + (confirmation or ("Please confirm the case targets" if en else "请确认案例目标"))
                    + (" Other valid tasks were processed separately." if en
                       else "。其他明确有效的任务已经单独处理。")))
        memory.add_message(run_dir, "assistant", message)
        result["messages"].append(message)
        result["needs_confirmation"] = {"reason": confirmation, "tasks": needs_confirmation}
    if not tasks and not needs_confirmation and not rejected:
        message = message or ("Specify a case to add, edit or delete." if en
                              else "请明确要新增、修改或删除的案例。")
        memory.add_message(run_dir, "assistant", message)
        result["messages"].append(message)
    return result


def confirm_intent(*, run_dir, current_rows, columns, valid_ids, model, version,
                   demo_mode=False, demo_reference_rows=None, ui_language="中文") -> dict:
    saved = memory.get_intent_confirmation(run_dir)
    if not saved:
        raise ChatError("没有待确认的指令。")
    en = _is_en(ui_language)
    scope_check(run_dir, model, version, demo_mode)
    if (saved.get("model"), saved.get("version")) != (model, version):
        raise ChatError("Model or Generator version changed; send the request again."
                        if en else "模型或 Generator 版本发生变化，请重新发送请求。")
    if row_fingerprint(current_rows) != saved.get("row_fingerprint"):
        raise ChatError("The current cases changed; re-enter the request to avoid editing "
                        "the wrong target." if en else
                        "当前案例已发生变化；请重新输入，避免改错位置。")
    memory.set_intent_confirmation(run_dir, None)
    memory.record_event(run_dir, "intent_confirmed", detail=saved["user_text"])
    outcome = execute_task_list(
        run_dir=run_dir, user_text=saved["user_text"], tasks=saved["tasks"],
        current_rows=current_rows, columns=columns, valid_ids=valid_ids,
        model=model, version=version, demo_mode=demo_mode,
        demo_reference_rows=demo_reference_rows,
        ui_language=_reply_language(saved["user_text"], ui_language))
    return outcome


def cancel_intent(run_dir, ui_language="中文") -> dict:
    en = _is_en(ui_language)
    saved = memory.get_intent_confirmation(run_dir)
    if not saved:
        raise ChatError("没有待确认的指令。")
    memory.set_intent_confirmation(run_dir, None)
    memory.record_event(run_dir, "intent_cancelled", detail=saved.get("user_text") or "")
    message = ("The previous ambiguous instruction was cancelled; no case was modified."
               if en else "已取消上一次模糊指令，未修改任何案例。")
    memory.add_message(run_dir, "assistant", message)
    return {"messages": [message]}


# --------------------------------------------------------------- proposals
BLOCKING_DECISIONS = ("LOCAL_REVIEW_REJECTED", "LOCAL_REVIEW_TECHNICAL_FAILURE",
                      "LOCAL_VALIDATION_FAILED_AFTER_RETRY")


def save_proposal(*, run_dir, proposal_id, current_rows, columns, ui_language="中文", allow_human_review=False) -> dict:
    """Apply ONE draft to the Run's case workspace (never to UAT_Final.xlsx)."""
    from .assistant import run_manifest
    en = _is_en(ui_language)
    run_manifest(run_dir)
    proposal = memory.get_proposal(run_dir, proposal_id)
    if str(proposal.get("status")) != "draft":
        raise ChatError("该草稿已被处理，请刷新后重试。" if not en else
                        "This draft has already been handled; refresh and try again.")
    review = proposal.get("_local_review") if isinstance(proposal.get("_local_review"), dict) else {}
    decision = str(review.get("decision") or "")
    candidate_class = str(review.get("candidate_class") or "")
    if proposal.get("action") in ("edit", "add"):
        valid = bool(proposal.get("_review_trusted"))
        if allow_human_review:
            valid = valid and candidate_class == "NEED_HUMAN" and decision not in (
                "LOCAL_REVIEW_REJECTED", "LOCAL_VALIDATION_FAILED_AFTER_RETRY",
                "LOCAL_REVIEW_TECHNICAL_FAILURE")
        else:
            valid = valid and decision == "LOCAL_REVIEW_PASSED"
        if not valid:
            reason = str(review.get("review_trust_error") or "") or "；".join(review.get("reasons") or [])
            detail = ("（%s）" % reason[:300]) if reason else ""
            raise ChatError(
                ("当前 Draft 不满足%s保存条件（%s）%s。"
                 % ("风险确认" if allow_human_review else "普通",
                    candidate_class or decision or "UNREVIEWED", detail)) if not en else
                ("This draft does not meet the %s save contract (%s)%s."
                 % ("human-review" if allow_human_review else "PASS",
                    candidate_class or decision or "UNREVIEWED",
                    (": " + reason[:300]) if reason else "")))
    new_id = next_manual_case_id(current_rows, columns.get("case_id"))
    # Re-run deterministic governance against the CURRENT workspace at the
    # moment of save.  A duplicate, lost test type or unsupported boundary that
    # appeared after draft generation must block this write.
    try:
        from .case_context import build_case_context
        from .draft_governance import assess_draft
        manifest = run_manifest(run_dir)
        target_case_id = str(proposal.get("target_case_id") or "")
        target_requirement_id = str((proposal.get("case") or {}).get("requirement_id") or "")
        context = build_case_context(
            run_dir=run_dir, manifest=manifest, case_id=target_case_id,
            requirement_id=target_requirement_id, workspace_rows=current_rows,
            user_text=str(proposal.get("question") or ""), history=[],
            model=str(manifest.get("model") or ""),
            version=str(manifest.get("generator_prompt_version") or ""))
        governance = assess_draft(
            case=proposal.get("case") or {}, context=context,
            case_id=target_case_id, action=proposal.get("action") or "edit")
        if governance.get("blocking"):
            codes = ", ".join(str(item.get("code") or "") for item in governance["blocking"])
            raise ChatError(
                ("Draft blocked by current Workspace checks: %s" % codes) if en
                else ("草稿未通过保存前检查：%s" % codes))
    except ChatError:
        raise
    except Exception as exc:  # noqa: BLE001 - fail closed, never bypass a guard
        raise ChatError(
            ("Pre-save draft revalidation failed: %s" % exc) if en
            else ("保存前草稿复核失败：%s" % exc))
    new_rows, case_id, saved_row = apply_independent_proposal(
        proposal, current_rows, columns, new_id, run_dir=run_dir,
        allow_human_review=allow_human_review)
    memory.save_case_workspace(run_dir, new_rows)
    revision_id = memory.record_revision(run_dir, case_id, proposal["action"], proposal.get("before"),
                           saved_row, Path(run_dir) / "uat_chat" / "case_workspace.json")
    try:
        from uat_services import case_meta
        run_id = str(memory.run_scope(run_dir).get("run_id") or "")
        if proposal["action"] == "delete":
            case_meta.delete_case(run_id, case_id, proposal.get("before") or {},
                                  reason="ai_chat_saved_delete")
            from uat_services import case_operations
            entry = case_meta.get(run_id, case_id)
            case_operations.record_operation(
                run_id, case_id=case_id,
                requirement_id=str((proposal.get("before") or {}).get(
                    columns.get("requirement_id") or "", "")),
                source="AI", action="ai_delete",
                before=proposal.get("before") or {}, after={},
                before_version=int(entry.get("content_version") or 0),
                after_version=int(entry.get("content_version") or 0),
                revision_id=revision_id,
                case_origin=str(entry.get("original_origin") or ""),
                fields=list(case_operations.CONTENT_FIELDS),
                proposal_id=proposal_id)
        else:
            entry = case_meta.mark_ai_saved(run_id, case_id=case_id, proposal=proposal,
                                    row=saved_row,
                                    human_review_accepted=allow_human_review)
            from uat_services import case_operations
            before_row = proposal.get("before") if isinstance(proposal.get("before"), dict) else {}
            case_operations.record_operation(
                run_id, case_id=case_id,
                requirement_id=str(saved_row.get(columns.get("requirement_id") or "", "")),
                source="AI",
                action="ai_add" if proposal["action"] == "add" else "ai_edit",
                before=before_row, after=saved_row,
                before_version=max(0, int(entry.get("content_version") or 1) - 1),
                after_version=int(entry.get("content_version") or 1),
                revision_id=revision_id,
                case_origin=str(entry.get("original_origin") or ""),
                fields=(list(case_operations.CONTENT_FIELDS)
                        if proposal["action"] == "add" else None),
                proposal_id=proposal_id)
    except Exception as exc:  # noqa: BLE001 - keep the atomic save even if metadata fails
        memory.record_event(run_dir, "case_metadata_failed", detail=str(exc)[:500],
                            case_id=case_id)
    memory.set_proposal_status(run_dir, proposal_id, expected="draft", status="saved",
                               saved_case_id=case_id, saved_row=saved_row)
    if allow_human_review:
        memory.record_event(run_dir, "human_review_risk_accepted",
                            detail="NEED_HUMAN candidate saved with explicit human risk acceptance",
                            proposal_id=proposal_id, case_id=case_id)
    return {"case_id": case_id, "row": saved_row,
            "save_mode": "NEED_HUMAN_ACCEPTED" if allow_human_review else "PASS",
            "rows_hash_hint": "",
            "status": "saved", "proposal_id": proposal_id}


def discard_proposal(run_dir, proposal_id) -> dict:
    memory.set_proposal_status(run_dir, proposal_id, expected="draft", status="discarded")
    return {"status": "discarded", "proposal_id": proposal_id}


def restore_proposal(*, run_dir, proposal_id, ui_language="中文") -> dict:
    """Restore a discarded draft with its original Draft ID and audit binding."""
    en = _is_en(ui_language)
    proposal = memory.restore_proposal(run_dir, proposal_id)
    if proposal.get("status") != "draft":
        raise ChatError("草稿恢复失败。" if not en else "Draft restore failed.")
    review = proposal.get("_local_review") if isinstance(proposal.get("_local_review"), dict) else {}
    return {"proposal_id": proposal["id"], "status": "draft",
            "review_decision": str(review.get("decision") or ""),
            "review_trusted": bool(proposal.get("_review_trusted")),
            "messages": [("Draft restored with the same ID; no model was called."
                          if en else "已恢复原草稿，Draft ID 不变；未调用模型。")]}


def undo_proposal(*, run_dir, proposal_id, current_rows, columns,
                  ui_language="中文") -> dict:
    en = _is_en(ui_language)
    proposal = memory.get_proposal(run_dir, proposal_id)
    if str(proposal.get("status")) != "saved":
        raise ChatError("只有已保存的草稿可以撤回。" if not en else
                        "Only a saved draft can be undone.")
    updated, case_id = undo_independent_proposal(proposal, current_rows, columns, run_dir=run_dir)
    memory.save_case_workspace(run_dir, updated)
    memory.set_proposal_status(run_dir, proposal_id, expected="saved", status="reverted")
    try:
        from uat_services import case_meta, case_operations
        run_id = str(memory.run_scope(run_dir).get("run_id") or "")
        before_row = next((row for row in current_rows
                           if str(row.get(columns.get("case_id") or "") or "").strip()
                           == str(case_id).upper()), {})
        after_row = next((row for row in updated
                          if str(row.get(columns.get("case_id") or "") or "").strip()
                          == str(case_id).upper()), {})
        entry = case_meta.mark_ai_undo(run_id, case_id, before_row, after_row)
        case_meta.restore_original_review_if_exact(run_id, case_id, after_row)
        revision_id = memory.record_revision(
            run_dir, case_id, "ai_undo", before_row, after_row,
            Path(run_dir) / "uat_chat" / "case_workspace.json")
        original_op = next((op for op in case_operations.list_operations(
            run_id, case_id=case_id)
            if str(op.get("proposal_id") or "") == str(proposal_id)
            and not op.get("undone")), {})
        undo_op = case_operations.record_operation(
            run_id, case_id=case_id,
            requirement_id=str(before_row.get(columns.get("requirement_id") or "", "")),
            source="Human", action="ai_undo",
            before=before_row, after=after_row,
            before_version=max(0, int(entry.get("content_version") or 1) - 1),
            after_version=int(entry.get("content_version") or 1),
            revision_id=revision_id,
            case_origin=str(entry.get("original_origin") or ""),
            undo_of=str(original_op.get("operation_id") or ""))
        case_operations.mark_proposal_undone(
            run_id, proposal_id,
            str((undo_op or {}).get("operation_id") or ""))
    except Exception as exc:  # noqa: BLE001
        memory.record_event(run_dir, "case_metadata_failed",
                            detail=str(exc)[:500], case_id=case_id)
    name = proposal.get("target_case_id") or case_id
    message = ("Undid the %s of %s; other cases are unaffected."
               % ("delete" if proposal.get("action") == "delete" else "edit", name)
               if en else
               "已撤回 %s 的%s操作；其他 Case 不受影响。"
               % (proposal.get("saved_case_id") or name,
                  "删除" if proposal.get("action") == "delete" else "修改"))
    memory.add_message(run_dir, "assistant", message)
    return {"case_id": case_id, "status": "reverted", "messages": [message]}


def reuse_proposal(*, run_dir, proposal_id, current_rows, columns, valid_ids,
                   ui_language="中文") -> dict:
    """Re-open an old saved/reverted/discarded proposal as a fresh draft."""
    from .assistant import run_manifest
    en = _is_en(ui_language)
    run_manifest(run_dir)
    old = memory.get_proposal(run_dir, proposal_id)
    if old["action"] == "delete":
        fresh = make_pending({"action": "delete",
                              "target_case_id": old.get("target_case_id") or ""},
                             current_rows, columns, valid_ids)
    else:
        fresh = make_pending({"action": old["action"],
                              "target_case_id": old.get("target_case_id") or "",
                              "case": old["case"]}, current_rows, columns, valid_ids)
    if not fresh:
        raise ChatError("历史版本不包含可恢复的修改草稿。" if not en else
                        "The historical version has no reusable draft.")
    fresh = pending_for_persistent_proposal(fresh)
    new_id = memory.create_proposal(run_dir, request_id=uuid4().hex,
                                    question=("Restore version from history %s" % proposal_id[:8]
                                              if en else
                                              "从历史 %s 恢复版本" % proposal_id[:8]),
                                    pending=fresh)
    memory.record_event(run_dir, "reused", detail="源版本 %s" % proposal_id[:8],
                        proposal_id=new_id, case_id=old.get("target_case_id") or "")
    return {"proposal_id": new_id, "status": "draft"}
