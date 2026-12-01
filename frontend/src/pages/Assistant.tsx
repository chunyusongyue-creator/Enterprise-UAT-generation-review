import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App as AntApp, Button, Col, Collapse, Descriptions, Empty, Input, Modal, Row, Select, Space, Tag, Typography } from "antd";
import { EditOutlined } from "@ant-design/icons";
import { api, errorMessage } from "../api/client";
import type { CaseItem, CaseListResponse, ChatData, RunListResponse } from "../api/types";
import { caseSourceLabel, formatAcRef, useI18n } from "../i18n";
import { useApp } from "../state/AppContext";
import { ChatPanel } from "../components/ChatPanel";
import { SectionCard } from "../components/SectionCard";

const { Text } = Typography;

export function Assistant() {
  const { t, language } = useI18n();
  const app = useApp();
  const [searchParams] = useSearchParams();
  const queryRun = searchParams.get("run") ?? "";
  const editingId = app.editingRun?.run_id ?? "";
  const viewingId = app.viewingRun?.run_id ?? "";
  const [runId, setRunId] = useState(queryRun || editingId || viewingId);
  const [switching, setSwitching] = useState(false);
  const [caseId, setCaseId] = useState(searchParams.get("case") ?? "");

  useEffect(() => {
    if (queryRun) setRunId(queryRun);
    else if (editingId) setRunId(editingId);
    else if (!runId && viewingId) setRunId(viewingId);
  }, [queryRun, editingId, viewingId, runId]);

  useEffect(() => {
    if (app.selectedCase?.runId === runId) {
      setCaseId(app.selectedCase.caseId);
    }
  }, [app.selectedCase, runId]);

  const lockQuery = useQuery({
    queryKey: ["chat-lock", runId],
    queryFn: ({ signal }) => api.get<ChatData>(
      `/api/runs/${runId}/chat?message_limit=1&proposal_limit=1`, signal),
    enabled: Boolean(runId),
    staleTime: 30_000,
    retry: 0,
  });

  const runsQuery = useQuery({
    queryKey: ["runs", "assistant-select"],
    queryFn: ({ signal }) => api.get<RunListResponse>("/api/runs?status=completed&page_size=100", signal),
    staleTime: 60_000,
  });

  const casesQuery = useQuery({
    queryKey: ["cases", runId, "assistant-select"],
    queryFn: ({ signal }) => api.get<CaseListResponse>(
      `/api/runs/${runId}/cases?page_size=200`, signal),
    enabled: Boolean(runId),
    staleTime: 10_000,
  });

  const caseOptions = useMemo(
    () => (casesQuery.data?.items ?? []).filter(
      (item) => String(item.governed_classification || "").toUpperCase() !== "FALSE"),
    [casesQuery.data]);
  const selectedCaseItem = caseOptions.find((item) => item.case_id === caseId) ?? null;

  useEffect(() => {
    if (!runId) {
      setCaseId("");
      return;
    }
    if (!casesQuery.data) return;
    if (caseId && !caseOptions.some((item) => item.case_id === caseId)) {
      setCaseId("");
    }
  }, [runId, caseId, casesQuery.data, caseOptions]);

  const editing = Boolean(runId) && app.editingRun?.run_id === runId;
  const enterEditing = async () => {
    if (!runId) return;
    setSwitching(true);
    try {
      await app.switchWorkspace(runId, "edit");
      app.notify(t("history.editWorkspace"), "success");
    } catch (error) {
      app.notify(errorMessage(error), "error");
    } finally {
      setSwitching(false);
    }
  };

  const selectedCase = selectedCaseItem;
  const sourceTags = selectedCase
    ? Array.from(new Set([
        selectedCase.original_origin,
        ...(selectedCase.provenance ?? []),
      ].filter(Boolean) as string[]))
    : [];
  const reviewStatusLabel = selectedCase?.review_status === "待审核"
    ? t("status.pending") : (selectedCase?.review_status || "—");
  const queryClient = useQueryClient();
  const { message } = AntApp.useApp();
  const [supplementOpen, setSupplementOpen] = useState(false);
  const [supplementText, setSupplementText] = useState("");
  const addSupplement = useMutation({
    mutationFn: () => api.post(
      `/api/runs/${runId}/cases/${selectedCase?.case_id}/supplements`,
      { text: supplementText, requirement_id: selectedCase?.requirement_id }),
    onSuccess: () => {
      message.success(t("assistant.supplementSaved"));
      setSupplementOpen(false);
      setSupplementText("");
      queryClient.invalidateQueries({ queryKey: ["chat", runId] });
      queryClient.invalidateQueries({ queryKey: ["cases", runId] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });
  const caseLabel = (item: CaseItem) => {
    const scenario = String(item.scenario || "").replace(/\s+/g, " ").slice(0, 80);
    return `${item.case_id} · ${scenario || "—"}`;
  };

  return (
    <div>
      <p className="uat-page-desc">{t("assistant.desc")}</p>
      <Row gutter={[16, 16]}>
        <Col xs={24} xl={16}>
          <SectionCard
            title={t("assistant.title")}
            subtitle={editing ? t("assistant.scope") : t("assistant.readonly")}
            extra={(
              <Space wrap>
                <Select
                  showSearch
                  style={{ width: 320 }}
                  placeholder={t("assistant.selectRun")}
                  value={runId || undefined}
                  optionFilterProp="label"
                  options={(runsQuery.data?.items ?? []).map((item) => ({
                    value: item.run_id,
                    label: `${item.run_id} · ${item.model || "—"}`,
                  }))}
                  onChange={(value) => { setRunId(value); setCaseId(""); app.setSelectedCase(null); }}
                />
                <Select
                  showSearch
                  allowClear
                  style={{ width: 340 }}
                  placeholder={t("assistant.selectCase")}
                  value={caseId || undefined}
                  optionFilterProp="label"
                  options={[
                    { value: "", label: t("assistant.allCases") },
                    ...caseOptions.map((item) => ({ value: item.case_id, label: caseLabel(item) })),
                  ]}
                  onChange={(value) => {
                    const next = value || "";
                    setCaseId(next);
                    const item = caseOptions.find((candidate) => candidate.case_id === next);
                    app.setSelectedCase(item && runId
                      ? { runId, caseId: item.case_id, requirementId: item.requirement_id }
                      : null);
                  }}
                  disabled={!runId}
                />
                {runId && !editing ? (
                  <Button type="primary" ghost icon={<EditOutlined />} loading={switching}
                          onClick={enterEditing}>
                    {t("assistant.enterEditToChat")}
                  </Button>
                ) : null}
              </Space>
            )}
          >
            {runId ? (
              <ChatPanel runId={runId} caseId={selectedCaseItem?.case_id ?? ""}
                         caseVersion={selectedCaseItem?.content_version}
                         readOnly={!editing} />
            ) : (
              <Empty description={t("assistant.selectRun")} />
            )}
          </SectionCard>
        </Col>
        <Col xs={24} xl={8}>
          <SectionCard title={t("assistant.targetCase")}>
            {selectedCase ? (
              <Space direction="vertical" size={6} style={{ width: "100%" }}>
                <Space size={4} wrap>
                  <Tag color="purple">{selectedCase.case_id}</Tag>
                  <Tag>{selectedCase.requirement_id}</Tag>
                  <Tag>{selectedCase.content_version ? `v${selectedCase.content_version}` : "—"}</Tag>
                </Space>
                <Text type="secondary" style={{ fontSize: 12 }}>{selectedCase.scenario}</Text>
                <div style={{ maxHeight: 380, overflowY: "auto", overflowX: "hidden",
                              paddingRight: 4 }}>
                <Collapse
                  ghost
                  size="small"
                  items={[{
                    key: "details",
                    label: t("assistant.caseDetails"),
                    children: (
                      <Descriptions size="small" column={1} bordered
                        items={[
                          { key: "case", label: t("assistant.caseId"), children: selectedCase.case_id },
                          { key: "req", label: t("assistant.requirementId"), children: selectedCase.requirement_id || "—" },
                          { key: "ac", label: t("assistant.formalAc"), children: formatAcRef(selectedCase.ac_ref, language) || "—" },
                          { key: "scenario", label: t("assistant.scenario"), children: <span style={{ whiteSpace: "pre-wrap" }}>{selectedCase.scenario || "—"}</span> },
                          { key: "pre", label: t("assistant.preconditions"), children: <span style={{ whiteSpace: "pre-wrap" }}>{selectedCase.preconditions || "—"}</span> },
                          { key: "data", label: t("assistant.testData"), children: <span style={{ whiteSpace: "pre-wrap" }}>{selectedCase.test_data || "—"}</span> },
                          { key: "steps", label: t("assistant.testSteps"), children: <span style={{ whiteSpace: "pre-wrap" }}>{selectedCase.steps || "—"}</span> },
                          { key: "expected", label: t("assistant.expectedResult"), children: <span style={{ whiteSpace: "pre-wrap" }}>{selectedCase.expected || "—"}</span> },
                          { key: "type", label: t("assistant.testType"), children: selectedCase.test_type || "—" },
                          { key: "priority", label: t("assistant.priority"), children: selectedCase.priority || "—" },
                          { key: "review", label: t("assistant.reviewStatus"), children: reviewStatusLabel },
                          { key: "version", label: t("assistant.version"), children: selectedCase.content_version ?? "—" },
                          { key: "origin", label: t("assistant.sourceStatus"), children: (
                            <Space size={4} wrap>
                              {sourceTags.map((tag) => <Tag key={tag}>{caseSourceLabel(tag, language)}</Tag>)}
                            </Space>
                          ) },
                        ]}
                      />
                    ),
                  }]}
                />
                </div>
                <Button size="small" onClick={() => setSupplementOpen(true)}>
                  {t("assistant.addSupplement")}
                </Button>
              </Space>
            ) : (
              <Text type="secondary">{t("assistant.selectedCaseHint")}</Text>
            )}
          </SectionCard>
          <SectionCard title={t("assistant.lockedRunConfig")}>
            <Space direction="vertical" size={6} style={{ width: "100%" }}>
              <dl className="uat-kv">
                <dt>{t("assistant.targetRun")}</dt><dd className="uat-mono">{runId || "—"}</dd>
                <dt>{t("header.backend")}</dt>
                <dd>{lockQuery.data?.manifest.llm_backend || (lockQuery.isLoading ? "…" : "—")}</dd>
                <dt>{t("header.model")}</dt>
                <dd>{lockQuery.data?.manifest.model || "—"}</dd>
                <dt>{t("workbench.prompt")}</dt>
                <dd>{lockQuery.data?.manifest.generator_prompt_version || "—"}</dd>
              </dl>
              {lockQuery.data?.manifest_error ? (
                <Alert
                  type="warning"
                  showIcon
                  message={lockQuery.data.manifest_error === "GENERATION_IN_PROGRESS"
                    ? t("assistant.generationInProgress")
                    : t("assistant.manifestMissing")}
                />
              ) : null}
              <Text type="secondary" style={{ fontSize: 12 }}>
                {t("assistant.replyLanguageNote")}
              </Text>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {t("cases.localReview")} · {t("cases.confirmSaveDraft")}
              </Text>
            </Space>
          </SectionCard>
        </Col>
      </Row>
      <Modal
        open={supplementOpen}
        title={t("assistant.addSupplement")}
        okText={t("common.save")}
        cancelText={t("common.cancel")}
        confirmLoading={addSupplement.isPending}
        onOk={() => addSupplement.mutate()}
        onCancel={() => setSupplementOpen(false)}
      >
        <Text type="secondary">{t("assistant.supplementHint")}</Text>
        <Input.TextArea
          rows={4}
          style={{ marginTop: 8 }}
          value={supplementText}
          placeholder={t("assistant.supplementPlaceholder")}
          onChange={(event) => setSupplementText(event.target.value)}
        />
      </Modal>
    </div>
  );
}
