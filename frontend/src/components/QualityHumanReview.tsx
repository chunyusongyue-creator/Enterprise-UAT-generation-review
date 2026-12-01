import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, App as AntApp, Button, Input, Space, Table, Tag, Typography,
} from "antd";
import { api, errorMessage } from "../api/client";
import type {
  AcAttributionItem, HumanCandidatesResponse, ReviewAnalysis,
} from "../api/types";
import { formatAcRef, useI18n } from "../i18n";
import { JsonBlock } from "./JsonBlock";

const { Text, Paragraph } = Typography;

export function QualityHumanReview({ runId, editable }: { runId: string; editable: boolean }) {
  const { t, language } = useI18n();
  const queryClient = useQueryClient();
  const { message } = AntApp.useApp();
  const [notes, setNotes] = useState<Record<string, string>>({});

  const candidatesQuery = useQuery({
    queryKey: ["human-candidates", runId],
    queryFn: ({ signal }) => api.get<HumanCandidatesResponse>(
      `/api/runs/${runId}/quality/human-review/candidates`, signal),
    enabled: Boolean(runId),
    staleTime: 30_000,
  });
  const acQuery = useQuery({
    queryKey: ["ac-attribution", runId],
    queryFn: ({ signal }) => api.get<{ items: AcAttributionItem[] }>(
      `/api/runs/${runId}/quality/ac-attribution`, signal),
    enabled: Boolean(runId),
    staleTime: 30_000,
  });
  const analysisQuery = useQuery({
    queryKey: ["review-analysis", runId],
    queryFn: ({ signal }) => api.get<ReviewAnalysis>(
      `/api/runs/${runId}/quality/review-analysis`, signal),
    enabled: Boolean(runId),
    staleTime: 20_000,
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["human-candidates", runId] });
    queryClient.invalidateQueries({ queryKey: ["ac-attribution", runId] });
    queryClient.invalidateQueries({ queryKey: ["review-analysis", runId] });
    queryClient.invalidateQueries({ queryKey: ["quality", runId] });
  };

  const decisionMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      api.post(`/api/runs/${runId}/quality/human-review/decisions`, payload),
    onSuccess: () => { invalidate(); message.success(t("common.success")); },
    onError: (error) => message.error(errorMessage(error)),
  });
  const acMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      api.post(`/api/runs/${runId}/quality/ac-attribution/review`, payload),
    onSuccess: () => { invalidate(); message.success(t("common.success")); },
    onError: (error) => message.error(errorMessage(error)),
  });

  const candidates = candidatesQuery.data;
  const analysis = analysisQuery.data;
  const coverage = (analysis?.candidate_coverage ?? {}) as Record<string, unknown>;

  const candidateTables = useMemo(() => (candidates?.cases ?? []).map((caseItem) => (
    <div key={`${caseItem.case_id}_${caseItem.requirement_id}`}
         style={{ border: "1px solid #e3e9f2", borderRadius: 6, padding: 10, marginBottom: 10 }}>
      <Space size={8} wrap style={{ marginBottom: 6 }}>
        <Tag color="blue">{caseItem.case_id}</Tag>
        <Tag>{caseItem.requirement_id}</Tag>
        <Text type="secondary" style={{ fontSize: 11 }}>{caseItem.candidates.length} AC</Text>
      </Space>
      <Table
        rowKey="candidate_key"
        size="small"
        pagination={false}
        dataSource={caseItem.candidates}
        columns={[
          {
            title: "AC", dataIndex: "text",
            render: (value: string, record) => (
              <div>
                <Text strong style={{ fontSize: 12 }}>{record.label || record.original_list_marker}</Text>
                <Paragraph style={{ margin: 0, fontSize: 12 }}>{value}</Paragraph>
                {record.decision ? (
                  <Tag color={record.decision === "CONFIRMED" ? "green"
                    : record.decision === "REJECTED" ? "red" : "gold"}>
                    {record.decision}
                  </Tag>
                ) : null}
              </div>
            ),
          },
          {
            title: t("quality.humanNote"), width: 260,
            render: (_value, record) => (
              <Input size="small" value={notes[record.candidate_key] ?? record.review_note}
                     placeholder={t("quality.humanNote")}
                     onChange={(event) => setNotes((current) => ({
                       ...current, [record.candidate_key]: event.target.value }))} />
            ),
          },
          {
            title: t("common.actions"), width: 250,
            render: (_value, record) => {
              const payload = {
                case_id: caseItem.case_id,
                requirement_id: caseItem.requirement_id,
                candidate: {
                  source_path: record.source_path,
                  label: record.label,
                  text: record.text,
                  original_list_marker: record.original_list_marker,
                },
                note: notes[record.candidate_key] ?? record.review_note ?? "",
              };
              return (
                <Space size={4} wrap>
                  {(["CONFIRMED", "REJECTED", "PENDING"] as const).map((decision) => (
                    <Button key={decision} size="small" disabled={!editable}
                            loading={decisionMutation.isPending}
                            onClick={() => decisionMutation.mutate({ ...payload, decision })}>
                      {decision === "CONFIRMED" ? t("quality.confirmAc")
                        : decision === "REJECTED" ? t("quality.rejectAc") : t("quality.deferAc")}
                    </Button>
                  ))}
                </Space>
              );
            },
          },
        ]}
      />
    </div>
  )), [candidates, notes, editable, decisionMutation.isPending, t]);

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      {!editable ? (
        <Alert type="warning" showIcon message={t("quality.enterEditHint")} />
      ) : null}
      <Alert type="info" showIcon message={t("quality.humanCandidates")}
             description={`${t("quality.humanNote")}: 3000 chars. ${t("quality.sourceReadOnly")}`} />

      <div>
        <Text strong>{t("quality.reviewAnalysis")}</Text>
        {analysis ? (
          <Space direction="vertical" size={6} style={{ width: "100%", marginTop: 6 }}>
            <Space wrap>
              <Tag color="blue">candidate covered: {String(coverage.candidate_covered ?? "—")} / {String(coverage.total_formal_acs ?? "—")}</Tag>
              <Tag>covered requirements: {analysis.covered_requirements} / {analysis.requirement_count}</Tag>
              <Tag color="green">confirmed: {analysis.confirmed_requirements}</Tag>
              <Tag>{analysis.workspace_source} · {analysis.rows} rows</Tag>
              <Tag color="orange">{analysis.review_status}</Tag>
            </Space>
            <Table
              rowKey="requirement_id"
              size="small"
              pagination={{ pageSize: 8 }}
              dataSource={analysis.traceability}
              columns={[
                { title: "Requirement", dataIndex: "requirement_id", width: 130 },
                { title: t("quality.traceability"), dataIndex: "title" },
                { title: "Cases", dataIndex: "case_ids",
                  render: (value: string[]) => value.join(", ") || "—" },
                { title: t("status.confirmed"), dataIndex: "confirmed_case_ids", width: 180,
                  render: (value: string[]) => value.join(", ") || "—" },
                { title: t("common.status"), dataIndex: "covered", width: 100,
                  render: (value: boolean) => <Tag color={value ? "green" : "red"}>
                    {value ? "COVERED" : "GAP"}</Tag> },
              ]}
            />
          </Space>
        ) : <Text>{t("common.loading")}</Text>}
      </div>

      <div>
        <Text strong>{t("quality.humanCandidates")}</Text>
        {candidatesQuery.error ? (
          <Alert type="error" showIcon message={errorMessage(candidatesQuery.error)} />
        ) : null}
        {candidates && !candidates.available ? (
          <Alert type="warning" showIcon message={t("quality.humanNoCandidates")} />
        ) : null}
        <div style={{ marginTop: 6 }}>{candidateTables}</div>
      </div>

      <div>
        <Text strong>{t("quality.acAttribution")}</Text>
        <Table
          rowKey="case_id"
          size="small"
          pagination={{ pageSize: 10 }}
          dataSource={acQuery.data?.items ?? []}
          columns={[
            { title: "Case", dataIndex: "case_id", width: 120 },
            { title: "Requirement", dataIndex: "requirement_id", width: 120 },
            { title: "ac_ref", dataIndex: "ac_ref", width: 150,
              render: (value: string) => formatAcRef(value, language) || "—" },
            { title: "ac_reason", dataIndex: "ac_reason" },
            { title: t("common.status"), dataIndex: "decision", width: 100,
              render: (value: string) => value
                ? <Tag color={value === "AGREE" ? "green" : value === "DISAGREE" ? "red" : "gold"}>{value}</Tag>
                : <Tag>PENDING</Tag> },
            { title: t("common.actions"), width: 260,
              render: (_value, record) => (
                <Space size={4} wrap>
                  {(["AGREE", "DISAGREE", "PENDING"] as const).map((decision) => (
                    <Button key={decision} size="small" disabled={!editable}
                            loading={acMutation.isPending}
                            onClick={() => acMutation.mutate({
                              case_id: record.case_id, decision, note: "",
                            })}>
                      {decision === "AGREE" ? t("quality.agree")
                        : decision === "DISAGREE" ? t("quality.disagree") : t("quality.deferAc")}
                    </Button>
                  ))}
                </Space>
              ) },
          ]}
        />
      </div>

      <details>
        <summary style={{ cursor: "pointer", color: "#1c4e8f" }}>{t("quality.rawJson")}</summary>
        <div style={{ marginTop: 8 }}>
          <JsonBlock value={{ candidates, analysis, ac: acQuery.data }} maxHeight={320} />
        </div>
      </details>
    </Space>
  );
}
