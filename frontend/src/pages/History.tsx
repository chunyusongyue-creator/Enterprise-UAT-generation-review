import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, App as AntApp, Button, Descriptions, Drawer, Empty, Input, Modal, Select, Space, Table,
  Tabs, Tag, Tooltip, Typography,
} from "antd";
import {
  DeleteOutlined, DownloadOutlined, EditOutlined, HistoryOutlined, ReloadOutlined, SyncOutlined,
} from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import { api, downloadUrl, errorMessage, humanSize } from "../api/client";
import type { ChatData, QualityResponse, RequirementItem, ReviewVersion, RunItem, RunListResponse } from "../api/types";
import { localeDate, useI18n } from "../i18n";
import { localizeLogLines } from "../utils/logLocalization";
import { formatLogBytes } from "../utils/logMetrics";
import { useApp } from "../state/AppContext";
import { SectionCard } from "../components/SectionCard";
import { StatusTag } from "../components/StatusTag";
import { JsonBlock } from "../components/JsonBlock";

const { Text, Paragraph } = Typography;

interface RunDetail {
  run_id: string;
  display_name?: string;
  folder_name: string;
  manifest: Record<string, unknown>;
  summary: Record<string, unknown>;
  summary_source: string;
  failure: { pipeline_status: string; gate_status: string; blocking_reasons: Record<string, unknown>[] };
  requirements: RequirementItem[];
  files: { name: string; size: number; modified: string }[];
  log_source: string;
  task_context: Record<string, unknown>;
  job: Record<string, unknown> | null;
  final_excel: string;
  initial_excel: string;
  review_versions: ReviewVersion[];
  governed_repair?: {
    available: boolean;
    max_rounds: number;
    counts: Record<string, number>;
    case_count: number;
    excluded_cases: Record<string, unknown>[];
    rollbacks: Record<string, unknown>[];
    rounds: { round: number; status: string; batch_count: number; batch_size_config: number;
      authorized_case_ids: string[]; repair_statuses: { case_id: string; status: string }[] }[];
  };
}

