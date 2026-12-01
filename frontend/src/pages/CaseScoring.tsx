import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, App as AntApp, Button, Col, InputNumber, Progress, Radio, Row, Select, Space,
  Table, Tag, Typography, Upload,
} from "antd";
import { PlayCircleOutlined, ReloadOutlined, StopOutlined, UploadOutlined } from "@ant-design/icons";
import { api, downloadUrl, errorMessage } from "../api/client";
import type { ConfigResponse, RunListResponse, ScoringUpload } from "../api/types";
import { localeDate, useI18n } from "../i18n";
import { SectionCard } from "../components/SectionCard";
import { StatusTag } from "../components/StatusTag";
import { JsonBlock } from "../components/JsonBlock";

const { Text } = Typography;

interface ScoringJob {
  job_id: string;
  status: string;
  stage?: string;
  percent?: number;
  model?: string;
  backend?: string;
  run_id?: string;
  source?: string;
  source_label?: string;
  error?: string;
  total_cases?: number;
  scored_cases?: number;
  blocked_cases?: number;
  results_path?: string;
  metadata?: Record<string, unknown>;
  started_at?: string;
  finished_at?: string;
}

export function CaseScoring() {
  const { t, language } = useI18n();
  const { message, modal } = AntApp.useApp();
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const [source, setSource] = useState<"run" | "upload">("run");
  const [runId, setRunId] = useState("");
  const [uatUpload, setUatUpload] = useState<ScoringUpload | null>(null);
  const [requirementsUpload, setRequirementsUpload] = useState<ScoringUpload | null>(null);
  const [timeoutValue, setTimeoutValue] = useState(600);
  const [batchSize, setBatchSize] = useState(10);
  const [selectedModel, setSelectedModel] = useState("kimi-k3");
  const [jobId, setJobId] = useState(searchParams.get("job") ?? "");
  const [logLines, setLogLines] = useState<string[]>([]);
  const [logOffset, setLogOffset] = useState(0);
  const timer = useRef<number | undefined>(undefined);

  const configQuery = useQuery({
    queryKey: ["config"],
    queryFn: ({ signal }) => api.get<ConfigResponse>("/api/config", signal),
    staleTime: 300_000,
  });
  const runsQuery = useQuery({
    queryKey: ["runs", "scoring-select"],
    queryFn: ({ signal }) => api.get<RunListResponse>("/api/runs?status=completed&page_size=200", signal),
    staleTime: 60_000,
  });
  const jobQuery = useQuery({
    queryKey: ["case-scoring", jobId],
    queryFn: ({ signal }) => api.get<ScoringJob>(`/api/scoring/cases/${jobId}`, signal),
    enabled: Boolean(jobId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "starting" || status === "running" ? 2000 : false;
    },
    retry: 0,
  });
  const resultQuery = useQuery({
    queryKey: ["case-scoring-result", jobId],
    queryFn: ({ signal }) => api.get<{ results: Record<string, unknown>[]; metadata: Record<string, unknown>; results_path: string }>(
      `/api/scoring/cases/${jobId}/result`, signal),
    enabled: Boolean(jobId) && jobQuery.data?.status === "completed",
    retry: 0,
  });

  const models = useMemo(() => configQuery.data?.scoring_models ?? [], [configQuery.data]);
  const preferredModel = models.find((item) => item.id === "kimi-k3");
  const configuredDefault = configQuery.data?.default_scoring_model
    ?? models.find((item) => item.available)?.id
    ?? models[0]?.id
    ?? "kimi-k3";
  useEffect(() => {
    const current = models.find((item) => item.id === selectedModel);
    if (!current || !current.available) {
      setSelectedModel(configuredDefault);
    }
  }, [models, selectedModel, configuredDefault]);
  const model = models.find((item) => item.id === selectedModel) ?? models[0];
  const modelReady = Boolean(model?.available);
  const fallbackReason = preferredModel && !preferredModel.available
    ? preferredModel.unavailable_reason : "";

  useEffect(() => {
    setJobId(searchParams.get("job") ?? "");
  }, [searchParams]);

  useEffect(() => {
    setLogLines([]);
    setLogOffset(0);
  }, [jobId]);

  const jobForLog = jobQuery.data;
  const keepPollingLogs = !jobForLog || jobForLog.status === "starting"
    || jobForLog.status === "running";

  useEffect(() => {
    if (!jobId) return;
    let cancelled = false;
    const tick = async () => {
      try {
        const data = await api.get<{ lines: string[]; next_offset: number }>(
          `/api/scoring/cases/${jobId}/log?after_bytes=${logOffset}`);
        if (!cancelled && data.lines.length) {
          setLogLines((prev) => [...prev, ...data.lines].slice(-1200));
          setLogOffset(data.next_offset);
        }
      } catch {
        /* job logs are best effort */
      } finally {
        if (!cancelled && keepPollingLogs) {
          timer.current = window.setTimeout(tick, 2500);
        }
      }
    };
    void tick();
    return () => {
      cancelled = true;
      if (timer.current) window.clearTimeout(timer.current);
    };
  }, [jobId, logOffset, keepPollingLogs]);

  const start = useMutation({
    mutationFn: () => api.post<ScoringJob>("/api/scoring/cases/start", {
      run_id: source === "run" ? runId : "",
      uat_upload: source === "upload" ? uatUpload?.upload_id ?? "" : "",
      requirements_upload: source === "upload" ? requirementsUpload?.upload_id ?? "" : "",
      model: selectedModel,
      timeout: timeoutValue,
      batch_size: batchSize,
    }),
    onSuccess: (data) => {
      setJobId(data.job_id);
      message.success(t("scoring.start"));
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });
  const stop = useMutation({
    mutationFn: () => api.post(`/api/scoring/cases/${jobId}/stop`),
    onSuccess: () => {
      message.warning(t("scoring.stop"));
      queryClient.invalidateQueries({ queryKey: ["case-scoring", jobId] });
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const uploadFile = async (kind: "uat" | "requirements", file: File) => {
    try {
      const result = await api.uploadScoring<ScoringUpload>(kind, file);
      if (kind === "uat") setUatUpload(result);
      else setRequirementsUpload(result);
      message.success(result.name);
    } catch (error) {
      message.error(errorMessage(error));
    }
  };

  const job = jobQuery.data;
  const metadata = (resultQuery.data?.metadata ?? job?.metadata ?? {}) as Record<string, unknown>;
  const acStats = (metadata.ac_statistics ?? {}) as Record<string, unknown>;
  const running = job?.status === "starting" || job?.status === "running";
  const canStart = source === "run" ? Boolean(runId) : Boolean(uatUpload && requirementsUpload);

  return (
    <div>
      <p className="uat-page-desc">{t("scoring.desc")}</p>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message={t("scoring.model")}
        description={(
          <Space wrap>
            <Tag color="blue">Kimi K3</Tag>
            <Tag>backend: codebuddy_cli</Tag>
            <Tag>model: kimi-k3</Tag>
            <Tag color={modelReady ? "green" : "red"}>
              {modelReady ? t("scoring.available") : t("scoring.unavailable")}
            </Tag>
            {!modelReady && model?.unavailable_reason ? <Text>{String(model.unavailable_reason)}</Text> : null}
          </Space>
        )}
      />
      <SectionCard title={t("scoring.title")} subtitle={t("scoring.desc")}
        extra={<Button icon={<ReloadOutlined />} onClick={() => {
          jobQuery.refetch();
          if (job?.status === "completed") resultQuery.refetch();
        }}>{t("common.refresh")}</Button>}>
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Space wrap>
            <Text strong>{t("scoring.source")}</Text>
            <Radio.Group value={source} onChange={(event) => setSource(event.target.value)}>
              <Radio.Button value="run">{t("scoring.sourceRun")}</Radio.Button>
              <Radio.Button value="upload">{t("scoring.sourceUpload")}</Radio.Button>
            </Radio.Group>
            <Text strong>{t("scoring.model")}</Text>
            <Select
              style={{ width: 190 }}
              value={selectedModel}
              disabled={!models.length}
              options={models.map((item) => ({
                value: item.id,
                label: `${language === "en" ? item.label.en : item.label.zh} · ${item.backend}`,
              }))}
              onChange={(value) => setSelectedModel(value)}
            />
            <Tag color="blue">{model?.backend ?? "—"}</Tag>
            <Tag>{selectedModel}</Tag>
            {!preferredModel?.available && modelReady ? (
              <Tag color="orange">fallback</Tag>
            ) : null}
          </Space>
          {!preferredModel?.available ? (
            <Alert
              type="warning"
              showIcon
              message={`${t("scoring.unavailable")}: Kimi K3`}
              description={`${fallbackReason} ${modelReady && selectedModel === "deepseek-v4.1-flash" ? t("scoring.fallbackUsing") : ""}`}
            />
          ) : null}

          {source === "run" ? (
            <Select
              showSearch style={{ width: "100%" }} optionFilterProp="label"
              placeholder={t("scoring.run")} value={runId || undefined}
              options={(runsQuery.data?.items ?? []).map((item) => ({
                value: item.run_id,
                label: `${item.run_id} · ${item.model || "—"} · ${item.prompt_version || ""}`,
              }))}
              onChange={(value) => setRunId(value)}
            />
          ) : (
            <Space wrap>
              <Upload showUploadList={false} accept=".xlsx,.json"
                      beforeUpload={(file) => { void uploadFile("uat", file as File); return false; }}>
                <Button icon={<UploadOutlined />}>
                  {uatUpload?.name ?? t("scoring.uatFile")}
                </Button>
              </Upload>
              <Upload showUploadList={false} accept=".json"
                      beforeUpload={(file) => { void uploadFile("requirements", file as File); return false; }}>
                <Button icon={<UploadOutlined />}>
                  {requirementsUpload?.name ?? t("scoring.requirementsFile")}
                </Button>
              </Upload>
            </Space>
          )}

          <Space wrap>
            <Text type="secondary">{t("monitor.timeLimit")}</Text>
            <InputNumber min={60} max={3600} value={timeoutValue}
                         onChange={(value) => setTimeoutValue(Number(value ?? 600))} />
            <Text type="secondary">Batch</Text>
            <InputNumber min={1} max={10} value={batchSize}
                         onChange={(value) => setBatchSize(Number(value ?? 10))} />
            <Button
              type="primary" icon={<PlayCircleOutlined />}
              disabled={!canStart || !modelReady || running}
              loading={start.isPending}
              onClick={() => modal.confirm({
                title: t("scoring.start"),
                content: t("scoring.confirmKimi"),
                onOk: () => start.mutateAsync(),
              })}
            >
              {t("scoring.start")}
            </Button>
            {running && jobId ? (
              <Button danger icon={<StopOutlined />} loading={stop.isPending}
                      onClick={() => modal.confirm({
                        title: t("scoring.stop"),
                        content: t("header.stopConfirm"),
                        okButtonProps: { danger: true },
                        onOk: () => stop.mutateAsync(),
                      })}>{t("scoring.stop")}</Button>
            ) : null}
          </Space>

          {jobId ? (
            <Space direction="vertical" size={8} style={{ width: "100%" }}>
              <Space wrap>
                <StatusTag status={job?.status === "starting" ? "running" : job?.status} />
                <Text className="uat-mono">{jobId}</Text>
                {job?.run_id ? <Tag>{job.run_id}</Tag> : null}
                <Text type="secondary">{job?.stage ?? ""}</Text>
              </Space>
              <Progress percent={Number(job?.percent ?? 0)} status={running ? "active" : "normal"} />
              <Space wrap>
                <Tag>{t("scoring.total")}: {job?.total_cases ?? "—"}</Tag>
                <Tag>{t("scoring.scored")}: {job?.scored_cases ?? "—"}</Tag>
                <Tag>{t("scoring.blocked")}: {job?.blocked_cases ?? "—"}</Tag>
              </Space>
              {job?.error ? <Alert type="error" showIcon message={t("scoring.failed")}
                                   description={job.error} /> : null}
              <Text strong>{t("scoring.log")}</Text>
              <pre className="uat-log">{logLines.length ? logLines.join("\n") : t("tasks.noLogs")}</pre>
            </Space>
          ) : null}

          {resultQuery.data ? (
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <Space wrap>
                <Text strong>{t("scoring.result")}</Text>
                <Tag color="green">{String(metadata.status ?? "")}</Tag>
                <Tag>model: {String(metadata.evaluation_model ?? metadata.model ?? "kimi-k3")}</Tag>
                <Tag>backend: {String(metadata.evaluation_backend ?? "codebuddy_cli")}</Tag>
                <Tag>rubric: {String(metadata.rubric_version ?? "—")}</Tag>
                <Button href={downloadUrl(`/api/scoring/cases/${jobId}/download`)}>
                  {t("scoring.download")}
                </Button>
                <Button href={downloadUrl(`/api/scoring/cases/${jobId}/metadata/download`)}>
                  evaluation metadata
                </Button>
                {(metadata.fallback_evaluator ? <Tag color="orange">fallback evaluator</Tag> : null)}
              </Space>
              <Table
                rowKey={(record) => String(record.case_id ?? "")}
                size="small"
                pagination={{ pageSize: 20 }}
                dataSource={resultQuery.data.results}
                scroll={{ x: 1100 }}
                expandable={{
                  expandedRowRender: (record) => (
                    <JsonBlock value={{ dimensions: record.dimensions,
                                        strengths: record.strengths,
                                        weaknesses: record.weaknesses,
                                        recommendations: record.recommendations }}
                               maxHeight={280} />
                  ),
                }}
                columns={[
                  { title: t("scoring.caseColumn"), dataIndex: "case_id", width: 130 },
                  { title: t("scoring.requirement"), dataIndex: "requirement_ids", width: 150,
                    render: (value: string[]) => (Array.isArray(value) ? value.join(", ") : "—") },
                  { title: t("scoring.scoreColumn"), dataIndex: "total_score", width: 90,
                    render: (value: unknown) => value === null || value === undefined ? "—" : String(value) },
                  { title: "%", dataIndex: "percentage", width: 80,
                    render: (value: unknown) => value === null || value === undefined ? "—" : String(value) },
                  { title: t("scoring.statusColumn"), dataIndex: "score_status", width: 140,
                    render: (value: string, record) => (
                      <Tag color={value === "SCORED" ? "green" : value === "ERROR" ? "red" : "gold"}>
                        {value || String(record.requirement_match ?? "—")}
                      </Tag>
                    ) },
                  { title: t("scoring.failed"), key: "reason",
                    render: (_v, record) => String(record.not_scored_reason ?? record.error ?? "—") },
                ]}
              />
              <div>
                <Text strong>{t("scoring.acStats")}</Text>
                <JsonBlock value={acStats} maxHeight={240} />
              </div>
            </Space>
          ) : job?.status === "completed" ? (
            <Text type="secondary">{t("common.loading")}</Text>
          ) : null}
        </Space>
      </SectionCard>
    </div>
  );
}
