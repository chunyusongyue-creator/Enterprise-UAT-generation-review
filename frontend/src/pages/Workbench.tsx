import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, Button, Col, Collapse, Divider, Empty, Form, Input, InputNumber, Progress, Radio,
  Row, Select, Space, Switch, Tag, Tooltip, Typography, Upload,
} from "antd";
import { CloudUploadOutlined, PlayCircleOutlined, ReloadOutlined, SafetyOutlined } from "@ant-design/icons";
import { api, errorMessage } from "../api/client";
import type {
  ClarificationResult, EstimateResponse, PreflightQuestion, PreflightStatus,
  TaskDetail, UploadOut,
} from "../api/types";
import { useI18n } from "../i18n";
import { useApp } from "../state/AppContext";
import { useTaskLog } from "../hooks/useTaskLog";
import { estimateDescriptionKey, estimateModeHintKey, estimateModeKey, formatEstimateDuration, parseEstimate } from "../utils/estimateLocalization";
import { SectionCard } from "../components/SectionCard";
import { StatusTag } from "../components/StatusTag";

const { Text, Paragraph } = Typography;
const { Dragger } = Upload;

interface TaskCreateResponse {
  run_id: string;
  state: string;
  preflight_job_id?: string;
  warnings?: string[];
  input_name?: string;
  job_id?: string;
}

const UPLOAD_KEY = "uat_v2_last_upload";

function durationFromRangeText(value?: string): number | null {
  if (!value) return null;
  const parts = value.trim().split(":").map(Number);
  if (parts.some((part) => !Number.isFinite(part))) return null;
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  return null;
}

const PREFLIGHT_STAGE_KEYS: Record<string, string> = {
  "读取文档并解析需求": "workbench.preflightStages.read",
  "本地规则：检查每条需求能否写出确定的预期结果": "workbench.preflightStages.localRules",
  "模型语义复核：判断还有哪些隐性缺口（只提问）": "workbench.preflightStages.modelReview",
  "合并两层结果并整理澄清问题": "workbench.preflightStages.merge",
  "准备检查需求…": "workbench.preflightStages.prepare",
  "完成": "workbench.preflightStages.done",
  "失败": "workbench.preflightStages.failed",
};

const PREFLIGHT_GAP_KEYS: Record<string, string> = {
  NOTIFICATION_CHANNEL_UNDEFINED: "workbench.preflightGaps.NOTIFICATION_CHANNEL_UNDEFINED",
  NOTIFICATION_TIMING_UNDEFINED: "workbench.preflightGaps.NOTIFICATION_TIMING_UNDEFINED",
  NOTIFICATION_CONTENT_UNDEFINED: "workbench.preflightGaps.NOTIFICATION_CONTENT_UNDEFINED",
};

function isBlockingQuestion(item: PreflightQuestion): boolean {
  const row = item as Record<string, unknown>;
  const classification = String(row.classification ?? "").toUpperCase();
  const origin = String(row.origin ?? "").toUpperCase();
  const severity = String(row.severity ?? "").toLowerCase();
  return row.blocking === true || origin === "MANDATORY_GAP"
    || ["BLOCKING_GAP", "REQUIRED", "MANDATORY"].includes(classification)
    || severity === "blocking";
}

function uniqueQuestions(items: PreflightQuestion[]): PreflightQuestion[] {
  const seen = new Set<string>();
  const result: PreflightQuestion[] = [];
  for (const item of items) {
    const key = String(item.gap_id ?? item.question_id ?? item.question ?? "");
    if (!key || seen.has(key)) continue;
    seen.add(key);
    result.push(item);
  }
  return result;
}