export function History() {
  const { t, language } = useI18n();
  const app = useApp();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { modal, message } = AntApp.useApp();
  const [searchParams, setSearchParams] = useSearchParams();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [demo, setDemo] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [selected, setSelected] = useState<string>(searchParams.get("run") ?? "");
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteConfirm, setDeleteConfirm] = useState("");
  const [renameOpen, setRenameOpen] = useState(false);
  const [renameName, setRenameName] = useState("");
  const [previousRun, setPreviousRun] = useState("");
  const [activeTab, setActiveTab] = useState("summary");
  const openedFromQuery = useRef(false);

  const listQuery = useQuery({
    queryKey: ["runs", search, status, demo, page, pageSize],
    queryFn: ({ signal }) => api.get<RunListResponse>(
      `/api/runs?search=${encodeURIComponent(search)}&status=${encodeURIComponent(status)}`
      + `&demo=${encodeURIComponent(demo)}&page=${page}&page_size=${pageSize}`, signal),
    staleTime: 30_000,
  });

  const detailQuery = useQuery({
    queryKey: ["run", selected],
    queryFn: ({ signal }) => api.get<RunDetail>(`/api/runs/${selected}`, signal),
    enabled: Boolean(selected),
    staleTime: 60_000,
    retry: 0,
  });

  const chatQuery = useQuery({
    queryKey: ["chat", selected, "history"],
    queryFn: ({ signal }) => api.get<ChatData>(`/api/runs/${selected}/chat?message_limit=60`, signal),
    enabled: Boolean(selected),
    retry: 0,
  });

  const logQuery = useQuery({
    queryKey: ["run-log", selected],
    queryFn: ({ signal }) => api.get<{ lines: string[]; total_lines: number;
      total_bytes?: number; source: string }>(
      `/api/runs/${selected}/log?limit=4000`, signal),
    enabled: Boolean(selected) && activeTab === "logs",
    staleTime: 30_000,
    retry: 0,
  });

  const qualityQuery = useQuery({
    queryKey: ["quality", selected, "summary"],
    queryFn: ({ signal }) => api.get<QualityResponse>(`/api/runs/${selected}/quality/summary`, signal),
    enabled: Boolean(selected),
    retry: 0,
  });

  useEffect(() => {
    const runId = searchParams.get("run");
    if (!runId || openedFromQuery.current) return;
    openedFromQuery.current = true;
    setSelected(runId);
  }, [searchParams]);

  const detail = detailQuery.data;
  const summary = (detail?.summary ?? {}) as Record<string, unknown>;

  const resumeMutation = useMutation({
    mutationFn: (runId: string) => api.post(`/api/tasks/${runId}/resume`),
    onSuccess: () => {
      message.success(t("history.resume"));
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const deleteMutation = useMutation({
    mutationFn: (runId: string) => api.del<{ quarantined_to: string }>(
      `/api/runs/${runId}`, { confirm: deleteConfirm, mode: "quarantine" }),
    onSuccess: (result) => {
      message.success(t("history.deleted", { path: result.quarantined_to }));
      setDeleteOpen(false);
      setDeleteConfirm("");
      setSelected("");
      setSearchParams({});
      queryClient.invalidateQueries({ queryKey: ["runs"] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const renameMutation = useMutation({
    mutationFn: () => api.post<{ display_name: string; folder_name: string }>(
      `/api/runs/${selected}/rename`, { new_name: renameName }),
    onSuccess: (data) => {
      setRenameOpen(false);
      message.success(`${t("history.rename")}: ${data.display_name || data.folder_name}`);
      queryClient.invalidateQueries({ queryKey: ["runs"] });
      queryClient.invalidateQueries({ queryKey: ["run", selected] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const demoMutation = useMutation({
    mutationFn: () => api.post<{ run_id: string }>("/api/tools/demo/run?language=" + language),
    onSuccess: (data) => {
      message.success(t("history.demoHint"));
      queryClient.invalidateQueries({ queryKey: ["runs"] });
      setPreviousRun(selected);
      setSelected(data.run_id);
      setSearchParams({ run: data.run_id });
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const openRun = (runId: string) => {
    if (selected && selected !== runId) setPreviousRun(selected);
    setSelected(runId);
    setSearchParams({ run: runId });
  };

  const backToPrevious = () => {
    if (!previousRun) return;
    const target = previousRun;
    setPreviousRun("");
    setSelected(target);
    setSearchParams({ run: target });
  };

  const enterEdition = async (runId: string) => {
    try {
      await app.switchWorkspace(runId, "edit");
      message.success(t("history.editWorkspace"));
      navigate(`/cases?run=${encodeURIComponent(runId)}`);
    } catch (error) {
      message.error(errorMessage(error));
    }
  };

  const openPreviewCases = (runId: string) => {
    navigate(`/cases?run=${encodeURIComponent(runId)}&readonly=1`);
  };

  const columns: ColumnsType<RunItem> = [
    {
      title: t("history.tableRun"), dataIndex: "run_id", width: 230,
      render: (value: string, record) => (
        <Space direction="vertical" size={2}>
          <Button type="link" style={{ padding: 0, height: "auto" }}
                  onClick={() => openRun(value)}>
            {record.display_name || <span className="uat-mono">{value}</span>}
          </Button>
          {record.display_name ? (
            <Text type="secondary" className="uat-mono" style={{ fontSize: 11 }}>
              {t("history.originalRunId")}: {value}
            </Text>
          ) : null}
          {record.display_name !== record.folder_name ? (
            <Text type="secondary" style={{ fontSize: 11 }}>{record.folder_name}</Text>
          ) : null}
          <Space size={4}>
            {record.demo ? <Tag color="purple">{t("history.demoTag")}</Tag> : null}
            {record.resumable ? <Tag color="gold">{t("history.resumable")}</Tag> : null}
          </Space>
        </Space>
      ),
    },
    {
      title: t("history.tableInput"), dataIndex: "input_file_name", width: 220,
      render: (value: string) => <Text style={{ fontSize: 12 }}>{value || "—"}</Text>,
    },
    {
      title: t("history.tableModel"), dataIndex: "model", width: 190,
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Text style={{ fontSize: 12 }}>{value || "—"} · {record.prompt_version || "—"}</Text>
          <Text type="secondary" style={{ fontSize: 11 }}>{record.backend || "—"}</Text>
        </Space>
      ),
    },
    {
      title: t("history.tableStatus"), dataIndex: "status", width: 150,
      render: (value: string, record) => (
        <Space direction="vertical" size={2}>
          <StatusTag status={value} />
          <Text type="secondary" style={{ fontSize: 11 }}>{record.status_reason || ""}</Text>
        </Space>
      ),
    },
    {
      title: t("history.tableDate"), dataIndex: "generated_at", width: 150,
      render: (value: string) => <Text type="secondary" style={{ fontSize: 12 }}>{localeDate(value, language)}</Text>,
    },
    {
      title: t("history.tableCases"), dataIndex: "has_final_excel", width: 80,
      render: (value: boolean) => value ? <Tag color="green">Final</Tag> : <Tag>—</Tag>,
    },
    {
      title: t("common.actions"), key: "actions", width: 220,
      render: (_value, record) => (
        <Space size={4} wrap>
          <Button size="small" onClick={() => openRun(record.run_id)}>
            {t("history.preview")}
          </Button>
          {record.has_final_excel ? (
            <Button size="small" icon={<DownloadOutlined />}
                    href={downloadUrl(`/api/runs/${record.run_id}/export`)}>
              {t("history.export")}
            </Button>
          ) : null}
          {record.has_final_excel ? (
            <Button size="small" type="primary" ghost icon={<EditOutlined />}
                    onClick={() => enterEdition(record.run_id)}>
              {t("history.editWorkspace")}
            </Button>
          ) : null}
        </Space>
      ),
    },
  ];

  const summaryItems = [
    ["pipeline_completed", summary.pipeline_completed],
    ["final_pipeline_status", summary.final_pipeline_status],
    ["final_gate_status", summary.final_gate_status],
    ["graph_status", summary.graph_status],
    ["requirement_count", summary.requirement_count],
    ["formal_ac_count", summary.formal_ac_count],
    ["initial_test_case_count", summary.initial_test_case_count],
    ["final_test_case_count", summary.final_test_case_count],
    ["python_quality_status", summary.python_quality_status],
    ["validator_status", summary.validator_status],
    ["validator_counts_v1", summary.validator_counts_v1],
    ["validator_counts_v2", summary.validator_counts_v2],
    ["validator_counts_evidence_v1", summary.validator_counts_evidence_v1],
    ["reviewer_status", summary.reviewer_status],
    ["repair_rounds", summary.repair_rounds],
    ["repair_batch_count", summary.repair_batch_count],
    ["react_model_calls", summary.react_model_calls],
    ["react_tool_calls", summary.react_tool_calls],
    ["case_classification_counts", summary.case_classification_counts],
    ["initial_coverage_rate", summary.initial_coverage_rate],
    ["final_coverage_rate", summary.final_coverage_rate],
    ["traceability_status", summary.traceability_status],
    ["quality_score", summary.quality_score],
    ["quality_scored_cases", summary.quality_scored_cases],
    ["input_tokens", summary.input_tokens],
    ["output_tokens", summary.output_tokens],
    ["total_tokens", summary.total_tokens],
    ["token_usage_status", summary.token_usage_status],
    ["model_stage_attempts", summary.model_stage_attempts],
    ["wall_elapsed_seconds", summary.wall_elapsed_seconds],
  ] as [string, unknown][];

  return (
    <div>
      <p className="uat-page-desc">{t("history.desc")}</p>
      <SectionCard
        title={t("history.title")}
        subtitle={t("history.previewNotice")}
        extra={
          <Space wrap>
            <Input.Search allowClear placeholder={t("history.searchPlaceholder")} style={{ width: 300 }}
                          onSearch={(value) => { setSearch(value); setPage(1); }} />
            <Select
              value={status} style={{ width: 150 }}
              options={[
                { value: "", label: t("common.all") },
                { value: "completed", label: t("status.completed") },
                { value: "failed", label: t("status.failed") },
                { value: "incomplete", label: t("status.incomplete") },
              ]}
              onChange={(value) => { setStatus(value); setPage(1); }}
            />
            <Select
              value={demo} style={{ width: 130 }}
              options={[
                { value: "", label: t("history.demoTag") + ": " + t("common.all") },
                { value: "false", label: "Production" },
                { value: "true", label: t("history.demoTag") },
              ]}
              onChange={(value) => { setDemo(value); setPage(1); }}
            />
            <Button icon={<ReloadOutlined />}
                    onClick={() => queryClient.invalidateQueries({ queryKey: ["runs"] })}>
              {t("common.refresh")}
            </Button>
            <Button loading={demoMutation.isPending}
                    onClick={() => modal.confirm({
                      title: t("history.demoCreate"),
                      content: t("history.demoHint"),
                      onOk: () => demoMutation.mutateAsync(),
                    })}>{t("history.demoCreate")}</Button>
          </Space>
        }
      >
        <Table
          rowKey="run_id"
          size="small"
          loading={listQuery.isLoading}
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          scroll={{ x: 1320 }}
          locale={{ emptyText: <Empty description={t("tasks.empty")} /> }}
          pagination={{
            current: page,
            pageSize,
            total: listQuery.data?.total ?? 0,
            showSizeChanger: true,
            pageSizeOptions: [10, 25, 50, 100],
            showTotal: (total) => t("common.total", { total }),
            onChange: (nextPage, nextSize) => { setPage(nextPage); setPageSize(nextSize); },
          }}
        />
      </SectionCard>

      <Drawer
        open={Boolean(selected)}
        width={980}
        destroyOnClose
        onClose={() => { setSelected(""); setSearchParams({}); }}
        title={(
          <Space wrap>
            <HistoryOutlined />
            <span>{t("history.detailTitle")}</span>
            <Text className="uat-mono" type="secondary">{selected}</Text>
            {detail ? <StatusTag status={detail.summary_source ? "completed" : "incomplete"} text={detail.folder_name} /> : null}
          </Space>
        )}
        extra={(
          <Space wrap>
            {previousRun ? (
              <Button onClick={backToPrevious}>{t("history.back")}</Button>
            ) : null}
            {detail ? (
              <Button onClick={() => { setRenameName(detail.display_name || detail.folder_name); setRenameOpen(true); }}>
                {t("history.rename")}
              </Button>
            ) : null}
            {detail?.final_excel ? (
              <Button icon={<DownloadOutlined />} href={downloadUrl(`/api/runs/${selected}/export`)}>
                {t("history.export")}
              </Button>
            ) : null}
            {detail?.final_excel ? (
              <Button type="primary" ghost icon={<EditOutlined />} onClick={() => enterEdition(selected)}>
                {t("history.editWorkspace")}
              </Button>
            ) : null}
            {detail && !detail.final_excel ? (
              <Button icon={<SyncOutlined />} loading={resumeMutation.isPending} onClick={() => {
                modal.confirm({
                  title: t("history.resume"),
                  content: t("tasks.resumeConfirm"),
                  onOk: () => resumeMutation.mutateAsync(selected),
                });
              }}>{t("history.resume")}</Button>
            ) : null}
            <Button danger icon={<DeleteOutlined />} onClick={() => setDeleteOpen(true)}>
              {t("history.delete")}
            </Button>
          </Space>
        )}
      >
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message={t("history.previewNotice")}
               description={t("history.enterEditHint")} />
        {detailQuery.error ? <Alert type="error" showIcon message={errorMessage(detailQuery.error)} /> : null}
        {detail ? (
          <Tabs
            activeKey={activeTab}
            onChange={setActiveTab}
            items={[
              {
                key: "summary",
                label: t("history.summary"),
                children: (
                  <Space direction="vertical" size={12} style={{ width: "100%" }}>
                    {!detail.summary_source ? (
                      <Alert type="warning" showIcon message={t("history.noSummary")} />
                    ) : null}
                    <Descriptions size="small" bordered column={2}
                      items={[
                        { key: "display", label: t("history.displayName"),
                          children: detail.display_name || "—" },
                        { key: "runid", label: t("history.originalRunId"),
                          children: <span className="uat-mono">{detail.run_id}</span> },
                        { key: "folder", label: t("history.tableRun"), children: detail.folder_name },
                        { key: "source", label: t("history.summarySource"),
                          children: detail.summary_source === "live_original_log"
                            ? t("history.liveSummary")
                            : detail.summary_source || "artifacts" },
                        { key: "manifest_model", label: t("header.model"),
                          children: String(detail.manifest.model ?? "—") },
                        { key: "manifest_backend", label: t("header.backend"),
                          children: String(detail.manifest.llm_backend ?? "—") },
                        { key: "manifest_prompt", label: t("workbench.prompt"),
                          children: String(detail.manifest.generator_prompt_version ?? "—") },
                        ...summaryItems.map(([key, value]) => ({
                          key, label: key, children: value === undefined || value === null || value === ""
                            ? "—" : (typeof value === "object" ? JSON.stringify(value) : String(value)),
                        })),
                      ]}
                    />
                    {detail.governed_repair?.available ? (
                      <Space wrap>
                        <Text strong>Governed Repair</Text>
                        <Tag color="blue">max {detail.governed_repair.max_rounds} rounds</Tag>
                        {Object.entries(detail.governed_repair.counts ?? {}).map(([key, value]) => (
                          <Tag key={key} color={key === "PASS" ? "green" : key === "FALSE" ? "red" : "orange"}>
                            {key}: {value}
                          </Tag>
                        ))}
                        {(detail.governed_repair.rounds ?? []).map((round) => (
                          <Tag key={round.round} color="geekblue">
                            R{round.round} {round.status} · {round.batch_count} batch(es)
                          </Tag>
                        ))}
                        {(detail.governed_repair.rollbacks ?? []).length ? (
                          <Tag color="orange">
                            rollbacks: {(detail.governed_repair.rollbacks ?? []).length}
                          </Tag>
                        ) : null}
                      </Space>
                    ) : null}
                    {detail.failure.blocking_reasons.length ? (
                      <div>
                        <Text strong>{t("history.failureReason")}</Text>
                        <Alert style={{ marginTop: 6 }} type="error" showIcon
                               message={detail.failure.pipeline_status}
                               description={detail.failure.blocking_reasons.map((item) =>
                                 String(item.message ?? item.code ?? "")).join("\n")} />
                      </div>
                    ) : null}
                    <details>
                      <summary style={{ cursor: "pointer", color: "#1c4e8f" }}>{t("quality.rawJson")}</summary>
                      <div style={{ marginTop: 8 }}>
                        <JsonBlock value={{ manifest: detail.manifest, summary: detail.summary,
                                            failure: detail.failure, task_context: detail.task_context }} />
                      </div>
                    </details>
                  </Space>
                ),
              },
              {
                key: "requirements",
                label: `${t("history.requirements")} (${detail.requirements.length})`,
                children: detail.requirements.length ? (
                  <Space direction="vertical" size={10} style={{ width: "100%" }}>
                    {detail.requirements.map((item) => (
                      <div key={item.requirement_id} style={{ border: "1px solid #e3e9f2",
                                                             borderRadius: 6, padding: 10 }}>
                        <Space size={8} wrap>
                          <Tag color="blue">{item.requirement_id}</Tag>
                          <Text strong>{item.title}</Text>
                        </Space>
                        <Paragraph style={{ margin: "6px 0", fontSize: 12 }}>{item.description}</Paragraph>
                        <Space direction="vertical" size={2}>
                          {item.acceptance_criteria.map((ac, index) => (
                            <Text key={index} type="secondary" style={{ fontSize: 12 }}>AC{index + 1}: {ac}</Text>
                          ))}
                        </Space>
                      </div>
                    ))}
                  </Space>
                ) : <Empty description={t("quality.noData")} />,
              },
              {
                key: "cases",
                label: t("history.originalCases"),
                children: (
                  <Space direction="vertical" size={10}>
                    <Paragraph type="secondary">{t("history.enterEditHint")}</Paragraph>
                    <Space wrap>
                      <Button onClick={() => openPreviewCases(selected)}>{t("history.originalCases")}</Button>
                      <Button href={downloadUrl(`/api/runs/${selected}/export?source=latest_version`)}>
                        {t("cases.export")}
                      </Button>
                    </Space>
                    <Text type="secondary">
                      Final: {detail.final_excel || "—"} · Initial: {detail.initial_excel || "—"}
                    </Text>
                  </Space>
                ),
              },
              {
                key: "chat",
                label: `${t("history.chat")} (${chatQuery.data?.messages.length ?? 0})`,
                children: chatQuery.data ? (
                  <Space direction="vertical" size={8} style={{ width: "100%" }}>
                    {!chatQuery.data.available ? <Empty description={t("assistant.noChat")} /> : null}
                    {chatQuery.data.messages.map((item, index) => (
                      <div key={index} className={`uat-chat-bubble ${item.role === "user" ? "uat-chat-user" : "uat-chat-assistant"}`}>
                        <Text strong style={{ fontSize: 12 }}>{item.role}</Text>
                        <div>{item.content}</div>
                        <Text type="secondary" style={{ fontSize: 11 }}>{localeDate(item.created_at, language)}</Text>
                      </div>
                    ))}
                    {chatQuery.data.proposals.length ? (
                      <div>
                        <Text strong>{t("assistant.proposals")}</Text>
                        <JsonBlock value={chatQuery.data.proposals.map((item) => ({
                          id: item.id, action: item.action, target: item.target_case_id,
                          status: item.status, review: item._local_review?.decision,
                          created_at: item.created_at,
                        }))} maxHeight={220} />
                      </div>
                    ) : null}
                    <Button href={downloadUrl(`/api/runs/${selected}/export/chat`)}
                            icon={<DownloadOutlined />}>
                      {t("assistant.historyExport")}
                    </Button>
                  </Space>
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "quality",
                label: t("history.quality"),
                children: qualityQuery.data ? (
                  <Space direction="vertical" size={10} style={{ width: "100%" }}>
                    <Descriptions size="small" bordered column={2}
                      items={[
                        { key: "pipeline", label: t("quality.pipelineStatus"), children: qualityQuery.data.pipeline_status || "—" },
                        { key: "gate", label: t("quality.gateStatus"), children: qualityQuery.data.gate_status || "—" },
                        { key: "counts", label: t("quality.countsV2"),
                          children: JSON.stringify(qualityQuery.data.counts_v2) },
                        { key: "coverage", label: t("quality.coverage"),
                          children: `${qualityQuery.data.coverage.candidate_covered ?? "—"} / ${qualityQuery.data.coverage.total_formal_acs ?? "—"}` },
                      ]}
                    />
                    <Button onClick={() => navigate(`/quality?run=${encodeURIComponent(selected)}`)}>
                      {t("history.quality")}
                    </Button>
                  </Space>
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "logs",
                label: t("history.executionLogs"),
                children: (
                  <Space direction="vertical" size={8} style={{ width: "100%" }}>
                    <Space wrap>
                      <Text type="secondary">{t("history.chatLogNote")}</Text>
                      <Tag>{t("history.logSource")}: {logQuery.data?.source ?? "—"}</Tag>
                      <Tag>{formatLogBytes(logQuery.data?.total_bytes)}</Tag>
                      <Button href={downloadUrl(`/api/runs/${selected}/export/log`)}>
                        {t("history.downloadLog")}
                      </Button>
                    </Space>
                    {logQuery.error ? (
                      <Alert type="warning" showIcon message={t("history.logUnavailable")} />
                    ) : (
                      <pre className="uat-log">
                        {logQuery.data?.lines?.length
                          ? localizeLogLines(logQuery.data.lines, language).join("\n")
                          : (logQuery.isLoading ? t("common.loading") : t("history.logUnavailable"))}
                      </pre>
                    )}
                  </Space>
                ),
              },
              {
                key: "files",
                label: `${t("history.files")} (${detail.files.length})`,
                children: (
                  <Table
                    rowKey="name"
                    size="small"
                    pagination={false}
                    dataSource={detail.files}
                    columns={[
                      { title: "File", dataIndex: "name" },
                      { title: "Size", dataIndex: "size", width: 110,
                        render: (value: number) => humanSize(value) },
                      { title: "Modified", dataIndex: "modified", width: 170,
                        render: (value: string) => localeDate(value, language) },
                    ]}
                  />
                ),
              },
              {
                key: "versions",
                label: `${t("history.reviewVersions")} (${detail.review_versions.length})`,
                children: detail.review_versions.length ? (
                  <Table
                    rowKey="file"
                    size="small"
                    pagination={false}
                    dataSource={detail.review_versions}
                    columns={[
                      { title: "Version", dataIndex: "version", width: 80 },
                      { title: t("cases.tableCase"), dataIndex: "changed_case_ids",
                        render: (value: string[]) => value.length ? value.join(", ") : "—" },
                      { title: t("cases.changeTypes"), dataIndex: "change_types", width: 160 },
                      { title: t("history.tableDate"), dataIndex: "saved_at", width: 160,
                        render: (value: string) => localeDate(value, language) },
                      { title: "", key: "download", width: 90,
                        render: (_v, record) => (
                          <Tooltip title={record.file}>
                            <Button size="small" icon={<DownloadOutlined />}
                                    href={downloadUrl(`/api/runs/${selected}/export/review/${record.file}`)} />
                          </Tooltip>
                        ) },
                    ]}
                  />
                ) : <Empty description={t("quality.noData")} />,
              },
            ]}
          />
        ) : detailQuery.isLoading ? <Text>{t("common.loading")}</Text> : <Empty />}
      </Drawer>

      <Modal
        open={renameOpen}
        title={t("history.renameTitle")}
        onCancel={() => setRenameOpen(false)}
        okText={t("common.save")}
        confirmLoading={renameMutation.isPending}
        onOk={() => renameName.trim() && renameMutation.mutate()}
      >
        <Alert type="info" showIcon message={t("history.renameHint")} style={{ marginBottom: 12 }} />
        <Input value={renameName} onChange={(event) => setRenameName(event.target.value)}
               placeholder={detail?.display_name || detail?.folder_name || ""} />
      </Modal>

      <Modal
        open={deleteOpen}
        title={t("history.deleteTitle")}
        okText={t("history.delete")}
        okButtonProps={{ danger: true, disabled: deleteConfirm !== selected }}
        onCancel={() => { setDeleteOpen(false); setDeleteConfirm(""); }}
        onOk={() => deleteMutation.mutate(selected)}
        confirmLoading={deleteMutation.isPending}
      >
        <Alert type="warning" showIcon message={t("history.deleteWarning")} style={{ marginBottom: 12 }} />
        <Text strong>{t("history.deleteConfirmLabel")}</Text>
        <Input value={deleteConfirm} onChange={(event) => setDeleteConfirm(event.target.value)}
               placeholder={selected} style={{ marginTop: 6 }} />
      </Modal>
    </div>
  );
}
