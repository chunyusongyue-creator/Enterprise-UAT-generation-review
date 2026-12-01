import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, App as AntApp, Button, Descriptions, Drawer, Empty, Input, Progress, Select, Space,
  Table, Tag, Tooltip, Typography,
} from "antd";
import {
  CaretRightOutlined, CloseCircleOutlined, HistoryOutlined, PauseCircleOutlined,
  ReloadOutlined, SyncOutlined,
} from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import { api, downloadUrl, errorMessage } from "../api/client";
import type { LogResponse, TaskDetail, TaskItem, TaskListResponse } from "../api/types";
import { localeDate, useI18n } from "../i18n";
import { useApp } from "../state/AppContext";
import { SectionCard } from "../components/SectionCard";
import { StatusTag } from "../components/StatusTag";
import { JsonBlock } from "../components/JsonBlock";
import { useTaskLog } from "../hooks/useTaskLog";
import { formatEstimateDuration } from "../utils/estimateLocalization";
import { localizeLogLines } from "../utils/logLocalization";
import { formatLogBytes } from "../utils/logMetrics";

const { Text } = Typography;

function durationFromRangeText(value?: string): number | null {
  if (!value) return null;
  const parts = value.trim().split(":").map(Number);
  if (parts.some((part) => !Number.isFinite(part))) return null;
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  return null;
}