export function Workbench() {
  const { t, pick, language } = useI18n();
  const app = useApp();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const config = app.config;

  const [upload, setUpload] = useState<UploadOut | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [runId, setRunId] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const answersLoadedFor = useRef("");
  const [clarification, setClarification] = useState<ClarificationResult | null>(null);
  const [actionError, setActionError] = useState("");
  const [requirementCount, setRequirementCount] = useState(5);
  const [requirementCountManual, setRequirementCountManual] = useState(false);
  const [demoMode, setDemoMode] = useState(false);
  const [preflightStartedAt, setPreflightStartedAt] = useState(0);
  const [, setProgressTick] = useState(0);

  useEffect(() => {
    const target = searchParams.get("run");
    if (target) setRunId(target);
  }, [searchParams]);

  const backend = app.preferences.backend;
  const model = app.preferences.model;
  const promptVersion = app.preferences.prompt_version;
  const bankV1 = app.preferences.bank_v1;
  const react = app.preferences.react;
  const issueAgent = app.preferences.issue_agent;

  const modelOption = useMemo(
    () => config?.models.find((item) => item.id === model),
    [config, model],
  );
  const promptOptions = modelOption?.prompt_versions ?? [];

  useEffect(() => {
    if (!promptOptions.length) return;
    if (!promptOptions.some((item) => item.id === promptVersion)) {
      app.setPreferences({ prompt_version: promptOptions[0].id });
    }
  }, [promptOptions, promptVersion, app]);

  useEffect(() => {
    const stored = window.sessionStorage.getItem(UPLOAD_KEY);
    if (!stored) return;
    api.get<{ exists: boolean }>(`/api/uploads/${stored}/exists`)
      .then((result) => {
        if (!result.exists) {
          window.sessionStorage.removeItem(UPLOAD_KEY);
          return;
        }
        return api.get<UploadOut>(`/api/uploads/${stored}`).then((data) => setUpload(data));
      })
      .catch(() => undefined);
  }, []);

  const preflightQuery = useQuery({
    queryKey: ["preflight", runId],
    queryFn: ({ signal }) => api.get<PreflightStatus>(`/api/tasks/${runId}/preflight`, signal),
    enabled: Boolean(runId),
    refetchInterval: (query) => (query.state.data?.status === "done" ? false : 2000),
    retry: 0,
  });

  const taskQuery = useQuery({
    queryKey: ["task", runId],
    queryFn: ({ signal }) => api.get<TaskDetail>(`/api/tasks/${runId}`, signal),
    enabled: Boolean(runId),
    refetchInterval: (query) => {
      const data = query.state.data;
      return data && (data.status === "running" || data.status === "incomplete") ? 4000 : false;
    },
    retry: 0,
  });

  const createTask = useMutation({
    mutationFn: () => api.post<TaskCreateResponse>("/api/tasks", {
      upload_id: upload!.upload_id,
      backend,
      model,
      prompt_version: promptVersion,
      bank_v1: bankV1,
      react,
      issue_agent: issueAgent,
      language,
      estimated_requirement_count: requirementCount,
      preflight_confirmed: false,
    }),
    onSuccess: (data) => {
      setRunId(data.run_id);
      setPreflightStartedAt(Date.now());
      setWarnings(data.warnings ?? []);
      setClarification(null);
      setAnswers({});
      setActionError("");
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["preflight", data.run_id] });
    },
    onError: (error) => setActionError(errorMessage(error)),
  });

  const startTask = useMutation({
    mutationFn: () => api.post<{ run_id: string }>(`/api/tasks/${runId}/start`),
    onSuccess: () => {
      app.notify(t("workbench.generationRunning"), "success");
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["task", runId] });
      navigate(`/tasks?run=${encodeURIComponent(runId)}`);
    },
    onError: (error) => setActionError(errorMessage(error)),
  });

  const demoMutation = useMutation({
    mutationFn: () => api.post<{ run_id: string }>(
      `/api/tools/demo/run?language=${encodeURIComponent(language)}`),
    onSuccess: (data) => {
      setDemoMode(true);
      app.notify(t("workbench.demoRunCreated"), "success");
      navigate(`/cases?run=${encodeURIComponent(data.run_id)}`);
    },
    onError: (error) => {
      setDemoMode(false);
      setActionError(errorMessage(error));
    },
  });

  const stopPreflight = useMutation({
    mutationFn: () => api.post(`/api/tasks/${runId}/preflight/stop`),
    onSuccess: () => {
      app.notify(t("workbench.stopPreflight"), "success");
      queryClient.invalidateQueries({ queryKey: ["preflight", runId] });
      queryClient.invalidateQueries({ queryKey: ["task", runId] });
    },
    onError: (error) => setActionError(errorMessage(error)),
  });

  const submitAnswers = useMutation({    mutationFn: () => api.post<ClarificationResult>(`/api/tasks/${runId}/clarification/answers`, {
      answers,
    }),
    onSuccess: (data) => {
      setClarification(data);
      setActionError("");
      queryClient.invalidateQueries({ queryKey: ["task", runId] });
      queryClient.invalidateQueries({ queryKey: ["preflight", runId] });
    },
    onError: (error) => setActionError(errorMessage(error)),
  });

  const skipClarification = useMutation({
    mutationFn: () => api.post<ClarificationResult>(`/api/tasks/${runId}/clarification/skip`),
    onSuccess: (data) => {
      setClarification(data);
      setActionError("");
      queryClient.invalidateQueries({ queryKey: ["task", runId] });
    },
    onError: (error) => setActionError(errorMessage(error)),
  });

  const handleUpload = async (file: File) => {
    setUploadError("");
    setUploading(true);
    try {
      const result = await api.upload<UploadOut>("/api/uploads", file);
      setUpload(result);
      setRequirementCountManual(false);
      window.sessionStorage.setItem(UPLOAD_KEY, result.upload_id);
      setRunId("");
      setPreflightStartedAt(0);
      setClarification(null);
    } catch (error) {
      setUploadError(errorMessage(error));
    } finally {
      setUploading(false);
    }
  };

  const preflight = preflightQuery.data;
  useEffect(() => {
    const count = preflight?.payload?.requirements?.length;
    if (count && !requirementCountManual) setRequirementCount(count);
  }, [preflight, requirementCountManual]);
  const estimateQuery = useQuery({
    queryKey: ["estimate", requirementCount],
    queryFn: ({ signal }) => api.get<EstimateResponse>(
      `/api/tools/estimate?requirement_count=${requirementCount}`, signal),
    staleTime: 60_000,
    retry: 0,
  });
  const estimateView = useMemo(
    () => (estimateQuery.data ? parseEstimate(estimateQuery.data) : null),
    [estimateQuery.data],
  );
  const preflightDone = preflight?.status === "done";
  const preflightRunning = Boolean(preflight && preflight.status !== "done");
  useEffect(() => {
    if (!preflightRunning) return;
    const timer = window.setInterval(() => setProgressTick((value) => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, [preflightRunning]);
  const preflightElapsed = preflightStartedAt
    ? Math.max(0, Math.floor((Date.now() - preflightStartedAt) / 1000)) : 0;
  const preflightPercent = preflightStartedAt
    ? Math.min(92, 8 + Math.floor(preflightElapsed * 1.5)) : 5;
  const preflightSubmitting = createTask.isPending
    || (Boolean(preflightStartedAt) && !preflight);
  const payload = preflight?.payload;
  const allQuestions: PreflightQuestion[] = useMemo(() => uniqueQuestions([
    ...(payload?.all_questions ?? []),
    ...(payload?.questions ?? []),
    ...(preflight?.questions ?? []),
  ]), [payload, preflight?.questions]);
  const mandatoryQuestions = useMemo(
    () => allQuestions.filter(isBlockingQuestion), [allQuestions]);
  const optionalQuestions = useMemo(() => {
    const explicit = uniqueQuestions(payload?.optional_suggestions ?? []);
    if (explicit.length) return explicit;
    return allQuestions.filter((item) => !isBlockingQuestion(item));
  }, [payload, allQuestions]);
  const rejectedRows = clarification?.rejected ?? [];
  const rejectedByQuestion = useMemo(() => {
    const result: Record<string, Record<string, unknown>> = {};
    for (const raw of rejectedRows) {
      const row = raw as Record<string, unknown>;
      const qid = String(row.question_id ?? row.gap_id ?? "");
      if (qid) result[qid] = row;
    }
    return result;
  }, [rejectedRows]);
  const rejectedOptional = rejectedRows.some(
    (raw) => String((raw as Record<string, unknown>).origin ?? "")
      === "OPTIONAL_SUGGESTION");
  const preflightError = preflight?.error || payload?.model_error || "";
  const context = (taskQuery.data?.task_context ?? {}) as Record<string, unknown>;
  const contextStage = String(context.stage ?? "");
  const contextConfirmed = Boolean(context.preflight_confirmed)
    || Boolean(context.clarification_path)
    || contextStage === "CLARIFICATION_APPROVED"
    || (contextStage === "PREFLIGHT_CONFIRMED" && mandatoryQuestions.length === 0);
  const mandatoryPassed = contextConfirmed || clarification?.ok === true;
  const showMandatory = Boolean(
    preflightDone && mandatoryQuestions.length && !mandatoryPassed);
  const showOptional = Boolean(
    preflightDone && optionalQuestions.length
    && (rejectedOptional || (!contextConfirmed && clarification?.ok !== true)));
  const showQuestions = showMandatory || showOptional;
  const canStart = Boolean(runId) && (
    contextConfirmed
    || clarification?.ok === true
    || (preflightDone && Boolean(payload) && mandatoryQuestions.length === 0)
  );
  const running = taskQuery.data?.status === "running";

  useEffect(() => {
    const drafts = preflight?.drafts;
    if (!runId || !drafts || !Object.keys(drafts).length) return;
    setAnswers((current) => ({ ...drafts, ...current }));
  }, [runId, preflight?.drafts]);

  useEffect(() => {
    if (!runId || !taskQuery.data || answersLoadedFor.current === runId) return;
    const drafts = taskQuery.data.task_context?.drafts;
    if (drafts && typeof drafts === "object") {
      setAnswers((current) => ({
        ...(drafts as Record<string, string>), ...current,
      }));
    }
    answersLoadedFor.current = runId;
  }, [runId, taskQuery.data]);
  const { lines: liveLines, meta: liveMeta } = useTaskLog(
    runId,
    Boolean(runId) && (running || taskQuery.data?.status === "incomplete"),
  );

  const localizePreflightStage = (stage?: string) => {
    const key = stage ? PREFLIGHT_STAGE_KEYS[stage] : "";
    return key ? t(key) : (stage || "…");
  };

  const localizePreflightQuestion = (item: PreflightQuestion) => {
    const gapType = String((item as Record<string, unknown>).gap_type ?? "");
    const key = PREFLIGHT_GAP_KEYS[gapType];
    return key ? t(key) : item.question;
  };

  const localizedRejectionReason = (row: Record<string, unknown>) => {
    const zh = String(row.reason_zh ?? "").trim();
    const en = String(row.reason_en ?? "").trim();
    const localized = language === "en" ? en : zh;
    if (localized) return localized;
    const original = String(row.validation_reason ?? row.reason ?? "").trim();
    return `${t("workbench.answerRejectedSummary")}${original ? ` ${original}` : ""}`;
  };
  const clarificationNotice = (data: ClarificationResult | null | undefined) => {
    if (!data) return "";
    if (data.ok) {
      return data.decision === "skipped"
        ? t("workbench.clarificationSkipped")
        : data.decision === "optional_only_unvalidated"
          ? t("workbench.clarificationOptionalUnvalidated")
          : rejectedOptional ? t("workbench.optionalRejected") : t("workbench.answersApplied");
    }
    if (data.decision === "blocking_unanswered") return t("workbench.clarificationBlocking");
    if (data.decision === "validation_failed") return t("workbench.clarificationValidationFailed");
    if (data.decision === "mandatory_rejected") return t("workbench.clarificationMandatoryRejected");
    return data.message;
  };

  const questionBlock = (item: PreflightQuestion, mandatory: boolean) => {
    const qid = String(item.gap_id ?? item.question_id ?? "");
    return (
      <div key={qid || item.question} style={{ marginBottom: 14 }}>
        <Space size={6} style={{ marginBottom: 4 }}>
          <Tag color={mandatory ? "red" : "blue"}>{mandatory ? t("workbench.mandatory") : t("workbench.optional")}</Tag>
          {item.requirement_id ? <Tag>{item.requirement_id}</Tag> : null}
          {item.gap_type ? <Text type="secondary" style={{ fontSize: 12 }}>{item.gap_type}</Text> : null}
        </Space>
        <Paragraph style={{ marginBottom: 4, fontWeight: 500 }}>{localizePreflightQuestion(item)}</Paragraph>
        {item.source_quote ? (
          <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 6 }}>
            “{String(item.source_quote).slice(0, 400)}”
          </Paragraph>
        ) : null}
        <Input.TextArea
          rows={2}
          value={answers[qid]
            ?? String((item as Record<string, unknown>).answer ?? "")}
          placeholder={t("workbench.answerPlaceholder")}
          onChange={(event) => setAnswers((current) => ({ ...current, [qid]: event.target.value }))}
        />
        {rejectedByQuestion[qid] ? (
          <Alert
            style={{ marginTop: 6 }}
            type="error"
            showIcon
            message={localizedRejectionReason(rejectedByQuestion[qid])}
          />
        ) : null}
      </div>
    );
  };

  return (
    <div>
      <p className="uat-page-desc">{t("workbench.desc")}</p>

      <Row gutter={[16, 16]}>
        <Col xs={24} xl={14}>
          <SectionCard title={t("workbench.uploadTitle")}
            subtitle={t("workbench.uploadHint", { size: config?.upload.max_mb ?? 30 })}>
            <Dragger
              accept={(config?.upload.suffixes ?? [".docx", ".pdf", ".md"]).join(",")}
              multiple={false}
              showUploadList={false}
              disabled={uploading}
              beforeUpload={(file) => {
                void handleUpload(file as File);
                return false;
              }}
            >
              <p className="ant-upload-drag-icon"><CloudUploadOutlined /></p>
              <p className="ant-upload-text">
                {uploading ? t("common.loading") : t("workbench.uploadTitle")}
              </p>
              <p className="ant-upload-hint">{t("workbench.uploadHint", { size: config?.upload.max_mb ?? 30 })}</p>
            </Dragger>
            {uploadError ? <Alert style={{ marginTop: 10 }} type="error" showIcon message={uploadError} /> : null}
            {upload ? (
              <Alert
                style={{ marginTop: 10 }}
                type="success"
                showIcon
                message={t("workbench.uploadDone", { name: upload.name })}
                description={
                  <Space size={8} wrap>
                    <Text type="secondary" className="uat-mono">{upload.upload_id}</Text>
                    <Text type="secondary">{(upload.size / 1024).toFixed(1)} KB</Text>
                    <Button size="small" onClick={() => {
                      setUpload(null);
                      setRunId("");
                      setRequirementCountManual(false);
                      setPreflightStartedAt(0);
                      window.sessionStorage.removeItem(UPLOAD_KEY);
                    }}>{t("workbench.replace")}</Button>
                  </Space>
                }
              />
            ) : null}

            <Divider />
            <Alert type="warning" showIcon message={t("workbench.experimentTitle")}
                   description={t("workbench.experimentBody")} />
          </SectionCard>

          <SectionCard title={t("workbench.configTitle")} extra={(
            <Space size={6}>
              <Text style={{ fontSize: 12 }}>
                {demoMode ? t("workbench.demoMode") : t("workbench.realMode")}
              </Text>
              <Switch size="small" checked={demoMode} loading={demoMutation.isPending}
                      onChange={(checked) => {
                        setDemoMode(checked);
                        if (checked) demoMutation.mutate();
                      }} />
            </Space>
          )}>
            <Form layout="vertical" size="middle">
              <Row gutter={16}>
                <Col xs={24} md={12}>
                  <Form.Item label={t("workbench.backend")}>
                    <Radio.Group
                      optionType="button"
                      buttonStyle="solid"
                      value={backend}
                      onChange={(event) => {
                        const next = String(event.target.value);
                        app.setPreferences({
                          backend: next as "codebuddy_cli" | "direct_api",
                          ...(next === "codebuddy_cli" ? { bank_v1: false, react: false } : {}),
                        });
                      }}
                      options={(config?.backends ?? []).map((item) => ({
                        label: language === "en" ? item.label_en : item.label_zh,
                        value: item.id,
                      }))}
                    />
                  </Form.Item>
                </Col>
                <Col xs={24} md={12}>
                  <Form.Item label={t("workbench.model")}>
                    <Select
                      value={model}
                      options={(config?.models ?? []).map((item) => ({
                        value: item.id, label: pick(item.label, item.id),
                      }))}
                      onChange={(value) => app.setPreferences({ model: value })}
                    />
                  </Form.Item>
                </Col>
                <Col xs={24} md={12}>
                  <Form.Item label={t("workbench.prompt")}>
                    <Select
                      value={promptVersion}
                      options={promptOptions.map((item) => ({
                        value: item.id, label: pick(item.label, item.id),
                      }))}
                      onChange={(value) => app.setPreferences({ prompt_version: value })}
                    />
                  </Form.Item>
                </Col>
                <Col xs={24} md={12}>
                  <Form.Item label={t("workbench.issueAgent")} tooltip={t("workbench.experimentBody")}>
                    <Switch checked={issueAgent}
                            onChange={(value) => app.setPreferences({ issue_agent: value })} />
                  </Form.Item>
                </Col>
              </Row>

              <div style={{ background: "#f7f9fc", border: "1px solid #e3e9f2", borderRadius: 6,
                            padding: "10px 12px", marginBottom: 8 }}>
                <Space direction="vertical" size={8} style={{ width: "100%" }}>
                  <Space size={8} wrap>
                    <Tooltip title={backend === "direct_api" ? "" : t("workbench.directApiOnly")}>
                      <Switch
                        size="small"
                        disabled={backend !== "direct_api"}
                        checked={bankV1}
                        onChange={(value) => app.setPreferences({
                          bank_v1: value, ...(value ? {} : { react: false }),
                        })}
                      />
                    </Tooltip>
                    <Text>{t("workbench.bankV1")}</Text>
                  </Space>
                  <Space size={8} wrap>
                    <Switch
                      size="small"
                      disabled={backend !== "direct_api" || !bankV1}
                      checked={react}
                      onChange={(value) => app.setPreferences({ react: value })}
                    />
                    <Text>{t("workbench.react")}</Text>
                  </Space>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {backend === "direct_api" ? t("workbench.directApiOnly") : t("workbench.codebuddyNoBank")}
                  </Text>
                </Space>
              </div>
            </Form>
          </SectionCard>

          <SectionCard
            title={t("workbench.preflightTitle")}
            subtitle={t("workbench.preflightDesc")}
            extra={
              <Button
                type="primary"
                icon={<SafetyOutlined />}
                disabled={!upload}
                loading={createTask.isPending}
                onClick={() => createTask.mutate()}
              >
                {t("workbench.startPreflight")}
              </Button>
            }
          >
            {!runId ? <Empty description={t("workbench.uploadRequired")} /> : null}
            {runId ? (
              <Space direction="vertical" size={12} style={{ width: "100%" }}>
                <Space size={8} wrap>
                  <Text type="secondary">Run</Text>
                  <Text className="uat-mono">{runId}</Text>
                  <Button size="small" icon={<ReloadOutlined />}
                          onClick={() => queryClient.invalidateQueries({ queryKey: ["preflight", runId] })}>
                    {t("common.refresh")}
                  </Button>
                </Space>
                {preflightSubmitting ? (
                  <Alert type="info" showIcon
                         message={t("workbench.preflightSubmitting")} />
                ) : null}
                {preflightRunning ? (
                  <Space direction="vertical" size={4} style={{ width: "100%" }}>
                    <Progress percent={preflightPercent} status="active"
                              showInfo={false} />
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {t("workbench.preflightRunning", { stage: localizePreflightStage(preflight?.stage) })}
                      {preflightElapsed ? ` · ${preflightElapsed}s` : ""}
                    </Text>
                    <Button size="small" danger loading={stopPreflight.isPending}
                            onClick={() => stopPreflight.mutate()}>
                      {t("workbench.stopPreflight")}
                    </Button>
                  </Space>
                ) : null}
                {submitAnswers.isPending ? (
                  <Alert type="info" showIcon message={t("workbench.preflightValidating")} />
                ) : null}
                {warnings.map((item) => (
                  <Alert key={item} type="warning" showIcon message={item} />
                ))}
                {preflightError ? (
                  <Alert type="warning" showIcon message={preflightError} />
                ) : null}
                {showQuestions ? (
                  <div>
                    {showMandatory ? (
                      <Alert
                        type="warning"
                        showIcon
                        message={t("workbench.questions")}
                        description={t("workbench.pendingConfirmation", { count: mandatoryQuestions.length })}
                        style={{ marginBottom: 12 }}
                      />
                    ) : null}
                    {showMandatory ? mandatoryQuestions.map((item) => questionBlock(item, true)) : null}
                    {showOptional ? (
                      <Collapse
                        ghost
                        defaultActiveKey={rejectedOptional ? ["optional"] : undefined}
                        items={[{
                          key: "optional",
                          label: `${t("workbench.optional")} (${optionalQuestions.length})`,
                          children: optionalQuestions.map((item) => questionBlock(item, false)),
                        }]}
                      />
                    ) : null}
                    <Space wrap>
                      <Button type="primary" loading={submitAnswers.isPending}
                              onClick={() => submitAnswers.mutate()}>
                        {t("workbench.submitAnswers")}
                      </Button>
                      <Button loading={skipClarification.isPending}
                              onClick={() => skipClarification.mutate()}>
                        {t("workbench.skipClarification")}
                      </Button>
                    </Space>
                  </div>
                ) : null}
                {clarification ? (
                  <Alert
                    type={clarification.ok
                      ? (rejectedOptional ? "warning" : "success") : "error"}
                    showIcon
                    message={clarificationNotice(clarification)}
                  />
                ) : null}
                {preflightDone && !showMandatory && !rejectedOptional ? (
                  <Alert type="success" showIcon message={t("workbench.preflightDone")} />
                ) : null}
                {actionError ? <Alert type="error" showIcon message={actionError} /> : null}
              </Space>
            ) : null}
          </SectionCard>

          <SectionCard title={t("workbench.generationTitle")}
                       subtitle={t("workbench.preflightDesc")}>
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <Button
                type="primary"
                size="large"
                icon={<PlayCircleOutlined />}
                disabled={!canStart || running}
                loading={startTask.isPending}
                onClick={() => startTask.mutate()}
              >
                {t("workbench.startGeneration")}
              </Button>
              {!canStart && runId ? (
                <Text type="secondary">{t("workbench.preflightDesc")}</Text>
              ) : null}
              {actionError ? <Alert type="error" showIcon message={actionError} /> : null}
            </Space>
          </SectionCard>
        </Col>

        <Col xs={24} xl={10}>
          <SectionCard
            title={t("workbench.estimate")}
            subtitle={t("workbench.estimateHint")}
          >
            <div style={{
              display: "flex", flexWrap: "wrap", justifyContent: "flex-end",
              alignItems: "center", gap: 6, marginBottom: 8,
            }}>
              <InputNumber size="small" min={1} max={10000} value={requirementCount}
                           style={{ width: 80 }}
                           onChange={(value) => {
                             setRequirementCountManual(true);
                             setRequirementCount(Number(value ?? 5));
                           }} />
              <Text type="secondary" style={{ fontSize: 11 }}>{t("workbench.requirementCount")}</Text>
            </div>
            {estimateQuery.data ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 16,
                              justifyContent: "space-between", alignItems: "flex-end" }}>
                  <div>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {t("tasks.estimatedTotal")}
                    </Text>
                    <div style={{ fontSize: 28, fontWeight: 600, lineHeight: 1.2 }}>
                      {estimateQuery.data.estimate_seconds == null
                        ? t("workbench.estimateUnavailable")
                        : formatEstimateDuration(estimateQuery.data.estimate_seconds, language)}
                    </div>
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {t("workbench.estimateRange")}
                    </Text>
                    <div style={{ fontSize: 15 }}>
                      {(() => {
                        const low = estimateQuery.data.lower_seconds
                          ?? durationFromRangeText(estimateQuery.data.range_low);
                        const high = estimateQuery.data.upper_seconds
                          ?? durationFromRangeText(estimateQuery.data.range_high);
                        return low != null && high != null
                          ? `${formatEstimateDuration(low, language)} – ${formatEstimateDuration(high, language)}`
                          : "N/A";
                      })()}
                    </div>
                  </div>
                </div>
                <Space wrap size={4}>
                  <Tag color="blue">
                    {t("workbench.requirementCount")}: {estimateQuery.data.requirement_count}
                  </Tag>
                  <Tooltip title={`${estimateView?.mode ?? estimateQuery.data.estimate_mode} · ${
                    t(estimateModeHintKey(estimateView?.mode ?? estimateQuery.data.estimate_mode))}`}>
                    <Tag>{t(estimateModeKey(estimateView?.mode ?? estimateQuery.data.estimate_mode))}</Tag>
                  </Tooltip>
                </Space>
                <Text type="secondary" style={{ fontSize: 12, wordBreak: "break-word" }}>
                  {t(estimateDescriptionKey(estimateView?.mode ?? estimateQuery.data.estimate_mode), {
                    history: String(estimateView?.historySamples ?? "—"),
                    requirements: String(estimateQuery.data.requirement_count),
                  })}
                </Text>
                <Collapse
                  ghost
                  size="small"
                  items={[{
                    key: "estimate-details",
                    label: t("workbench.estimateDetails"),
                    children: (
                      <dl className="uat-kv" style={{ margin: 0 }}>
                        <dt>{t("workbench.estimateProfile")}</dt>
                        <dd>{estimateView?.profile || "—"}</dd>
                        <dt>{t("workbench.estimateSamples")}</dt>
                        <dd>E{estimateView?.extractionSamples ?? "—"} / G{estimateView?.generatorSamples ?? "—"} / R{estimateView?.reviewerSamples ?? "—"}</dd>
                        <dt>{t("workbench.estimateThreshold")}</dt>
                        <dd>{estimateView?.threshold ?? "—"}</dd>
                        <dt>{t("workbench.estimateHistorySamples")}</dt>
                        <dd>{estimateView?.historySamples ?? "—"}</dd>
                        <dt>{t("workbench.estimateBasis")}</dt>
                        <dd style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                          {estimateQuery.data.estimate_basis || "—"}
                          <div style={{ marginTop: 6, color: "rgba(0,0,0,.45)" }}>
                            {t("workbench.estimateReliability")}
                          </div>
                        </dd>
                      </dl>
                    ),
                  }]}
                />
              </div>
            ) : <Text type="secondary">{estimateQuery.error ? errorMessage(estimateQuery.error) : t("common.loading")}</Text>}
          </SectionCard>

          <SectionCard title={t("workbench.taskOverview")} extra={
            <Button type="link" size="small" onClick={() => navigate("/tasks")}>
              {t("workbench.openTaskCenter")}
            </Button>
          }>
            {!runId ? <Empty description={t("header.noWorkspace")} /> : (
              <Space direction="vertical" size={10} style={{ width: "100%" }}>
                <Space size={8} wrap>
                  <StatusTag status={taskQuery.data?.status ?? (preflight?.status === "running" ? "running" : "waiting")} />
                  <Text className="uat-mono">{runId}</Text>
                </Space>
                <Text type="secondary">{t("workbench.currentStage")}：{taskQuery.data?.stage_label || preflight?.stage || "—"}</Text>
                <Progress percent={taskQuery.data?.percent ?? 0} status={running ? "active" : "normal"} />
                {taskQuery.data?.failure ? (
                  <Alert type="error" showIcon message={t("tasks.failure")}
                         description={String(taskQuery.data.failure)} />
                ) : null}
                {upload ? (
                  <dl className="uat-kv">
                    <dt>{t("workbench.uploadTitle")}</dt><dd>{upload.name}</dd>
                    <dt>{t("header.backend")}</dt><dd>{backend === "direct_api" ? "Direct API" : "CodeBuddy"}</dd>
                    <dt>{t("header.model")}</dt><dd>{model} · {promptVersion}</dd>
                    <dt>BANK_V1</dt><dd>{bankV1 ? "ON" : "OFF"}{react ? " · ReAct" : ""}</dd>
                  </dl>
                ) : null}
              </Space>
            )}
          </SectionCard>

          {runId ? (
            <SectionCard
              title={t("workbench.liveLog")}
              extra={(
                <Space size={6}>
                  <Text type="secondary" style={{ fontSize: 11 }}>
                    {liveMeta?.stage ?? taskQuery.data?.stage_label ?? ""}
                  </Text>
                  <a href={`/api/tasks/${runId}/logs/download`}>{t("tasks.downloadLog")}</a>
                </Space>
              )}
            >
              <pre className="uat-log">
                {liveLines.length ? liveLines.join("\n") : t("tasks.noLogs")}
              </pre>
            </SectionCard>
          ) : null}
        </Col>
      </Row>
    </div>
  );
}

function formatSeconds(seconds: number | null): string {
  if (seconds === null || seconds === undefined) return "—";
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m ${total % 60}s`;
  return `${total}s`;
}
