import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, App as AntApp, Button, Col, Descriptions, InputNumber, Row, Space, Statistic,
  Table, Tag, Typography,
} from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { api, errorMessage, humanSize } from "../api/client";
import type { MonitorResponse, SystemStatus } from "../api/types";
import { localeDate, useI18n } from "../i18n";
import { SectionCard } from "../components/SectionCard";
import { JsonBlock } from "../components/JsonBlock";

const { Text } = Typography;

export function Monitor() {
  const { t, language } = useI18n();
  const queryClient = useQueryClient();
  const { message } = AntApp.useApp();
  const [timeLimit, setTimeLimit] = useState<number | null>(null);

  const statusQuery = useQuery({
    queryKey: ["system-status"],
    queryFn: ({ signal }) => api.get<SystemStatus>("/api/system/status", signal),
    refetchInterval: 4000,
  });
  const monitorQuery = useQuery({
    queryKey: ["system-monitor"],
    queryFn: ({ signal }) => api.get<MonitorResponse>("/api/system/monitor", signal),
    refetchInterval: 8000,
  });
  const limitsMutation = useMutation({
    mutationFn: (patch: Record<string, number>) => api.patch("/api/system/limits", patch),
    onSuccess: () => {
      message.success(t("common.success"));
      queryClient.invalidateQueries({ queryKey: ["system-status"] });
      queryClient.invalidateQueries({ queryKey: ["system-monitor"] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });
  const allowMutation = useMutation({
    mutationFn: () => api.post("/api/system/allow-models"),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["system-status"] });
      queryClient.invalidateQueries({ queryKey: ["system-monitor"] });
    },
    onError: (error) => message.error(errorMessage(error)),
  });

  const monitor = monitorQuery.data;
  const status = statusQuery.data;
  const timings = (monitor?.api_timings ?? {}) as Record<string, unknown>;
  const usage = (monitor?.model_usage ?? {}) as Record<string, unknown>;

  return (
    <div>
      <p className="uat-page-desc">{t("monitor.desc")}</p>
      <Row gutter={[12, 12]} style={{ marginBottom: 16 }}>
        <Col xs={12} md={6}>
          <Statistic title={t("monitor.running")} value={status?.running_count ?? 0} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title={t("monitor.queued")} value={status?.queued_count ?? 0} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title={t("header.limit")} value={status?.concurrency_limit ?? 2} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="API p95" value={`${timings.p95_ms ?? "—"} ms`} />
        </Col>
      </Row>

      {status?.control.models_blocked ? (
        <Alert type="error" showIcon style={{ marginBottom: 16 }}
               message={t("header.modelsBlocked")}
               description={status.control.block_reason || "operator stop"}
               action={<Button size="small" type="primary" loading={allowMutation.isPending}
                               onClick={() => allowMutation.mutate()}>{t("header.allowModels")}</Button>} />
      ) : null}

      <Row gutter={[16, 16]}>
        <Col xs={24} xl={12}>
          <SectionCard title={t("monitor.health")} extra={
            <Button size="small" icon={<ReloadOutlined />} onClick={() => {
              statusQuery.refetch(); monitorQuery.refetch();
            }}>{t("common.refresh")}</Button>
          }>
            {monitor ? (
              <Descriptions size="small" bordered column={1}
                items={Object.entries(monitor.health).map(([key, value]) => ({
                  key, label: key,
                  children: typeof value === "boolean"
                    ? <Tag color={value ? "green" : "red"}>{value ? "OK" : "NO"}</Tag>
                    : String(value),
                }))} />
            ) : <Text>{t("common.loading")}</Text>}
          </SectionCard>

          <SectionCard title={t("monitor.limits")}>
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <Space wrap>
                <Text>{t("header.limit")}</Text>
                <InputNumber min={1} max={2} value={status?.concurrency_limit ?? 2}
                             onChange={(value) => limitsMutation.mutate({ concurrency_limit: Number(value) })} />
                <Text type="secondary">CodeBuddy = 1</Text>
              </Space>
              <Space wrap>
                <Text>{t("monitor.timeLimit")}</Text>
                <InputNumber min={0} max={1440}
                             value={timeLimit ?? status?.control.task_time_limit_minutes ?? 0}
                             onChange={(value) => setTimeLimit(Number(value ?? 0))} />
                <Button size="small" loading={limitsMutation.isPending} onClick={() => limitsMutation.mutate({
                  task_time_limit_minutes: Number(timeLimit ?? status?.control.task_time_limit_minutes ?? 0),
                })}>{t("monitor.setLimit")}</Button>
              </Space>
              <Alert type="info" showIcon message={String((monitor?.limits as Record<string, unknown>)?.budget_note ?? "")} />
            </Space>
          </SectionCard>

          <SectionCard title={t("monitor.workers")}>
            {monitor ? (
              <JsonBlock value={monitor.workers} maxHeight={260} />
            ) : <Text>{t("common.loading")}</Text>}
          </SectionCard>

          <SectionCard title={t("monitor.stages")}>
            <Table
              rowKey="run_id"
              size="small"
              pagination={false}
              dataSource={monitor?.agent_stages ?? []}
              columns={[
                { title: "Run", dataIndex: "run_id", render: (value: string) => <span className="uat-mono">{value}</span> },
                { title: t("workbench.currentStage"), dataIndex: "stage" },
              ]}
            />
          </SectionCard>
        </Col>

        <Col xs={24} xl={12}>
          <SectionCard title={t("monitor.tasks")}>
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <Table
                rowKey="run_id"
                size="small"
                pagination={false}
                dataSource={status?.scheduler.running ?? []}
                columns={[
                  { title: "Running", dataIndex: "run_id" },
                  { title: t("header.backend"), dataIndex: "backend", width: 120 },
                  { title: t("header.model"), dataIndex: "model", width: 150 },
                ]}
              />
              <Table
                rowKey="run_id"
                size="small"
                pagination={false}
                dataSource={status?.scheduler.queued ?? []}
                columns={[
                  { title: "Queued", dataIndex: "run_id" },
                  { title: "#", dataIndex: "position", width: 60 },
                  { title: t("header.backend"), dataIndex: "backend", width: 120 },
                ]}
              />
            </Space>
          </SectionCard>

          <SectionCard title={t("monitor.usage")}>
            {monitor ? (
              <Space direction="vertical" size={8} style={{ width: "100%" }}>
                <Space wrap>
                  <Tag color={usage.available ? "green" : "default"}>
                    available: {String(usage.available)}
                  </Tag>
                  <Tag>ai_call_total: {String(usage.ai_call_total ?? "—")}</Tag>
                  <Tag>input: {usage.available ? String((usage.tokens as Record<string, unknown>)?.input_tokens ?? "N/A") : "N/A"}</Tag>
                  <Tag>output: {usage.available ? String((usage.tokens as Record<string, unknown>)?.output_tokens ?? "N/A") : "N/A"}</Tag>
                  <Tag>cache: {usage.available ? String((usage.tokens as Record<string, unknown>)?.cache_tokens ?? "N/A") : "N/A"}</Tag>
                  <Tag>reasoning: {usage.available ? String((usage.tokens as Record<string, unknown>)?.reasoning_tokens ?? "N/A") : "N/A"}</Tag>
                  <Tag>total: {usage.available ? String((usage.tokens as Record<string, unknown>)?.total_tokens ?? "N/A") : "N/A"}</Tag>
                </Space>
                <JsonBlock value={monitor.model_usage} maxHeight={220} />
              </Space>
            ) : <Text>{t("common.loading")}</Text>}
          </SectionCard>

          <SectionCard title={t("monitor.timings")}>
            {monitor ? <JsonBlock value={monitor.api_timings} maxHeight={260} /> : null}
          </SectionCard>

          <SectionCard title={t("monitor.exceptions")}>
            {monitor ? <JsonBlock value={monitor.exceptions} maxHeight={220} /> : null}
          </SectionCard>

          <SectionCard title={t("monitor.unavailable")}>
            <Space direction="vertical" size={4}>
              {(monitor?.unavailable ?? []).map((item) => (
                <Text key={item} type="secondary">· {item}</Text>
              ))}
              <Text type="secondary" style={{ fontSize: 11 }}>
                {localeDate(monitor?.generated_at, language)}
              </Text>
            </Space>
          </SectionCard>
        </Col>
      </Row>
    </div>
  );
}