export function Tasks() {
  const { t, language } = useI18n();
  const app = useApp();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { modal, message } = AntApp.useApp();
  const [searchParams, setSearchParams] = useSearchParams();
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [selected, setSelected] = useState<string>(searchParams.get("run") ?? "");
  const restored = useRef(false);

  const listQuery = useQuery({
    queryKey: ["tasks", status, search, page, pageSize],
    queryFn: ({ signal }) => api.get<TaskListResponse>(
      `/api/tasks?status=${encodeURIComponent(status)}&search=${encodeURIComponent(search)}`
      + `&page=${page}&page_size=${pageSize}`, signal),
    refetchInterval: (query) => {
      const data = query.state.data;
      return data?.items.some((item) => item.status === "running" || item.status === "incomplete"
          || item.status === "queued" || item.status === "stopping" || item.status === "resuming")
        ? 4000 : false;
    },
  });

  useEffect(() => {
    if (restored.current) return;
    if (searchParams.get("run")) {
      setSelected(String(searchParams.get("run")));
      restored.current = true;
      return;
    }
    if (app.activeJob?.run_id) {
      setSelected(app.activeJob.run_id);
      restored.current = true;
      message.info(t("tasks.restored"));
    }
  }, [app.activeJob, searchParams, message, t]);

  const detailQuery = useQuery({
    queryKey: ["task", selected],
    queryFn: ({ signal }) => api.get<TaskDetail>(`/api/tasks/${selected}`, signal),
    enabled: Boolean(selected),
    refetchInterval: (query) => {
      const data = query.state.data;
      return data && (data.status === "running" || data.status === "incomplete") ? 3000 : false;
    },
    retry: 0,
  });

  const detail = detailQuery.data;
  const [clockNow, setClockNow] = useState(() => Date.now());
  const hasLiveRunning = (listQuery.data?.items ?? []).some(
    (item) => item.status === "running" && item.task_kind !== "scoring");
  useEffect(() => {
    if (!hasLiveRunning) return undefined;
    const timer = window.setInterval(() => setClockNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [hasLiveRunning]);
  const logActive = Boolean(selected) && Boolean(detail)
    && (detail?.status === "running" || detail?.status === "incomplete");
  const { lines, meta } = useTaskLog(selected, logActive);
  const runLogQuery = useQuery({
    queryKey: ["task-run-log", selected],
    queryFn: ({ signal }) => api.get<LogResponse>(
      `/api/tasks/${selected}/logs?source=run&limit=800`, signal),
    enabled: Boolean(selected) && Boolean(detail) && !logActive,
    staleTime: 60_000,
    retry: 0,
  });
  const fallbackLines = localizeLogLines(runLogQuery.data?.lines ?? [], language);
  const displayLines = lines.length ? lines : fallbackLines;
  const displayBytes = formatLogBytes(meta?.total_bytes,
                                        runLogQuery.data?.total_bytes);

  const stopMutation = useMutation({
    mutationFn: (runId: string) => api.post<{
      run_id: string; status?: string; kind?: string;
    }>(`/api/tasks/${runId}/stop`),
    onSuccess: (data, runId) => {
      const stopped = data.kind === "preflight"
        || ["stopped", "paused", "cancelled"].includes(String(data.status || ""));
      message.success(stopped ? t("tasks.stopped") : t("tasks.stopping"));
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["task", runId] });
      queryClient.invalidateQueries({ queryKey: ["workspaces"] });
    },
    onError: (error) => message.error(
      language === "en" ? t("tasks.stopFailed") : errorMessage(error)),
  });

  const resumeMutation = useMutation({
    mutationFn: (runId: string) => api.post<{ run_id: string; state?: string }>(`/api/tasks/${runId}/resume`),
    onSuccess: (data, runId) => {
      message.success(data.state === "queued" ? t("tasks.queuedNotice") : t("tasks.resume"));
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["task", runId] });
      queryClient.invalidateQueries({ queryKey: ["workspaces"] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const startMutation = useMutation({
    mutationFn: (runId: string) => api.post<{ run_id: string; state?: string }>(`/api/tasks/${runId}/start`),
    onSuccess: (data, runId) => {
      message.success(data.state === "queued" ? t("tasks.queuedNotice") : t("tasks.start"));
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["task", runId] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const openDetail = useCallback((runId: string) => {
    setSelected(runId);
    setSearchParams({ run: runId });
  }, [setSearchParams]);

  const closeDetail = () => {
    setSelected("");
    setSearchParams({});
  };

  const enterCases = async (runId: string) => {
    try {
      await app.switchWorkspace(runId, "edit");
      navigate(`/cases?run=${encodeURIComponent(runId)}`);
    } catch (error) {
      message.error(errorMessage(error));
    }
  };

  const columns: ColumnsType<TaskItem> = [
    {
      title: t("tasks.tableRun"), dataIndex: "run_id", width: 210,
      render: (value: string, record) => (
        <Space direction="vertical" size={2}>
          {record.task_kind === "scoring" ? (
            <>
              <Tag color="purple">{t("nav.caseScoring")}</Tag>
              <Button type="link" style={{ padding: 0, height: "auto" }}
                      onClick={() => navigate(`/scoring?job=${encodeURIComponent(value)}`)}>
                <span className="uat-mono">{value.slice(0, 12)}</span>
              </Button>
            </>
          ) : (
            <Button type="link" style={{ padding: 0, height: "auto" }} onClick={() => openDetail(value)}>
              <span className="uat-mono">{value}</span>
            </Button>
          )}
          {record.display_name ? (
            <Text style={{ fontSize: 12 }}>{record.display_name}</Text>
          ) : null}
          <Text type="secondary" style={{ fontSize: 11 }}>{record.input_name || "—"}</Text>
        </Space>
      ),
    },
    {
      title: t("common.status"), dataIndex: "status", width: 110,
      render: (value: string) => <StatusTag status={value} />,
    },
    {
      title: t("tasks.tableStage"), dataIndex: "stage_label", width: 260,
      render: (value: string, record) => (
        <div>
          <Text style={{ fontSize: 12 }}>{value || record.stage || "—"}</Text>
          {record.task_kind !== "scoring" && record.status === "queued" ? (
            <Tag color="cyan">{t("tasks.queuePosition", { position: record.queue_position ?? 0 })}</Tag>
          ) : null}
          <Progress percent={record.percent} size="small"
                    status={record.status === "running" ? "active" : "normal"} />
        </div>
      ),
    },
    {
      title: t("tasks.tableTiming"), key: "timing", width: 230,
      render: (_value, record) => {
        const estimate = record.estimate;
        const live = record.status === "running" && record.task_kind !== "scoring";
        const baseActive = record.active_elapsed_seconds ?? null;
        const active = baseActive == null ? null
          : baseActive + (live
            ? Math.max(0, (clockNow - listQuery.dataUpdatedAt) / 1000) : 0);
        const remaining = live && estimate?.estimate_seconds != null && active != null
          ? Math.max(0, estimate.estimate_seconds - active) : null;
        const rangeLow = estimate?.lower_seconds
          ?? durationFromRangeText(estimate?.range_low);
        const rangeHigh = estimate?.upper_seconds
          ?? durationFromRangeText(estimate?.range_high);
        return (
          <Space direction="vertical" size={0}>
            <Text style={{ fontSize: 12 }}>
              {t("tasks.activeElapsed")}: {formatEstimateDuration(active, language)}
            </Text>
            <Text type="secondary" style={{ fontSize: 11 }}>
              {t("tasks.estimatedTotal")}: {formatEstimateDuration(
                estimate?.estimate_seconds ?? null, language)}
              {estimate?.initial ? ` · ${t("tasks.initialEstimate")}` : ""}
            </Text>
            <Text type="secondary" style={{ fontSize: 11 }}>
              {t("tasks.estimatedRemaining")}: {formatEstimateDuration(remaining, language)}
            </Text>
            <Text type="secondary" style={{ fontSize: 11 }}>
              {t("tasks.estimatedRange")}: {
                rangeLow != null && rangeHigh != null
                  ? `${formatEstimateDuration(rangeLow, language)} – ${formatEstimateDuration(rangeHigh, language)}`
                  : "N/A"
              }
            </Text>
          </Space>
        );
      },
    },
    {
      title: t("tasks.tableModel"), dataIndex: "model", width: 210,
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Text>{value || "—"} · {record.prompt_version || "—"}</Text>
          <Text type="secondary" style={{ fontSize: 11 }}>
            {record.backend === "direct_api" ? "Direct API" : record.backend || "—"}
            {record.bank_v1 ? " · BANK_V1" : ""}
          </Text>
        </Space>
      ),
    },
    {
      title: t("tasks.tableUpdated"), dataIndex: "updated_at", width: 150,
      render: (value: string) => <Text type="secondary">{localeDate(value, language)}</Text>,
    },
    {
      title: t("common.actions"), key: "actions", width: 250,
      render: (_value, record) => (
        <Space size={4} wrap>
          {record.task_kind === "scoring" ? (
            <>
              <Button size="small" onClick={() => navigate(`/scoring?job=${encodeURIComponent(record.run_id)}`)}>
                {t("tasks.view")}
              </Button>
              {record.task_kind !== "scoring" && record.status === "running" ? (
                <Button size="small" danger onClick={() => {
                  modal.confirm({
                    title: t("scoring.stop"),
                    content: t("header.stopConfirm"),
                    okButtonProps: { danger: true },
                    onOk: () => api.post(`/api/scoring/cases/${record.run_id}/stop`).then(() => {
                      message.warning(t("scoring.stop"));
                      queryClient.invalidateQueries({ queryKey: ["tasks"] });
                    }).catch((error) => message.error(errorMessage(error))),
                  });
                }}>{t("scoring.stop")}</Button>
              ) : null}
            </>
          ) : null}
          {record.task_kind !== "scoring" ? (
            <Button size="small" onClick={() => openDetail(record.run_id)}>{t("tasks.view")}</Button>
          ) : null}
          {record.task_kind !== "scoring" && record.status === "queued" ? (
            <Button size="small" danger icon={<CloseCircleOutlined />} onClick={() => {
              modal.confirm({
                title: t("tasks.cancelQueue"),
                content: t("tasks.queuedNotice"),
                okButtonProps: { danger: true },
                onOk: () => api.post(`/api/tasks/${record.run_id}/cancel-queue`).then(() => {
                  message.success(t("tasks.cancelQueue"));
                  queryClient.invalidateQueries({ queryKey: ["tasks"] });
                }).catch((error) => message.error(errorMessage(error))),
              });
            }}>{t("tasks.cancelQueue")}</Button>
          ) : null}
          {record.task_kind !== "scoring" && record.status === "running" ? (
            <Button size="small" danger icon={<PauseCircleOutlined />} onClick={() => {
              modal.confirm({
                title: t("tasks.stop"),
                content: t("tasks.stopConfirm"),
                okButtonProps: { danger: true },
                onOk: () => stopMutation.mutateAsync(record.run_id),
              });
            }}>{t("tasks.stop")}</Button>
          ) : null}
          {record.task_kind !== "scoring" && ["failed", "paused", "stopping"].includes(record.status)
            && record.resumable && record.status !== "stopping" ? (
            <Tooltip title={t("tasks.resumeConfirm")}>
              <Button size="small" icon={<SyncOutlined />} onClick={() => {
                modal.confirm({
                  title: t("tasks.resume"),
                  content: t("tasks.resumeConfirm"),
                  // A Run that never started has no checkpoint: resume would be
                  // refused, so use the formal Start path.  The API keeps every
                  // preflight/clarification safety check.
                  onOk: () => (record.run
                    ? resumeMutation.mutateAsync(record.run_id)
                    : startMutation.mutateAsync(record.run_id)),
                });
              }}>{t("tasks.resume")}</Button>
            </Tooltip>
          ) : null}
          {record.status === "waiting" && record.clarification_pending ? (
            <Button size="small" type="primary" ghost
                    onClick={() => navigate(`/workbench?run=${encodeURIComponent(record.run_id)}`)}>
              {t("workbench.questions")}
            </Button>
          ) : null}
          {record.task_kind !== "scoring" && record.has_final_excel ? (
            <Button size="small" icon={<CaretRightOutlined />}
                    onClick={() => enterCases(record.run_id)}>{t("tasks.openCases")}</Button>
          ) : null}
          {record.task_kind !== "scoring" && record.has_final_excel ? (
            <Button size="small" icon={<HistoryOutlined />}
                    onClick={() => navigate(`/history?run=${encodeURIComponent(record.run_id)}`)}>
              {t("tasks.openHistory")}
            </Button>
          ) : null}
        </Space>
      ),
    },
  ];

  const context = (detail?.task_context ?? {}) as Record<string, unknown>;
  const questions = detail?.questions ?? [];
  const running = detail?.status === "running";
  const failure = detail?.failure as unknown as { blocking_reasons?: { code?: string; message?: string }[] };
  const canStart = Boolean(detail) && detail?.status !== "running"
    && detail?.status !== "paused" && detail?.status !== "failed"
    && (Boolean(context.clarification_path) || String(context.stage) === "CLARIFICATION_APPROVED"
      || String(context.stage) === "PREFLIGHT_CONFIRMED");

  return (
    <div>
      <p className="uat-page-desc">{t("tasks.desc")}</p>
      <SectionCard
        title={t("tasks.title")}
        subtitle={t("tasks.autoRefresh")}
        extra={
          <Space wrap>
            <Input.Search allowClear placeholder={t("tasks.searchPlaceholder")}
                          style={{ width: 260 }}
                          onSearch={(value) => { setSearch(value); setPage(1); }} />
            <Select
              value={status}
              style={{ width: 150 }}
              options={[
                { value: "", label: t("tasks.allStatus") },
                { value: "running", label: t("status.running") },
                { value: "queued", label: t("status.queued") },
                { value: "waiting", label: t("status.waiting") },
                { value: "incomplete", label: t("status.incomplete") },
                { value: "failed", label: t("status.failed") },
                { value: "completed", label: t("status.completed") },
              ]}
              onChange={(value) => { setStatus(value); setPage(1); }}
            />
            <Button icon={<ReloadOutlined />}
                    onClick={() => queryClient.invalidateQueries({ queryKey: ["tasks"] })}>
              {t("common.refresh")}
            </Button>
          </Space>
        }
      >
        <Table
          rowKey="run_id"
          size="small"
          loading={listQuery.isLoading}
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          locale={{ emptyText: <Empty description={t("tasks.empty")} /> }}
          scroll={{ x: 1180 }}
          pagination={{
            current: page,
            pageSize,
            total: listQuery.data?.total ?? 0,
            showSizeChanger: true,
            pageSizeOptions: [10, 20, 50, 100],
            showTotal: (total) => t("common.total", { total }),
            onChange: (nextPage, nextSize) => { setPage(nextPage); setPageSize(nextSize); },
          }}
        />
      </SectionCard>

      <Drawer
        open={Boolean(selected)}
        onClose={closeDetail}
        width={860}
        title={<Space><span>{t("tasks.detailTitle")}</span>
          {detail ? <StatusTag status={detail.status} /> : null}
          <Text className="uat-mono" type="secondary">{selected}</Text></Space>}
        destroyOnClose
      >
        {detailQuery.error ? <Alert type="error" showIcon message={errorMessage(detailQuery.error)} /> : null}
        {detail ? (
          <Space direction="vertical" size={14} style={{ width: "100%" }}>
            <Descriptions size="small" bordered column={2}
              items={[
                { key: "stage", label: t("workbench.currentStage"), children: detail.stage_label || detail.stage || "—" },
                { key: "model", label: t("tasks.tableModel"), children: `${detail.model || "—"} · ${detail.prompt_version || "—"}` },
                { key: "backend", label: t("header.backend"), children: detail.backend === "direct_api" ? "Direct API" : detail.backend || "—" },
                { key: "input", label: t("history.tableInput"), children: detail.input_name || "—" },
                { key: "updated", label: t("tasks.tableUpdated"), children: localeDate(detail.updated_at, language) },
                { key: "job", label: "Job", children: <span className="uat-mono">{detail.job?.job_id || "—"}</span> },
              ]}
            />
            <div>
              <Space size={8} style={{ marginBottom: 4 }}>
                <Text strong>{t("tasks.percent")}</Text>
                <Text type="secondary" style={{ fontSize: 11 }}>{t("tasks.percentHint")}</Text>
              </Space>
              <Progress percent={detail.percent}
                        status={running ? "active" : detail.status === "failed" ? "exception" : "normal"} />
            </div>
            <Space wrap>
              {running ? (
                <Button danger icon={<PauseCircleOutlined />} loading={stopMutation.isPending} onClick={() => {
                  modal.confirm({
                    title: t("tasks.stop"), content: t("tasks.stopConfirm"),
                    okButtonProps: { danger: true },
                    onOk: () => stopMutation.mutateAsync(selected),
                  });
                }}>{t("tasks.stop")}</Button>
              ) : null}
              {detail.status === "failed" || detail.status === "paused" ? (
                <Button icon={<SyncOutlined />}
                        loading={resumeMutation.isPending || startMutation.isPending}
                        onClick={() => {
                  modal.confirm({
                    title: t("tasks.resume"), content: t("tasks.resumeConfirm"),
                    onOk: () => (detail.run
                      ? resumeMutation.mutateAsync(selected)
                      : startMutation.mutateAsync(selected)),
                  });
                }}>{t("tasks.resume")}</Button>
              ) : null}
              {canStart ? (
                <Button type="primary" icon={<CaretRightOutlined />} loading={startMutation.isPending}
                        onClick={() => startMutation.mutate(selected)}>{t("tasks.start")}</Button>
              ) : null}
              {detail.has_final_excel ? (
                <>
                  <Button onClick={() => enterCases(detail.run_id)}>{t("tasks.openCases")}</Button>
                  <Button onClick={() => navigate(`/history?run=${encodeURIComponent(detail.run_id)}`)}>
                    {t("tasks.openHistory")}
                  </Button>
                </>
              ) : null}
            </Space>

            {questions.length ? (
              <Alert
                type="warning"
                showIcon
                message={`${t("tasks.clarificationPending")} (${questions.length})`}
                description={(
                  <Space direction="vertical" size={4} style={{ width: "100%" }}>
                    {questions.slice(0, 6).map((item, index) => (
                      <Text key={index} style={{ fontSize: 12 }}>· {item.question}</Text>
                    ))}
                  </Space>
                )}
              />
            ) : null}

            {Array.isArray(failure?.blocking_reasons) && failure.blocking_reasons.length ? (
              <div>
                <Text strong>{t("tasks.failure")}</Text>
                <Alert style={{ marginTop: 6 }} type="error" showIcon
                       message={failure.blocking_reasons.map((item) => item.code).filter(Boolean).join(" · ")}
                       description={failure.blocking_reasons.map((item) => item.message).filter(Boolean).join("\n")} />
              </div>
            ) : null}

            <div>
              <Space size={8} style={{ marginBottom: 4 }}>
                <Text strong>{t("tasks.logs")}</Text>
                <Tag>{meta?.percent ?? detail.percent}% · {meta?.stage ?? detail.stage_label}</Tag>
                <Text type="secondary" style={{ fontSize: 11 }}>
                  {displayBytes}
                </Text>
                <Button size="small" href={downloadUrl(`/api/tasks/${selected}/logs/download`)}>
                  {t("tasks.downloadLog")}
                </Button>
              </Space>
              <pre className="uat-log">
                {displayLines.length ? displayLines.join("\n") : t("tasks.noLogs")}
              </pre>
            </div>

            <details>
              <summary style={{ cursor: "pointer", color: "#1c4e8f" }}>
                {t("common.details")} · task context
              </summary>
              <div style={{ marginTop: 8 }}>
                <JsonBlock value={context} maxHeight={280} />
              </div>
            </details>
          </Space>
        ) : detailQuery.isLoading ? <Text>{t("common.loading")}</Text> : <Empty />}
      </Drawer>
    </div>
  );
}
