import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, App as AntApp, Button, Col, Collapse, Descriptions, Drawer, Dropdown, Empty, Form,
  Input, Modal, Row, Select, Space, Table, Tag, Tooltip, Typography,
} from "antd";
import {
  CommentOutlined, DeleteOutlined, DownloadOutlined, EditOutlined, ExperimentOutlined,
  HistoryOutlined, PlusOutlined, RobotOutlined, SaveOutlined,
} from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import { api, downloadUrl, errorMessage, humanSize } from "../api/client";
import type {
  CaseItem, CaseListResponse, LocalReview, Proposal, RequirementItem, ReviewAnalysis,
  ReviewVersion, RunListResponse,
} from "../api/types";
import { aiStatusLabel, caseSourceLabel, formatAcRef, localeDate, reviewDecisionLabel, reviewReasonLabel, useI18n } from "../i18n";
import { useApp } from "../state/AppContext";
import { SectionCard } from "../components/SectionCard";
import { StatusTag } from "../components/StatusTag";
import { JsonBlock } from "../components/JsonBlock";
import { ChatPanel } from "../components/ChatPanel";

const { Text, Paragraph } = Typography;

interface CaseFormValues {
  requirement_id: string;
  scenario: string;
  preconditions: string;
  test_data: string;
  test_steps: string;
  expected_result: string;
  test_type: string;
  priority: string;
  review_status?: string;
}

interface DraftState {
  proposal: Proposal;
  review?: LocalReview | null;
}

