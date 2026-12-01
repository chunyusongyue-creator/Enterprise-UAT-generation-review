import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, App as AntApp, Button, Collapse, Empty, Input, Select, Space, Spin, Tag, Tooltip, Typography,
} from "antd";
import { SendOutlined, WarningOutlined } from "@ant-design/icons";
import { api, errorMessage } from "../api/client";
import type { CaseOperation, ChatData, ChatOutcome, Proposal } from "../api/types";
import { localeDate, proposalActionLabel, reviewDecisionLabel, reviewReasonLabel, useI18n } from "../i18n";
import { JsonBlock } from "./JsonBlock";
import { StatusTag } from "./StatusTag";

const { Text } = Typography;

const BLOCKING = ["LOCAL_REVIEW_REJECTED", "LOCAL_REVIEW_TECHNICAL_FAILURE",
  "LOCAL_VALIDATION_FAILED_AFTER_RETRY"];

export function ChatPanel({
  runId,
  caseId = "",
  caseVersion,
  readOnly = false,
  compact = false,
  onChanged,
}: {
  runId: string;
  caseId?: string;
  caseVersion?: number;
  readOnly?: boolean;
  compact?: boolean;
  onChanged?: () => void;
}) {
  const { t, language } = useI18n();
  const queryClient = useQueryClient();
  const { message, modal } = AntApp.useApp();
  const [text, setText] = useState("");
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const chatQuery = useQuery({
    queryKey: ["chat", runId],
    queryFn: ({ signal }) => api.get<ChatData>(`/api/runs/${runId}/chat?message_limit=300&proposal_limit=100`, signal),
    enabled: Boolean(runId),
    staleTime: 10_000,
    retry: 0,
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["chat", runId] });
    queryClient.invalidateQueries({ queryKey: ["cases", runId] });
    onChanged?.();
  };

  const sendMutation = useMutation({
    mutationFn: (value: string) => api.post<{ outcome: ChatOutcome }>(`/api/runs/${runId}/chat`, {
      message: value,
      language,
      case_id: caseId,
      case_version: caseVersion ?? null,
    }),
    onSuccess: (data) => {
      setText("");
      invalidate();
      if (data.outcome?.failed?.length) {
        message.warning(data.outcome.failed.join("\n"));
      }
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const confirmIntent = useMutation({
    mutationFn: () => api.post(`/api/runs/${runId}/chat/confirm-intent`, { language }),
    onSuccess: () => { invalidate(); message.success(t("assistant.confirmIntent")); },
    onError: (error) => message.error(errorMessage(error)),
  });

  const cancelIntent = useMutation({
    mutationFn: () => api.post(`/api/runs/${runId}/chat/cancel-intent`),
    onSuccess: () => invalidate(),
    onError: (error) => message.error(errorMessage(error)),
  });

  const proposalAction = useMutation({
    mutationFn: async ({ proposal, action, humanReview }: {
      proposal: Proposal; action: string; humanReview?: boolean;
    }) => {
      const suffix = action === "save" && humanReview ? "?human_review=true" : "";
      const result = await api.post<Record<string, unknown>>(
        `/api/runs/${runId}/chat/proposals/${proposal.id}/${action}${suffix}`);
      return { result, action, humanReview };
    },
    onSuccess: ({ action, humanReview }) => {
      invalidate();
      const label = action === "undo" ? t("assistant.undo") : action === "discard"
        ? t("assistant.discard") : action === "restore" ? t("assistant.restore")
          : action === "reuse" ? t("assistant.reuse")
            : humanReview ? t("assistant.saveWithHumanReview") : t("assistant.save");
      message.success(label);
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const chat = chatQuery.data;
  const auditQuery = useQuery({
    queryKey: ["case-operations", runId],
    queryFn: ({ signal }) => api.get<{ items: CaseOperation[] }>(
      `/api/runs/${runId}/cases/operations?limit=500`, signal),
    enabled: Boolean(runId),
    staleTime: 5_000,
    retry: 0,
  });
  const [auditFilter, setAuditFilter] = useState("");
  const undoOperation = useMutation({
    mutationFn: (operation: CaseOperation) => api.post(
      `/api/runs/${runId}/cases/${operation.case_id}/operations/${operation.operation_id}/undo`),
    onSuccess: () => {
      invalidate();
      queryClient.invalidateQueries({ queryKey: ["case-operations", runId] });
      message.success(t("assistant.operationUndone"));
    },
    onError: (error) => message.error(errorMessage(error)),
  });
  const auditItems = auditQuery.data?.items ?? [];
  const auditCases = Array.from(new Set(auditItems.map((item) => item.case_id).filter(Boolean)));
  const shownAudit = auditFilter
    ? auditItems.filter((item) => item.case_id === auditFilter) : auditItems;
  const drafts = useMemo(
    () => (chat?.proposals ?? []).filter((item) => item.status === "draft"),
    [chat],
  );
  const historyProposals = useMemo(
    () => (chat?.proposals ?? []).filter((item) => item.status !== "draft"),
    [chat],
  );
  const intent = chat?.intent_confirmation;

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [chat?.messages.length]);

  const disabled = readOnly || chat?.read_only === true || sendMutation.isPending;
  const selectedCase = caseId ? { caseId, requirementId: "" } : null;

  const renderProposal = (proposal: Proposal) => {
    const review = proposal._local_review;
    const decision = String(review?.decision ?? "");
    const contentProposal = proposal.action === "edit" || proposal.action === "add";
    const changedFields = contentProposal
      ? ["requirement_id", "scenario", "preconditions", "test_data",
         "test_steps", "expected_result", "test_type", "priority"]
        .filter((field) => JSON.stringify((proposal.case as Record<string, unknown>)?.[field] ?? "")
          !== JSON.stringify((proposal.before as Record<string, unknown> | null)?.[field] ?? ""))
      : [];
    const targetVersion = proposal.target_case_id
      && proposal.target_case_id === caseId ? caseVersion : undefined;
    const passCandidate = proposal._review_trusted === true
      && decision === "LOCAL_REVIEW_PASSED";
    const needHumanCandidate = proposal._review_trusted === true
      && review?.candidate_class === "NEED_HUMAN";
    const blocked = contentProposal ? (!passCandidate && !needHumanCandidate)
      : BLOCKING.includes(decision);
    return (
      <div key={proposal.id} style={{ border: "1px solid #e3e9f2", borderRadius: 6,
                                     padding: 10, marginBottom: 8, background: "#fbfcfe" }}>
        <Space size={6} wrap style={{ marginBottom: 4 }}>
          <StatusTag status={proposal.status} />
          <Tag color="blue">{proposalActionLabel(proposal.action, language)}</Tag>
          <Tag>{proposal.target_case_id || "—"}</Tag>
          <Text type="secondary" style={{ fontSize: 11 }}>{proposal.id.slice(0, 8)}</Text>
        </Space>
        <Text type="secondary" style={{ fontSize: 11, display: "block", marginBottom: 4 }}>
          {localeDate(proposal.created_at, language)}
        </Text>
        {contentProposal ? (
          <Space size={4} wrap style={{ marginBottom: 4 }}>
            <Tag color="gold">{t("assistant.pendingHumanReview")}</Tag>
            {targetVersion != null ? (
              <Tag>{t("assistant.originalVersion")}: v{targetVersion}</Tag>
            ) : null}
          </Space>
        ) : null}
        {changedFields.length ? (
          <div style={{ marginBottom: 4 }}>
            <Text type="secondary" style={{ fontSize: 11 }}>
              {t("assistant.changedFields")}:
            </Text>{" "}
            {changedFields.map((field) => <Tag key={field}>{field}</Tag>)}
          </div>
        ) : null}
        {review && (review.candidate_class === "NEED_HUMAN"
          || review.candidate_class === "WRONG") ? (
          <Tag color={review.candidate_class === "NEED_HUMAN" ? "orange" : "red"}>
            {review.candidate_class}
          </Tag>
        ) : null}
        {review && blocked && contentProposal ? (
          <Text type="danger" style={{ display: "block", fontSize: 11, marginBottom: 4 }}>
            {proposal._review_trust_error || t("assistant.saveBlockedReason")}
          </Text>
        ) : null}
        {review ? (
          <div style={{ marginBottom: 6 }}>
            <Space size={6} wrap>
              <Tag color={blocked ? "red" : "green"}>
                {reviewDecisionLabel(decision || "unreviewed", language)}
              </Tag>
              <Text type="secondary" style={{ fontSize: 11 }}>{String(review.python_status ?? "")}</Text>
              {typeof review.repair_attempts === "number" && review.repair_attempts > 0 ? (
                <Tag>{t("assistant.repairAttempts", { count: review.repair_attempts })}</Tag>
              ) : null}
            </Space>
            {review.reasons?.length ? (
              <div style={{ marginTop: 4 }}>
                {review.reasons.slice(0, 4).map((reason, index) => (
                  <Text key={index} type="secondary" style={{ fontSize: 11, display: "block" }}>
                    · {reviewReasonLabel(reason, language)}
                  </Text>
                ))}
              </div>
            ) : null}
            {Array.isArray((review as Record<string, unknown>).governance && ((review as Record<string, unknown>).governance as Record<string, unknown>).blocking) ? (
              <div style={{ marginTop: 4 }}>
                {((((review as Record<string, unknown>).governance as Record<string, unknown>).blocking) as Record<string, unknown>[])
                  .map((item, index) => (
                    <Text key={index} type="danger" style={{ fontSize: 11, display: "block" }}>
                      · {reviewReasonLabel(`GOVERNANCE_${String(item.code || "")}`, language)}
                      {item.evidence && (item.evidence as Record<string, unknown>).duplicate_case_id
                        ? ` (${String((item.evidence as Record<string, unknown>).duplicate_case_id)})` : ""}
                    </Text>
                  ))}
              </div>
            ) : null}
          </div>
        ) : null}
        <Collapse
          ghost
          size="small"
          items={[{
            key: "case",
            label: <Text style={{ fontSize: 12 }}>{t("cases.draftPreview")}</Text>,
            children: (
              <JsonBlock value={{ case: proposal.case, before: proposal.before }}
                         maxHeight={compact ? 200 : 280} />
            ),
          }]}
        />
        <Space size={4} wrap style={{ marginTop: 4 }}>
          {proposal.status === "draft" ? (
            <>
              <Button size="small" type="primary" disabled={!passCandidate}
                      loading={proposalAction.isPending}
                      onClick={() => modal.confirm({
                        title: t("cases.confirmSaveDraft"),
                        content: t("assistant.desc"),
                        onOk: () => proposalAction.mutateAsync({ proposal, action: "save" }),
                      })}>
                {t("assistant.save")}
              </Button>
              {needHumanCandidate ? (
                <Button size="small" danger disabled={!needHumanCandidate}
                        loading={proposalAction.isPending}
                        onClick={() => modal.confirm({
                          title: t("assistant.saveWithHumanReview"),
                          content: t("assistant.needHumanRiskWarning"),
                          okButtonProps: { danger: true },
                          onOk: () => proposalAction.mutateAsync(
                            { proposal, action: "save", humanReview: true }),
                        })}>
                  {t("assistant.saveWithHumanReview")}
                </Button>
              ) : null}
              <Button size="small" onClick={() => proposalAction.mutate({ proposal, action: "discard" })}>
                {t("assistant.discard")}
              </Button>
            </>
          ) : null}
          {proposal.status === "saved" ? (
            <Button size="small" onClick={() => proposalAction.mutate({ proposal, action: "undo" })}>
              {t("assistant.undo")}
            </Button>
          ) : null}
          {proposal.status === "discarded" ? (
            <Tooltip title={t("assistant.restoreHint")}>
              <Button size="small" type="dashed"
                      onClick={() => proposalAction.mutate({ proposal, action: "restore" })}>
                {t("assistant.restore")}
              </Button>
            </Tooltip>
          ) : null}
          {["saved", "reverted"].includes(proposal.status) ? (
            <Button size="small" type="dashed"
                    onClick={() => proposalAction.mutate({ proposal, action: "reuse" })}>
              {t("assistant.reuse")}
            </Button>
          ) : null}
        </Space>
      </div>
    );
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <Alert
        type="info"
        showIcon
        message={(
          <Space size={6} wrap>
            <span>{t("assistant.targetRun")}:</span>
            <Text className="uat-mono">{runId}</Text>
            {selectedCase ? (
              <Tag color="purple">{selectedCase.caseId}</Tag>
            ) : <Tag>{t("assistant.targetCase")}: {t("assistant.allCases")}</Tag>}
          </Space>
        )}
        description={chat?.manifest.available
          ? `${t("assistant.scope")}: ${chat.manifest.model} · ${chat.manifest.generator_prompt_version} · ${chat.manifest.llm_backend}`
          : chat?.manifest_error === "GENERATION_IN_PROGRESS"
            ? t("assistant.generationInProgress")
            : t("assistant.manifestMissing")}
      />
      {chat?.manifest.demo_mode ? <Alert type="warning" showIcon message={t("assistant.demoMode")} /> : null}
      {readOnly ? <Alert type="warning" showIcon message={t("assistant.readonly")} /> : null}

      {intent ? (
        <Alert
          type="warning"
          showIcon
          icon={<WarningOutlined />}
          message={t("assistant.pendingIntent")}
          description={(
            <Space direction="vertical" size={6} style={{ width: "100%" }}>
              <Text style={{ fontSize: 12 }}>{intent.reason || ""}</Text>
              {(intent.tasks ?? []).map((task, index) => (
                <Text key={index} style={{ fontSize: 12 }}>
                  {index + 1}. {task.action} · {task.target_case_id || task.requirement_id || ""}
                </Text>
              ))}
              <Space>
                <Button size="small" type="primary" loading={confirmIntent.isPending}
                        onClick={() => confirmIntent.mutate()}>
                  {t("assistant.confirmIntent")}
                </Button>
                <Button size="small" loading={cancelIntent.isPending}
                        onClick={() => cancelIntent.mutate()}>
                  {t("assistant.cancelIntent")}
                </Button>
              </Space>
            </Space>
          )}
        />
      ) : null}

      <div className="uat-chat-scroll" ref={scrollRef} style={{ minHeight: 160 }}>
        {chatQuery.isLoading ? <Spin /> : null}
        {chatQuery.error ? <Alert type="error" showIcon message={errorMessage(chatQuery.error)} /> : null}
        {!chatQuery.isLoading && !chat?.messages.length ? (
          <Empty description={t("assistant.empty")} image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : null}
        {(chat?.messages ?? []).map((item, index) => (
          <div key={index}
               className={`uat-chat-bubble ${item.role === "user" ? "uat-chat-user" : "uat-chat-assistant"}`}>
            <Text strong style={{ fontSize: 11, display: "block", marginBottom: 2 }}>
              {item.role === "user" ? "USER" : "ASSISTANT"}
            </Text>
            {item.content}
          </div>
        ))}
      </div>

      {drafts.length ? (
        <div>
          <Text strong style={{ fontSize: 12 }}>{t("assistant.proposals")} ({drafts.length})</Text>
          <div style={{ marginTop: 6 }}>{drafts.map(renderProposal)}</div>
        </div>
      ) : null}

      {historyProposals.length ? (
        <Collapse
          ghost
          size="small"
          items={[{
            key: "history",
            label: `${t("assistant.proposals")} · history (${historyProposals.length})`,
            children: historyProposals.slice(0, 30).map(renderProposal),
          }]}
        />
      ) : null}

      <Space.Compact style={{ width: "100%" }}>
        <Input.TextArea
          rows={compact ? 2 : 3}
          value={text}
          disabled={disabled}
          placeholder={disabled ? t("assistant.enterEditToChat") : t("assistant.inputPlaceholder")}
          onChange={(event) => setText(event.target.value)}
          onPressEnter={(event) => {
            if (event.shiftKey) return;
            event.preventDefault();
            if (!disabled && text.trim()) sendMutation.mutate(text.trim());
          }}
        />
        <Button type="primary" icon={<SendOutlined />} disabled={disabled || !text.trim()}
                loading={sendMutation.isPending}
                onClick={() => text.trim() && sendMutation.mutate(text.trim())}>
          {t("assistant.send")}
        </Button>
      </Space.Compact>

      <Collapse
        ghost
        size="small"
        items={[{
          key: "operations",
          label: `${t("assistant.operationLog")} (${auditItems.length})`,
          children: (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <Select
                size="small"
                allowClear
                style={{ width: "100%" }}
                placeholder={t("assistant.operationFilter")}
                value={auditFilter || undefined}
                options={auditCases.map((auditCase) => ({ value: auditCase, label: auditCase }))}
                onChange={(value) => setAuditFilter(value || "")}
              />
              {!shownAudit.length ? (
                <Text type="secondary">{t("assistant.noOperations")}</Text>
              ) : shownAudit.map((operation) => {
                const fieldLabel = (field: string) => {
                  const keys: Record<string, string> = {
                    test_data: "cases.testData", test_type: "cases.testType",
                  };
                  return t(keys[field] || `cases.${field}`);
                };
                return (
                  <div key={operation.operation_id}
                       style={{ border: "1px solid #f0f0f0", borderRadius: 6, padding: 8 }}>
                    <Space size={4} wrap style={{ marginBottom: 4 }}>
                      <Tag color={operation.source === "AI" ? "geekblue" : "green"}>
                        {operation.source}
                      </Tag>
                      <Tag>{operation.action}</Tag>
                      <Tag color="purple">{operation.case_id || "—"}</Tag>
                      <Text type="secondary" style={{ fontSize: 11 }}>
                        {localeDate(operation.at, language)}
                      </Text>
                      <Text type="secondary" style={{ fontSize: 11 }}>
                        v{operation.before_version || "—"} → v{operation.after_version || "—"}
                      </Text>
                      {operation.undone ? <Tag color="default">{t("assistant.undoneTag")}</Tag> : null}
                      {operation.undo_of ? (
                        <Text type="secondary" style={{ fontSize: 11 }}>
                          {t("assistant.operationOf")}: {operation.undo_of}
                        </Text>
                      ) : null}
                    </Space>
                    <Text type="secondary" style={{ fontSize: 11, display: "block" }}>
                      {operation.operation_id}
                    </Text>
                    {operation.user_input ? (
                      <Text type="secondary" style={{ fontSize: 11, display: "block",
                                                     whiteSpace: "pre-wrap", marginTop: 4 }}>
                        “{operation.user_input}”
                      </Text>
                    ) : null}
                    {operation.detail ? (
                      <Text type="secondary" style={{ fontSize: 11, display: "block" }}>
                        {operation.detail}
                      </Text>
                    ) : null}
                    {(operation.changed_fields ?? []).length ? (
                      <Collapse
                        ghost
                        size="small"
                        items={(operation.changed_fields ?? []).map((field) => ({
                          key: field,
                          label: fieldLabel(field),
                          children: (
                            <div style={{ display: "grid", gap: 4 }}>
                              <Text strong style={{ fontSize: 11 }}>{t("assistant.before")}</Text>
                              <pre style={{ whiteSpace: "pre-wrap", margin: 0, fontSize: 11 }}>
                                {String(operation.before?.[field] ?? "") || "—"}
                              </pre>
                              <Text strong style={{ fontSize: 11 }}>{t("assistant.after")}</Text>
                              <pre style={{ whiteSpace: "pre-wrap", margin: 0, fontSize: 11 }}>
                                {String(operation.after?.[field] ?? "") || "—"}
                              </pre>
                            </div>
                          ),
                        }))}
                      />
                    ) : (
                      <Text type="secondary" style={{ fontSize: 11 }}>
                        {t("assistant.noFieldDiff")}
                      </Text>
                    )}
                    {operation.undoable ? (
                      <Button size="small" danger style={{ marginTop: 6 }}
                              loading={undoOperation.isPending}
                              onClick={() => modal.confirm({
                                title: t("assistant.undoOperation"),
                                content: t("assistant.undoConfirm"),
                                onOk: () => undoOperation.mutateAsync(operation),
                              })}>
                        {t("assistant.undoOperation")}
                      </Button>
                    ) : operation.undone ? (
                      <Tag style={{ marginTop: 6 }}>{t("assistant.undoneTag")}</Tag>
                    ) : (
                      <Tag style={{ marginTop: 6 }}>{t("assistant.unavailableTag")}</Tag>
                    )}
                  </div>
                );
              })}
            </div>
          ),
        }]}
      />
    </div>
  );
}