export function Cases() {
  const { t, pick, language } = useI18n();
  const app = useApp();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { modal, message } = AntApp.useApp();
  const [searchParams] = useSearchParams();
  const paramRun = searchParams.get("run") ?? "";
  const readonlyParam = searchParams.get("readonly") === "1";

  const [runId, setRunId] = useState(paramRun || app.editingRun?.run_id || app.viewingRun?.run_id || "");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [search, setSearch] = useState("");
  const [requirementId, setRequirementId] = useState("");
  const [reviewStatus, setReviewStatus] = useState("");
  const [sort, setSort] = useState("order");
  const [chatOpen, setChatOpen] = useState(true);
  const [expandedKey, setExpandedKey] = useState<string>("");
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingCase, setEditingCase] = useState<CaseItem | null>(null);
  const [form] = Form.useForm<CaseFormValues>();
  const [manualReview, setManualReview] = useState<LocalReview | null>(null);
  const [aiTarget, setAiTarget] = useState<{ caseItem: CaseItem; mode: "regenerate" | "edit" } | null>(null);
  const [aiInstruction, setAiInstruction] = useState("");
  const [draft, setDraft] = useState<DraftState | null>(null);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [deletedOpen, setDeletedOpen] = useState(false);
  const [historyCase, setHistoryCase] = useState<CaseItem | null>(null);
  const [saveOpen, setSaveOpen] = useState(false);
  const [manualRunPicker, setManualRunPicker] = useState(false);

  useEffect(() => {
    if (paramRun) setRunId(paramRun);
    else if (app.editingRun?.run_id) setRunId(app.editingRun.run_id);
    else if (app.viewingRun?.run_id) setRunId(app.viewingRun.run_id);
  }, [paramRun, app.editingRun, app.viewingRun]);

  useEffect(() => {
    // A selection from another Run must never leak into this AI Chat target.
    if (app.selectedCase && app.selectedCase.runId !== runId) {
      app.setSelectedCase(null);
    }
  }, [runId]);

  const editing = Boolean(runId) && app.editingRun?.run_id === runId && !readonlyParam;
  const editBlocked = readonlyParam || !editing;

  const runsQuery = useQuery({
    queryKey: ["runs", "cases-select"],
    queryFn: ({ signal }) => api.get<RunListResponse>("/api/runs?status=completed&page_size=100", signal),
    staleTime: 60_000,
  });

  const requirementsQuery = useQuery({
    queryKey: ["requirements", runId],
    queryFn: ({ signal }) => api.get<{ items: RequirementItem[] }>(`/api/runs/${runId}/requirements`, signal),
    enabled: Boolean(runId),
    staleTime: 120_000,
  });

  const casesQuery = useQuery({
    queryKey: ["cases", runId, page, pageSize, search, requirementId, reviewStatus],
    queryFn: ({ signal }) => api.get<CaseListResponse>(
      `/api/runs/${runId}/cases?page=${page}&page_size=${pageSize}`
      + `&search=${encodeURIComponent(search)}`
      + `&requirement_id=${encodeURIComponent(requirementId)}`
      + `&review_status=${encodeURIComponent(reviewStatus)}`, signal),
    enabled: Boolean(runId),
    staleTime: 8_000,
  });

  const analysisQuery = useQuery({
    queryKey: ["review-analysis", runId],
    queryFn: ({ signal }) => api.get<ReviewAnalysis>(
      `/api/runs/${runId}/quality/review-analysis`, signal),
    enabled: Boolean(runId),
    staleTime: 20_000,
    retry: 0,
  });

  const revisionsQuery = useQuery({
    queryKey: ["case-revisions", runId, historyCase?.case_id],
    queryFn: ({ signal }) => api.get<{ items: { id: number; action: string; created_at: string; before: Record<string, unknown> | null }[] }>(
      `/api/runs/${runId}/cases/${historyCase?.case_id}/revisions`, signal),
    enabled: Boolean(runId && historyCase?.case_id),
  });
  const rollbackMutation = useMutation({
    mutationFn: (revisionId: number) => api.post(
      `/api/runs/${runId}/cases/${historyCase?.case_id}/rollback?revision_id=${revisionId}`),
    onSuccess: () => {
      message.success(t("cases.rollbackDone"));
      queryClient.invalidateQueries({ queryKey: ["cases", runId] });
      revisionsQuery.refetch();
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const deletedQuery = useQuery({
    queryKey: ["case-deleted", runId],
    queryFn: ({ signal }) => api.get<{ items: { case_id: string; deleted_at: string;
      reason: string; original_origin: string; row: Record<string, unknown> }[] }>(
      `/api/runs/${runId}/cases/deleted`, signal),
    enabled: Boolean(runId && deletedOpen),
  });
  const restoreDeleted = useMutation({
    mutationFn: (caseId: string) => api.post(
      `/api/runs/${runId}/cases/${caseId}/restore`),
    onSuccess: () => {
      message.success(t("cases.restoreDone"));
      queryClient.invalidateQueries({ queryKey: ["cases", runId] });
      deletedQuery.refetch();
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const versionsQuery = useQuery({
    queryKey: ["case-versions", runId],
    queryFn: ({ signal }) => api.get<{ items: ReviewVersion[] }>(`/api/runs/${runId}/cases/versions`, signal),
    enabled: Boolean(runId) && versionsOpen,
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["cases", runId] });
    queryClient.invalidateQueries({ queryKey: ["case-versions", runId] });
    queryClient.invalidateQueries({ queryKey: ["chat", runId] });
    queryClient.invalidateQueries({ queryKey: ["review-analysis", runId] });
  };

  const saveCase = useMutation({
    mutationFn: async (values: CaseFormValues) => {
      if (editingCase) {
        return api.patch(`/api/runs/${runId}/cases/${editingCase.case_id}`, {
          scenario: values.scenario,
          preconditions: values.preconditions,
          test_data: values.test_data,
          test_steps: values.test_steps,
          expected_result: values.expected_result,
          test_type: values.test_type,
          priority: values.priority,
          ...(values.review_status ? { review_status: values.review_status } : {}),
        });
      }
      return api.post(`/api/runs/${runId}/cases`, {
        requirement_id: values.requirement_id,
        scenario: values.scenario,
        preconditions: values.preconditions,
        test_data: values.test_data,
        test_steps: values.test_steps,
        expected_result: values.expected_result,
        test_type: values.test_type,
        priority: values.priority,
      });
    },
    onSuccess: () => {
      setEditorOpen(false);
      setEditingCase(null);
      setManualReview(null);
      form.resetFields();
      invalidate();
      message.success(t("cases.caseSaved"));
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const deleteCase = useMutation({
    mutationFn: (caseId: string) => api.del(`/api/runs/${runId}/cases/${caseId}`),
    onSuccess: () => { invalidate(); message.success(t("cases.caseDeleted")); },
    onError: (error) => message.error(errorMessage(error)),
  });

  const quickStatus = useMutation({
    mutationFn: ({ caseId, status }: { caseId: string; status: string }) =>
      api.patch(`/api/runs/${runId}/cases/${caseId}`, { review_status: status }),
    onSuccess: () => invalidate(),
    onError: (error) => message.error(errorMessage(error)),
  });

  const reviewDraft = useMutation({
    mutationFn: (values: CaseFormValues) => api.post<{ review: LocalReview }>(
      `/api/runs/${runId}/cases/drafts/review`,
      {
        case: {
          case_id: editingCase?.case_id ?? "",
          requirement_id: values.requirement_id,
          scenario: values.scenario,
          preconditions: splitLines(values.preconditions),
          test_data: values.test_data,
          test_steps: splitLines(values.test_steps),
          expected_result: values.expected_result,
          test_type: values.test_type,
          priority: values.priority,
        },
        case_id: editingCase?.case_id ?? "",
        requirement_id: values.requirement_id,
        action: editingCase ? "edit" : "add",
      }),
    onSuccess: (data) => setManualReview(data.review),
    onError: (error) => message.error(errorMessage(error)),
  });

  const aiDraft = useMutation({
    mutationFn: ({ caseItem, mode, instruction }: { caseItem: CaseItem; mode: string; instruction: string }) => {
      const action = mode === "regenerate" ? "regenerate" : "ai-edit";
      return api.post<{ drafts: { proposal_id: string; case: Record<string, unknown>; local_review?: LocalReview | null }[]; no_change?: boolean; messages?: string[] }>(
        `/api/runs/${runId}/cases/${caseItem.case_id}/${action}`,
        { instruction });
    },
    onSuccess: (data) => {
      const first = data.drafts?.[0];
      if (!first) {
        message.warning(data.messages?.[0] || t("cases.aiDraftTitle"));
        return;
      }
      const proposal = {
        id: first.proposal_id, action: "edit", target_case_id: "",
        case: first.case, before: null, status: "draft",
        _local_review: first.local_review ?? null,
      } as unknown as Proposal;
      setDraft({ proposal, review: first.local_review ?? null });
      setAiTarget(null);
      setAiInstruction("");
      invalidate();
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const draftAction = useMutation({
    mutationFn: ({ proposal, action, humanReview }: {
      proposal: Proposal; action: string; humanReview?: boolean;
    }) => api.post<Record<string, unknown>>(
      `/api/runs/${runId}/chat/proposals/${proposal.id}/${action}`
      + (action === "save" && humanReview ? "?human_review=true" : "")),
    onSuccess: (_data, variables) => {
      if (variables.action === "save") {
        setDraft(null);
        invalidate();
        message.success(t("assistant.save"));
      } else {
        setDraft(null);
        invalidate();
        message.success(t("assistant.discard"));
      }
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const saveVersion = useMutation({
    mutationFn: () => api.post<{ file: string; changed_case_ids: string[] }>(
      `/api/runs/${runId}/cases/save`, { expected_rows_hash: casesQuery.data?.rows_hash ?? "" }),
    onSuccess: (data) => {
      setSaveOpen(false);
      invalidate();
      modal.success({
        title: t("cases.versionSaved", { file: data.file }),
        content: `${t("cases.changedCases")}: ${(data.changed_case_ids ?? []).join(", ") || "—"}`,
      });
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const enterEditing = async (targetRunId: string) => {
    try {
      await app.switchWorkspace(targetRunId, "edit");
      setRunId(targetRunId);
      setManualRunPicker(false);
      navigate(`/cases?run=${encodeURIComponent(targetRunId)}`);
      message.success(t("history.editWorkspace"));
    } catch (error) {
      message.error(errorMessage(error));
    }
  };

  const openEditor = (item: CaseItem | null) => {
    setEditingCase(item);
    setManualReview(null);
    form.setFieldsValue(item ? {
      requirement_id: item.requirement_id,
      scenario: item.scenario,
      preconditions: item.preconditions,
      test_data: item.test_data,
      test_steps: item.steps,
      expected_result: item.expected,
      test_type: item.test_type,
      priority: item.priority,
      review_status: item.review_status,
    } : {
      requirement_id: "",
      scenario: "",
      preconditions: "",
      test_data: "",
      test_steps: "",
      expected_result: "",
      test_type: "positive",
      priority: "P1",
      review_status: "待审核",
    });
    setEditorOpen(true);
  };

  const requirements = requirementsQuery.data?.items ?? [];
  const cases = casesQuery.data;
  const sorted = useMemo(() => {
    const items = [...(cases?.items ?? [])];
    if (sort === "case_id") items.sort((a, b) => a.case_id.localeCompare(b.case_id));
    if (sort === "requirement") items.sort((a, b) => a.requirement_id.localeCompare(b.requirement_id));
    return items;
  }, [cases, sort]);
  const activeCase = app.selectedCase?.runId === runId
    ? sorted.find((item) => item.case_id === app.selectedCase?.caseId)
    : undefined;

  const columns: ColumnsType<CaseItem> = [
    {
      title: t("cases.tableCase"), dataIndex: "case_id", width: 130,
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Text strong style={{ fontSize: 12 }}>{value}</Text>
          <Text type="secondary" style={{ fontSize: 11 }}>#{record.index}</Text>
        </Space>
      ),
    },
    {
      title: t("cases.tableRequirement"), dataIndex: "requirement_id", width: 150,
      render: (value: string, record) => (
        <Tooltip title={record.requirement_title}>
          <Space direction="vertical" size={2}>
            <Tag color="blue" style={{ marginInlineEnd: 0 }}>{value}</Tag>
            {record.ac_ref ? <Text type="secondary" style={{ fontSize: 11 }}>{formatAcRef(record.ac_ref, language)}</Text> : null}
          </Space>
        </Tooltip>
      ),
    },
    {
      title: t("cases.tableScenario"), dataIndex: "scenario", ellipsis: true,
      render: (value: string) => <Text style={{ fontSize: 12 }}>{value}</Text>,
    },
    {
      title: t("cases.tableExpected"), dataIndex: "expected", ellipsis: true,
      render: (value: string) => <Text type="secondary" style={{ fontSize: 12 }}>{value}</Text>,
    },
    { title: t("cases.tableType"), dataIndex: "test_type", width: 100 },
    { title: t("cases.tablePriority"), dataIndex: "priority", width: 90 },
    {
      title: t("cases.tableStatus"), dataIndex: "review_status", width: 130,
      render: (value: string, record) => editing ? (
        <Select
          size="small"
          value={value || "待审核"}
          style={{ width: 110 }}
          options={["待审核", "已确认", "需修改"].map((item) => ({ value: item, label: t(`status.${item === "待审核" ? "pending" : item === "已确认" ? "confirmed" : "needsFix"}`) }))}
          onChange={(status) => quickStatus.mutate({ caseId: record.case_id, status })}
        />
      ) : <StatusTag status={value} />,
    },
    {
      title: t("cases.sourceAndAudit"), key: "source_audit", width: 260,
      render: (_value, record) => {
        const provenance = record.provenance_counts || {};
        return (
          <Space direction="vertical" size={2}>
            <Space size={3} wrap>
              <Tooltip title={t("cases.originalOriginHint")}>
                <Tag color={record.original_origin === "Human Added" ? "purple" : "blue"}>
                  {caseSourceLabel(record.original_origin || "AI Generated", language)}
                </Tag>
              </Tooltip>
              {Object.entries(provenance)
                .filter(([tag]) => tag !== record.original_origin)
                .map(([tag, count]) => (
                  <Tag key={tag} color="geekblue">
                    {caseSourceLabel(tag, language)}{count > 1 ? ` ×${count}` : ""}
                  </Tag>
                ))}
            </Space>
            <Space size={3} wrap>
              <Tooltip title={t("cases.aiStatusHint")}>
                <Tag color={record.ai_review_status === "Verified" ? "green" : "gold"}>
                  AI: {aiStatusLabel(record.ai_review_status || "Unreviewed", language)}
                </Tag>
              </Tooltip>
              <Tooltip title={t("cases.humanStatusHint")}>
                <Tag>{t("cases.human")}: <StatusTag status={record.human_review_status || record.review_status} /></Tag>
              </Tooltip>
              {record.content_version ? <Tag>v{record.content_version}</Tag> : null}
              {record.governed_classification ? (
                <Tooltip
                  title={`${record.governed_classification_reason || ""}${
                    (record.governed_not_run_rounds ?? []).length
                      ? ` · NOT_RUN rounds: ${(record.governed_not_run_rounds ?? []).join(", ")}`
                      : ""}`}
                >
                  <Tag
                    color={record.governed_classification === "PASS"
                      ? "green"
                      : record.governed_classification === "FALSE" ? "red" : "orange"}
                  >
                    Agent: {record.governed_classification}
                  </Tag>
                </Tooltip>
              ) : null}
              {record.governed_classification === "NEED_HUMAN" && record.legal_version ? (
                <Tooltip title={record.legal_version}>
                  <Tag color="orange">LEGAL VERSION</Tag>
                </Tooltip>
              ) : null}
            </Space>
          </Space>
        );
      },
    },
    {
      title: t("common.actions"), key: "actions", width: 220,
      render: (_value, record) => (
        <Space size={4}>
          <Button size="small" icon={<EditOutlined />} disabled={editBlocked}
                  onClick={() => openEditor(record)} />
          <Tooltip title={record.ai_edit_allowed === false
            ? t("cases.humanAddedAiBlocked") : undefined}>
          <Dropdown
            trigger={["click"]}
            disabled={editBlocked || record.ai_edit_allowed === false}
            menu={{
              items: [
                { key: "regenerate", icon: <ExperimentOutlined />, label: t("cases.aiRegenerate") },
                { key: "edit", icon: <RobotOutlined />, label: t("cases.aiEdit") },
              ],
              onClick: ({ key }) => {
                setAiTarget({ caseItem: record, mode: key === "regenerate" ? "regenerate" : "edit" });
                setAiInstruction("");
              },
            }}
          >
            <Button size="small" icon={<RobotOutlined />}
                    disabled={editBlocked || record.ai_edit_allowed === false}>
              {t("cases.aiEdit")}
            </Button>
          </Dropdown>
          </Tooltip>
          <Tooltip title={t("cases.versionHistory")}>
            <Button size="small" icon={<HistoryOutlined />}
                    onClick={() => setHistoryCase(record)} />
          </Tooltip>
          <Button size="small" danger icon={<DeleteOutlined />} disabled={editBlocked}
                  onClick={() => modal.confirm({
                    title: t("cases.deleteCase"),
                    content: t("cases.confirmDelete", { caseId: record.case_id }),
                    okButtonProps: { danger: true },
                    onOk: () => deleteCase.mutateAsync(record.case_id),
                  })} />
        </Space>
      ),
    },
  ];

  const currentRun = app.editingRun?.run_id === runId ? app.editingRun
    : (runsQuery.data?.items ?? []).find((item) => item.run_id === runId) ?? null;

  return (
    <div>
      <p className="uat-page-desc">{t("cases.desc")}</p>
      <SectionCard
        title={(
          <Space wrap>
            <span>{t("cases.title")}</span>
            {runId ? <Tag className="uat-mono" color={editing ? "green" : "default"}>{runId}</Tag> : null}
            {currentRun ? <StatusTag status={currentRun.status} /> : null}
            {editing ? <Tag color="blue">{t("cases.currentRun")}</Tag> : null}
          </Space>
        )}
        subtitle={readonlyParam ? t("history.previewNotice") : t("cases.desc")}
        extra={(
          <Space wrap>
            <Select
              showSearch
              style={{ width: 280 }}
              placeholder={t("cases.selectRun")}
              value={runId || undefined}
              optionFilterProp="label"
              options={(runsQuery.data?.items ?? []).map((item) => ({
                value: item.run_id, label: `${item.run_id} · ${item.model || "—"}`,
              }))}
              onChange={(value) => {
                setRunId(value);
                setPage(1);
                setRequirementId("");
                setReviewStatus("");
                if (app.editingRun?.run_id === value) {
                  navigate(`/cases?run=${encodeURIComponent(value)}`);
                }
              }}
            />
            {runId && !editing ? (
              <Button type="primary" ghost icon={<EditOutlined />}
                      onClick={() => enterEditing(runId)}>
                {t("history.editWorkspace")}
              </Button>
            ) : null}
            <Button icon={<CommentOutlined />} type={chatOpen ? "default" : "primary"} ghost
                    onClick={() => setChatOpen((value) => !value)}>
              {t("cases.aiPanel")}
            </Button>
          </Space>
        )}
      >
        {!runId ? (
          <Empty description={t("cases.selectRun")}>
            <Button onClick={() => setManualRunPicker(true)}>{t("cases.selectRun")}</Button>
          </Empty>
        ) : (
          <Space direction="vertical" size={10} style={{ width: "100%" }}>
            {editBlocked ? (
              <Alert
                type="warning"
                showIcon
                message={readonlyParam ? t("history.previewNotice") : t("cases.noWorkspace")}
                description={t("history.enterEditHint")}
                action={runId ? (
                  <Button size="small" type="primary" ghost onClick={() => enterEditing(runId)}>
                    {t("history.editWorkspace")}
                  </Button>
                ) : undefined}
              />
            ) : null}
            <Space wrap>
              <Input.Search allowClear placeholder={t("history.searchPlaceholder")} style={{ width: 260 }}
                            onSearch={(value) => { setSearch(value); setPage(1); }} />
              <Select
                allowClear showSearch style={{ width: 230 }} placeholder={t("cases.requirementFilter")}
                optionFilterProp="label"
                value={requirementId || undefined}
                options={requirements.map((item) => ({
                  value: item.requirement_id,
                  label: `${item.requirement_id} · ${item.title}`,
                }))}
                onChange={(value) => { setRequirementId(value ?? ""); setPage(1); }}
              />
              <Select
                allowClear style={{ width: 150 }} placeholder={t("cases.statusFilter")}
                value={reviewStatus || undefined}
                options={[
                  { value: "待审核", label: t("status.pending") },
                  { value: "已确认", label: t("status.confirmed") },
                  { value: "需修改", label: t("status.needsFix") },
                ]}
                onChange={(value) => { setReviewStatus(value ?? ""); setPage(1); }}
              />
              <Select
                style={{ width: 150 }} value={sort} onChange={setSort}
                options={[
                  { value: "order", label: "Final order" },
                  { value: "case_id", label: "Case ID" },
                  { value: "requirement", label: "Requirement" },
                ]}
              />
              <Button icon={<PlusOutlined />} type="primary" disabled={editBlocked}
                      onClick={() => openEditor(null)}>{t("cases.addCase")}</Button>
              <Button icon={<SaveOutlined />} disabled={editBlocked}
                      onClick={() => setSaveOpen(true)}>{t("cases.saveVersion")}</Button>
              <Button icon={<HistoryOutlined />} onClick={() => setVersionsOpen(true)}>
                {t("cases.versions")} ({cases?.review.versions ?? 0})
              </Button>
              <Button onClick={() => setDeletedOpen(true)}>{t("cases.deletedCases")}</Button>
              <Button icon={<DownloadOutlined />}
                      href={downloadUrl(`/api/runs/${runId}/export?source=workspace`)}>
                {t("cases.export")}
              </Button>
            </Space>

            <Space size={8} wrap>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {cases?.source === "workspace" ? t("cases.workspaceSource") : t("cases.finalSource")}
              </Text>
              {analysisQuery.data ? (
                <Tag color="green">
                  {t("quality.confirmedCoverage")}: {analysisQuery.data.confirmed_requirements}
                  /{analysisQuery.data.requirement_count}
                </Tag>
              ) : null}
              <Tag>{cases?.total ?? 0} {t("common.rows")}</Tag>
              {cases?.data_version ? (
                <Text type="secondary" className="uat-mono" style={{ fontSize: 11 }}>
                  v:{cases.data_version}
                </Text>
              ) : null}
              {cases?.review.latest_version ? (
                <Tag color="green">{cases.review.latest_version}</Tag>
              ) : null}
            </Space>

            {casesQuery.error ? (
              <Alert type="error" showIcon message={errorMessage(casesQuery.error)} />
            ) : null}

            {analysisQuery.data ? (
              <Collapse
                ghost
                size="small"
                items={[{
                  key: "analysis",
                  label: `${t("quality.reviewAnalysis")} · ${analysisQuery.data.workspace_source}`,
                  children: (
                    <Space direction="vertical" size={8} style={{ width: "100%" }}>
                      <Space wrap>
                        <Tag color="blue">
                          candidate AC: {String((analysisQuery.data.candidate_coverage as Record<string, unknown>).candidate_covered ?? "—")}
                          /{String((analysisQuery.data.candidate_coverage as Record<string, unknown>).total_formal_acs ?? "—")}
                        </Tag>
                        <Tag>requirements: {analysisQuery.data.covered_requirements}/{analysisQuery.data.requirement_count}</Tag>
                        <Tag color="green">confirmed: {analysisQuery.data.confirmed_requirements}</Tag>
                        <Tag>
                          {t("quality.humanStats", {
                            confirmed: String((analysisQuery.data.human_decisions ?? {}).CONFIRMED ?? 0),
                            rejected: String((analysisQuery.data.human_decisions ?? {}).REJECTED ?? 0),
                            pending: String((analysisQuery.data.human_decisions ?? {}).PENDING ?? 0),
                          })}
                        </Tag>
                        <Tag color="orange">{analysisQuery.data.review_status}</Tag>
                      </Space>
                      <Table
                        rowKey="requirement_id"
                        size="small"
                        pagination={{ pageSize: 6 }}
                        dataSource={analysisQuery.data.traceability}
                        columns={[
                          { title: "Requirement", dataIndex: "requirement_id", width: 130 },
                          { title: t("quality.traceability"), dataIndex: "title" },
                          { title: "Cases", dataIndex: "case_ids",
                            render: (value: string[]) => value.join(", ") || "—" },
                          { title: t("status.confirmed"), dataIndex: "confirmed_case_ids", width: 160,
                            render: (value: string[]) => value.join(", ") || "—" },
                          { title: t("common.status"), dataIndex: "covered", width: 100,
                            render: (value: boolean) => <Tag color={value ? "green" : "red"}>
                              {value ? "COVERED" : "GAP"}</Tag> },
                        ]}
                      />
                    </Space>
                  ),
                }]}
              />
            ) : null}

            <Row gutter={[16, 16]}>
              <Col xs={24} xl={chatOpen ? 16 : 24}>
                <Table
                  rowKey="case_id"
                  size="small"
                  loading={casesQuery.isLoading}
                  columns={columns}
                  dataSource={sorted}
                  scroll={{ x: 1160 }}
                  onRow={(record) => ({
                    onClick: (event) => {
                      const target = event.target as HTMLElement;
                      if (target.closest("button, a, input, textarea, .ant-select, .ant-dropdown")) return;
                      setExpandedKey(record.case_id);
                      app.setSelectedCase({
                        runId,
                        caseId: record.case_id,
                        requirementId: record.requirement_id,
                      });
                    },
                    style: { cursor: "pointer" },
                  })}
                  expandable={{
                    expandedRowKeys: expandedKey ? [expandedKey] : [],
                    onExpandedRowsChange: (keys) => {
                      const key = String((keys as (string | number)[])[0] ?? "");
                      setExpandedKey(key);
                      const target = sorted.find((item) => item.case_id === key);
                      if (target) {
                        setRunId(runId);
                        app.setSelectedCase({ runId, caseId: target.case_id, requirementId: target.requirement_id });
                      }
                    },
                    expandedRowRender: (record) => (
                      <Space direction="vertical" size={6} style={{ width: "100%" }}>
                        <Descriptions size="small" column={2} bordered
                          items={[
                            { key: "case", label: "Case ID", children: record.case_id },
                            { key: "req", label: "Requirement", children: `${record.requirement_id} · ${record.requirement_title}` },
                            { key: "ac", label: "ac_ref", children: formatAcRef(record.ac_ref, language) || "—" },
                            { key: "ac_reason", label: "ac_reason", children: record.ac_reason || "—" },
                            { key: "scenario", label: t("cases.scenario"), children: record.scenario, span: 2 },
                            { key: "pre", label: t("cases.preconditions"), children: <span style={{ whiteSpace: "pre-wrap" }}>{record.preconditions || "—"}</span>, span: 2 },
                            { key: "data", label: t("cases.testData"), children: <span style={{ whiteSpace: "pre-wrap" }}>{record.test_data || "—"}</span>, span: 2 },
                            { key: "steps", label: t("cases.steps"), children: <span style={{ whiteSpace: "pre-wrap" }}>{record.steps || "—"}</span>, span: 2 },
                            { key: "expected", label: t("cases.expected"), children: <span style={{ whiteSpace: "pre-wrap" }}>{record.expected || "—"}</span>, span: 2 },
                          ]}
                        />
                        {record.requirement_acs.length ? (
                          <div>
                            <Text strong style={{ fontSize: 12 }}>Acceptance Criteria</Text>
                            {record.requirement_acs.map((ac, index) => (
                              <Paragraph key={index} type="secondary" style={{ fontSize: 12, marginBottom: 2 }}>
                                AC{index + 1}: {ac}
                              </Paragraph>
                            ))}
                          </div>
                        ) : null}
                        <Button size="small" onClick={() => openEditor(record)} disabled={editBlocked}>
                          {t("cases.editCase")}
                        </Button>
                      </Space>
                    ),
                  }}
                  pagination={{
                    current: page,
                    pageSize,
                    total: cases?.total ?? 0,
                    showSizeChanger: true,
                    pageSizeOptions: [10, 20, 50, 100],
                    showTotal: (total) => t("common.total", { total }),
                    onChange: (nextPage, nextSize) => { setPage(nextPage); setPageSize(nextSize); },
                  }}
                />
              </Col>
              {chatOpen ? (
                <Col xs={24} xl={8}>
                  <div style={{ position: "sticky", top: 72 }}>
                    <SectionCard title={t("cases.aiPanel")} size="small" extra={(
                      <Button size="small" type="link" onClick={() => setChatOpen(false)}>
                        {t("cases.collapse")}
                      </Button>
                    )}>
                      <ChatPanel runId={runId} readOnly={!editing} compact
                                 caseId={activeCase?.case_id ?? ""}
                                 caseVersion={activeCase?.content_version}
                                 onChanged={() => queryClient.invalidateQueries({ queryKey: ["cases", runId] })} />
                    </SectionCard>
                  </div>
                </Col>
              ) : null}
            </Row>
          </Space>
        )}
      </SectionCard>

      <Modal
        open={editorOpen}
        width={860}
        title={editingCase ? t("cases.editTitle", { caseId: editingCase.case_id })
          : t("cases.addTitle")}
        onCancel={() => { setEditorOpen(false); setEditingCase(null); setManualReview(null); }}
        okText={t("cases.saveCase")}
        confirmLoading={saveCase.isPending}
        onOk={() => form.submit()}
        destroyOnClose
      >
        <Form form={form} layout="vertical" onFinish={(values) => saveCase.mutate(values)}>
          <Alert type="info" showIcon message={t("cases.requirementLocked")} style={{ marginBottom: 12 }} />
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="requirement_id" label={t("cases.requirement")}
                         rules={[{ required: true }]}>
                <Select
                  showSearch optionFilterProp="label"
                  disabled={Boolean(editingCase)}
                  options={requirements.map((item) => ({
                    value: item.requirement_id,
                    label: `${item.requirement_id} · ${item.title}`,
                  }))}
                />
              </Form.Item>
            </Col>
            <Col span={6}>
              <Form.Item name="test_type" label={t("cases.tableType")}>
                <Select options={["positive", "negative", "boundary"].map((value) => ({
                  value, label: value }))} />
              </Form.Item>
            </Col>
            <Col span={6}>
              <Form.Item name="priority" label={t("cases.tablePriority")}>
                <Select options={["P0", "P1", "P2", "P3"].map((value) => ({ value, label: value }))} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="scenario" label={t("cases.scenario")} rules={[{ required: true }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="preconditions" label={t("cases.preconditions")}>
                <Input.TextArea rows={3} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="test_data" label={t("cases.testData")}>
                <Input.TextArea rows={3} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="test_steps" label={t("cases.steps")} rules={[{ required: true }]}>
            <Input.TextArea rows={4} />
          </Form.Item>
          <Form.Item name="expected_result" label={t("cases.expected")} rules={[{ required: true }]}>
            <Input.TextArea rows={3} />
          </Form.Item>
          {editingCase ? (
            <Form.Item name="review_status" label={t("cases.tableStatus")}>
              <Select options={[
                { value: "待审核", label: t("status.pending") },
                { value: "已确认", label: t("status.confirmed") },
                { value: "需修改", label: t("status.needsFix") },
              ]} />
            </Form.Item>
          ) : null}
          <Space>
            <Button icon={<ExperimentOutlined />} loading={reviewDraft.isPending}
                    onClick={() => reviewDraft.mutate(form.getFieldsValue(true) as CaseFormValues)}>
              {t("cases.localReview")}
            </Button>
            <Text type="secondary" style={{ fontSize: 11 }}>{t("quality.modelCallsZero")}</Text>
          </Space>
          {manualReview ? (
            <Alert
              style={{ marginTop: 10 }}
              type={manualReview.decision?.includes("PASS") ? "success" : "warning"}
              showIcon
              message={`${t("cases.reviewDecision")}: ${reviewDecisionLabel(manualReview.decision, language)}`}
              description={(manualReview.reasons ?? []).map((reason) => reviewReasonLabel(reason, language)).join("；") || manualReview.python_status}
            />
          ) : null}
        </Form>
      </Modal>

      <Modal
        open={Boolean(aiTarget)}
        title={aiTarget?.mode === "regenerate" ? t("cases.aiRegenerate") : t("cases.aiEdit")}
        onCancel={() => setAiTarget(null)}
        okText={aiTarget?.mode === "regenerate" ? t("cases.runRegenerate") : t("cases.runAiEdit")}
        confirmLoading={aiDraft.isPending}
        onOk={() => {
          if (!aiTarget) return;
          if (aiTarget.mode === "edit" && !aiInstruction.trim()) {
            message.warning(t("cases.instructionPlaceholder"));
            return;
          }
          aiDraft.mutate({ caseItem: aiTarget.caseItem, mode: aiTarget.mode,
                           instruction: aiInstruction.trim() });
        }}
      >
        {aiTarget ? (
          <Space direction="vertical" size={8} style={{ width: "100%" }}>
            <Alert type="info" showIcon
                   message={`${aiTarget.caseItem.case_id} · ${aiTarget.caseItem.requirement_id}`}
                   description={aiTarget.caseItem.scenario} />
            <Text type="secondary" style={{ fontSize: 12 }}>{t("cases.localReview")} · {t("cases.confirmSaveDraft")}</Text>
            <Input.TextArea rows={4} value={aiInstruction}
                            placeholder={t("cases.instructionPlaceholder")}
                            onChange={(event) => setAiInstruction(event.target.value)} />
          </Space>
        ) : null}
      </Modal>

      <Drawer
        open={Boolean(draft)}
        width={760}
        title={t("cases.aiDraftTitle")}
        onClose={() => setDraft(null)}
        destroyOnClose
        extra={draft ? (
          <Space>
            <Tooltip title={draft.proposal._review_trusted !== true
              || (draft.review?.decision !== "LOCAL_REVIEW_PASSED"
                  && draft.review?.candidate_class !== "NEED_HUMAN")
              ? (draft.proposal._review_trust_error || t("assistant.saveBlockedReason"))
              : undefined}>
              <Button type="primary" loading={draftAction.isPending}
                disabled={draft.proposal._review_trusted !== true
                  || draft.review?.decision !== "LOCAL_REVIEW_PASSED"}
                onClick={() => {
                  modal.confirm({
                    title: t("cases.confirmSaveDraft"),
                    content: t("assistant.desc"),
                    onOk: () => draftAction.mutateAsync({ proposal: draft.proposal, action: "save" }),
                  });
                }}>{t("cases.confirmSaveDraft")}</Button>
            </Tooltip>
            {draft.review?.candidate_class === "NEED_HUMAN"
              && draft.proposal._review_trusted === true ? (
              <Button danger loading={draftAction.isPending}
                onClick={() => modal.confirm({
                  title: t("assistant.saveWithHumanReview"),
                  content: t("assistant.needHumanRiskWarning"),
                  okButtonProps: { danger: true },
                  onOk: () => draftAction.mutateAsync({
                    proposal: draft.proposal, action: "save", humanReview: true }),
                })}>{t("assistant.saveWithHumanReview")}</Button>
            ) : null}
            <Button onClick={() => draftAction.mutate({ proposal: draft.proposal, action: "discard" })}>
              {t("cases.discardDraft")}
            </Button>
          </Space>
        ) : null}
      >
        {draft ? (
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Space size={6} wrap>
              <Tag color="blue">{draft.proposal.action}</Tag>
              {draft.proposal.target_case_id ? <Tag>{draft.proposal.target_case_id}</Tag> : null}
              <Text type="secondary" style={{ fontSize: 11 }}>{draft.proposal.id.slice(0, 8)}</Text>
            </Space>
            {draft.review ? (
              <Alert
                type={draft.review.decision === "LOCAL_REVIEW_PASSED"
                  && draft.proposal._review_trusted === true ? "success" : "warning"}
                showIcon
                message={`${t("cases.reviewDecision")}: ${reviewDecisionLabel(draft.review.decision, language)} · ${draft.review.python_status ?? ""}`}
                description={[
                  ...(draft.review.reasons ?? []).map((reason) => reviewReasonLabel(reason, language)),
                  ...(typeof draft.review.repair_attempts === "number" && draft.review.repair_attempts > 0
                    ? [t("assistant.repairAttempts", { count: draft.review.repair_attempts })] : []),
                ].join("；")}
              />
            ) : (
              <Alert type="info" showIcon message={t("cases.localReview")}
                     description={t("quality.modelCallsZero")} />
            )}
            <JsonBlock value={draft.proposal.case} title={t("cases.draftPreview")} />
          </Space>
        ) : null}
      </Drawer>

      <Modal
        open={deletedOpen}
        title={t("cases.deletedCases")}
        onCancel={() => setDeletedOpen(false)}
        footer={null}
        width={760}
      >
        <Table
          rowKey="case_id"
          size="small"
          loading={deletedQuery.isLoading}
          dataSource={deletedQuery.data?.items ?? []}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: "Case ID", dataIndex: "case_id", width: 150 },
            { title: t("cases.originalOrigin"), dataIndex: "original_origin", width: 140 },
            { title: t("history.tableDate"), dataIndex: "deleted_at", width: 180,
              render: (value: string) => localeDate(value, language) },
            { title: "", key: "restore", width: 130,
              render: (_v, record) => (
                <Button size="small" loading={restoreDeleted.isPending}
                        onClick={() => restoreDeleted.mutate(record.case_id)}>
                  {t("cases.restoreCase")}
                </Button>
              ) },
          ]}
        />
      </Modal>

      <Modal
        open={Boolean(historyCase)}
        title={`${t("cases.versionHistory")} · ${historyCase?.case_id ?? ""}`}
        onCancel={() => setHistoryCase(null)}
        footer={null}
        width={720}
      >
        <Table
          rowKey="id"
          size="small"
          loading={revisionsQuery.isLoading}
          dataSource={revisionsQuery.data?.items ?? []}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: "ID", dataIndex: "id", width: 60 },
            { title: t("cases.changeTypes"), dataIndex: "action", width: 150 },
            { title: t("history.tableDate"), dataIndex: "created_at", width: 180,
              render: (value: string) => localeDate(value, language) },
            { title: "", key: "rollback", width: 110,
              render: (_v, record) => (
                <Button size="small" loading={rollbackMutation.isPending}
                        onClick={() => modal.confirm({
                          title: t("cases.rollbackConfirm"),
                          okButtonProps: { danger: true },
                          onOk: () => rollbackMutation.mutateAsync(record.id),
                        })}>{t("cases.rollback")}</Button>
              ) },
          ]}
        />
      </Modal>

      <Drawer
        open={versionsOpen}
        width={720}
        title={t("cases.versions")}
        onClose={() => setVersionsOpen(false)}
      >
        <Table
          rowKey="file"
          size="small"
          loading={versionsQuery.isLoading}
          dataSource={versionsQuery.data?.items ?? []}
          pagination={false}
          columns={[
            { title: "Version", dataIndex: "version", width: 80 },
            { title: t("cases.changedCases"), dataIndex: "changed_case_ids",
              render: (value: string[]) => value.length ? value.join(", ") : "—" },
            { title: t("cases.changeTypes"), dataIndex: "change_types", width: 150 },
            { title: t("history.tableDate"), dataIndex: "saved_at", width: 160,
              render: (value: string) => localeDate(value, language) },
            { title: "Size", dataIndex: "size", width: 90, render: (value: number) => humanSize(value) },
            { title: "", key: "download", width: 70,
              render: (_v, record) => (
                <Button size="small" icon={<DownloadOutlined />}
                        href={downloadUrl(`/api/runs/${runId}/export/review/${record.file}`)} />
              ) },
          ]}
        />
      </Drawer>

      <Modal
        open={saveOpen}
        title={t("cases.saveVersionTitle")}
        onCancel={() => setSaveOpen(false)}
        okText={t("common.confirm")}
        confirmLoading={saveVersion.isPending}
        onOk={() => saveVersion.mutate()}
      >
        <Space direction="vertical" size={8}>
          <Text>{t("cases.desc")}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>
            Run: <span className="uat-mono">{runId}</span> · {cases?.total ?? 0} {t("common.rows")}
          </Text>
          <Alert type="warning" showIcon message={t("cases.versionSaved", { file: "UAT_Reviewed_vNNN_generated.xlsx" })} />
        </Space>
      </Modal>

      <Modal
        open={manualRunPicker}
        title={t("cases.selectRun")}
        onCancel={() => setManualRunPicker(false)}
        footer={null}
      >
        <Select
          showSearch style={{ width: "100%" }} optionFilterProp="label"
          options={(runsQuery.data?.items ?? []).map((item) => ({
            value: item.run_id, label: `${item.run_id} · ${item.model || "—"}`,
          }))}
          onChange={(value) => enterEditing(value)}
        />
      </Modal>
    </div>
  );
}

function splitLines(value: string): string[] {
  return String(value || "").split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
}
