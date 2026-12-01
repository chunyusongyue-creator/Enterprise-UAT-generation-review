import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Alert, Button, Col, Descriptions, Empty, Row, Select, Space, Statistic, Table, Tabs,
  Tag, Tooltip, Typography,
} from "antd";
import { AuditOutlined, DownloadOutlined, ReloadOutlined } from "@ant-design/icons";
import { api, downloadUrl, errorMessage, humanSize } from "../api/client";
import type { QualityResponse, RunListResponse } from "../api/types";
import { localeDate, useI18n } from "../i18n";
import { useApp } from "../state/AppContext";
import { SectionCard } from "../components/SectionCard";
import { JsonBlock } from "../components/JsonBlock";
import { QualityHumanReview } from "../components/QualityHumanReview";

const { Text, Paragraph } = Typography;

interface WorkspaceQuality {
  case_count: number;
  deleted_cases: number;
  ai_review: {
    valid_samples: number;
    pass_samples: number;
    pass_rate: number | null;
    coverage: number | null;
    status_counts: Record<string, number>;
  };
  human_review: Record<string, number>;
  ac: { original_total: number | null; actual_reference_count: number; verified_count: number };
  sources: Record<string, number>;
  final_gate_scope: string;
  note: string;
}

interface QualitySummary {
  run_id: string;
  pipeline_status: string;
  gate_status: string;
  pipeline_completed: boolean;
  counts_v2: Record<string, number>;
  counts_v1?: Record<string, number>;
  counts_evidence_v1?: Record<string, number>;
  counts_v1_source?: string;
  counts_v2_source: string;
  coverage: QualityResponse["coverage"];
  reviewer_counts: Record<string, unknown>;
  repair_count: number;
  evidence_counts: Record<string, unknown>;
  human_review_available: boolean;
  summary_status: string;
  final_case_count?: number;
  requirement_count?: number;
  reviewer_status?: string;
  repair_batch_count?: number;
  repair_round_count?: number;
  repair_max_rounds?: number;
  case_classification_counts?: Record<string, number>;
}

export function Quality() {
  const { t, language } = useI18n();
  const app = useApp();
  const [searchParams] = useSearchParams();
  const paramRun = searchParams.get("run") ?? "";
  const [runId, setRunId] = useState(paramRun || app.viewingRun?.run_id || app.editingRun?.run_id || "");
  const runsQuery = useQuery({
    queryKey: ["runs", "quality-select"],
    queryFn: ({ signal }) => api.get<RunListResponse>("/api/runs?page_size=200", signal),
    staleTime: 60_000,
  });

  const summaryQuery = useQuery({
    queryKey: ["quality", runId, "summary"],
    queryFn: ({ signal }) => api.get<QualitySummary>(`/api/runs/${runId}/quality/summary`, signal),
    enabled: Boolean(runId),
    staleTime: 60_000,
  });

  const qualityQuery = useQuery({
    queryKey: ["quality", runId, "full"],
    queryFn: ({ signal }) => api.get<QualityResponse>(`/api/runs/${runId}/quality`, signal),
    enabled: Boolean(runId),
    staleTime: 60_000,
  });

  const workspaceQuery = useQuery({
    queryKey: ["quality", runId, "workspace"],
    queryFn: ({ signal }) => api.get<WorkspaceQuality>(`/api/runs/${runId}/quality/workspace`, signal),
    enabled: Boolean(runId),
    staleTime: 30_000,
  });

  const quality = qualityQuery.data;
  const workspace = workspaceQuery.data;
  const summary = summaryQuery.data;
  const runs = runsQuery.data?.items ?? [];

  const coverageItems = useMemo(() => {
    const items = quality?.coverage.requirements ?? [];
    return items.slice(0, 200).map((item, index) => ({
      key: index,
      requirement_id: String((item as Record<string, unknown>).requirement_id ?? ""),
      total: String((item as Record<string, unknown>).total_formal_acs ?? "—"),
      covered: String((item as Record<string, unknown>).candidate_covered_ac_count ?? "—"),
      status: String((item as Record<string, unknown>).candidate_coverage_status ?? ""),
    }));
  }, [quality]);

  return (
    <div>
      <p className="uat-page-desc">{t("quality.desc")}</p>
      <SectionCard
        title={(
          <Space wrap>
            <AuditOutlined />
            <span>{t("quality.title")}</span>
            {runId ? <Tag className="uat-mono">{runId}</Tag> : null}
            <Tag color="green">{t("quality.sourceReadOnly")}</Tag>
            <Tag color="blue">{t("quality.modelCallsZero")}</Tag>
          </Space>
        )}
        extra={(
          <Space wrap>
            <Select
              showSearch style={{ width: 320 }} optionFilterProp="label"
              placeholder={t("quality.selectRun")}
              value={runId || undefined}
              options={runs.map((item) => ({
                value: item.run_id,
                label: `${item.run_id} · ${item.model || "—"} · ${item.status}`,
              }))}
              onChange={(value) => setRunId(value)}
            />
            <Button icon={<ReloadOutlined />} onClick={() => {
              summaryQuery.refetch();
              qualityQuery.refetch();
              workspaceQuery.refetch();
            }}>{t("common.refresh")}</Button>
          </Space>
        )}
      >
        {!runId ? <Empty description={t("quality.selectRun")} /> : null}
        {summaryQuery.error ? <Alert type="error" showIcon message={errorMessage(summaryQuery.error)} /> : null}
        {summary ? (
          <Space wrap style={{ marginBottom: 8 }}>
            <Tag color="blue">{t("quality.originalScope")}</Tag>
            <Tooltip title={t("quality.originalScopeHint")}>
              <Text type="secondary" style={{ fontSize: 12 }}>{t("quality.originalScopeShort")}</Text>
            </Tooltip>
          </Space>
        ) : null}
        {summary ? (
          <Row gutter={[12, 12]} style={{ marginBottom: 8 }}>
            <Col xs={12} md={6}>
              <Statistic title={t("quality.pipelineStatus")} value={summary.pipeline_status || "—"}
                         valueStyle={{ fontSize: 16 }} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title={t("quality.gateStatus")} value={summary.gate_status || "—"}
                         valueStyle={{ fontSize: 16 }} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title={t("quality.countsV2")}
                         value={Object.entries(summary.counts_v2 ?? {})
                           .map(([key, value]) => `${key}:${value}`).join("  ") || "—"}
                         valueStyle={{ fontSize: 13 }} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title={t("quality.coverage")}
                         value={`${summary.coverage?.candidate_covered ?? "—"} / ${summary.coverage?.total_formal_acs ?? "—"}`}
                         valueStyle={{ fontSize: 16 }} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title="Reviewer" value={summary.reviewer_status || "—"} valueStyle={{ fontSize: 14 }} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title={t("quality.repairRecords")} value={summary.repair_count ?? 0} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title={t("quality.humanAvailable")}
                         value={summary.human_review_available ? "YES" : "NO"} valueStyle={{ fontSize: 16 }} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title={t("quality.evidenceAvailable")}
                         value={Object.keys(summary.evidence_counts ?? {}).length ? "YES" : "—"}
                         valueStyle={{ fontSize: 16 }} />
            </Col>
          </Row>
        ) : null}
        {summary ? (
          <Space wrap style={{ marginBottom: 8 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              {t("quality.countsSource")}: {summary.counts_v2_source || "—"}
            </Text>
            <Text type="secondary" style={{ fontSize: 12 }}>
              {t("workbench.questions")}: {summary.requirement_count ?? "—"} / cases: {summary.final_case_count ?? "—"}
            </Text>
            {summary.repair_batch_count ? (
              <Tag>repair batches: {summary.repair_batch_count}</Tag>
            ) : null}
            <Tag color="blue">
              repair rounds: {summary.repair_round_count ?? 0} / max {summary.repair_max_rounds ?? 3}
            </Tag>
            {Object.entries(summary.case_classification_counts ?? {}).map(([key, value]) => (
              <Tag key={key} color={key === "PASS" ? "green" : key === "FALSE" ? "red" : "orange"}>
                {key}: {value}
              </Tag>
            ))}
          </Space>
        ) : null}
      </SectionCard>

      {runId ? (
        <SectionCard
          title={(
            <Space wrap>
              <span>{t("quality.workspaceScope")}</span>
              <Tag color="purple">{t("quality.workspaceScopeTag")}</Tag>
            </Space>
          )}
          subtitle={t("quality.workspaceScopeHint")}
        >
          {workspace ? (
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <Row gutter={[12, 12]}>
                <Col xs={12} md={4}>
                  <Tooltip title={t("quality.workspaceCasesHint")}>
                    <Statistic title={t("quality.workspaceCases")} value={workspace.case_count} />
                  </Tooltip>
                </Col>
                <Col xs={12} md={4}>
                  <Tooltip title={t("quality.validSamplesHint")}>
                    <Statistic title={t("quality.validSamples")}
                               value={workspace.ai_review.valid_samples} />
                  </Tooltip>
                </Col>
                <Col xs={12} md={4}>
                  <Tooltip title={t("quality.validPassRateHint")}>
                    <Statistic title={t("quality.validPassRate")}
                               value={workspace.ai_review.pass_rate === null
                                 ? "N/A" : `${workspace.ai_review.pass_rate}%`} />
                  </Tooltip>
                </Col>
                <Col xs={12} md={4}>
                  <Tooltip title={t("quality.reviewCoverageHint")}>
                    <Statistic title={t("quality.reviewCoverage")}
                               value={workspace.ai_review.coverage === null
                                 ? "N/A" : `${workspace.ai_review.coverage}%`} />
                  </Tooltip>
                </Col>
                <Col xs={12} md={4}>
                  <Tooltip title={t("quality.unreviewedHint")}>
                    <Statistic title={t("quality.unreviewed")}
                               value={workspace.ai_review.status_counts.Unreviewed ?? 0} />
                  </Tooltip>
                </Col>
                <Col xs={12} md={4}>
                  <Tooltip title={t("quality.notRereviewedHint")}>
                    <Statistic title={t("quality.notRereviewed")}
                               value={workspace.ai_review.status_counts["Not Re-reviewed"] ?? 0} />
                  </Tooltip>
                </Col>
              </Row>
              <Space wrap>
                <Tooltip title={t("quality.humanConfirmedHint")}>
                  <Tag color="green">{t("quality.humanConfirmed")}: {workspace.human_review.confirmed ?? 0}</Tag>
                </Tooltip>
                <Tooltip title={t("quality.humanRejectedHint")}>
                  <Tag color="red">{t("quality.humanRejected")}: {workspace.human_review.rejected ?? 0}</Tag>
                </Tooltip>
                <Tag>{t("quality.humanPending")}: {workspace.human_review.pending ?? 0}</Tag>
                <Tooltip title={t("quality.acReferenceHint")}>
                  <Tag>{t("quality.acReference")}: {workspace.ac.actual_reference_count}</Tag>
                </Tooltip>
                <Tooltip title={t("quality.acVerifiedHint")}>
                  <Tag color="blue">{t("quality.acVerified")}: {workspace.ac.verified_count}
                    {" / "}{workspace.ac.original_total ?? "N/A"}</Tag>
                </Tooltip>
                <Tag>{t("quality.finalGateScope")}: {
                  workspace.final_gate_scope === "ORIGINAL_GENERATION_ONLY"
                    ? t("quality.originalOnly") : workspace.final_gate_scope}</Tag>
              </Space>
              <Alert type="info" showIcon message={t("quality.workspaceNote")}
                     description={t("quality.workspaceNoteText")} />
            </Space>
          ) : <Text type="secondary">{t("common.loading")}</Text>}
        </SectionCard>
      ) : null}

      {runId ? (
        <SectionCard title={t("quality.overview")}>
          <Tabs
            items={[
              {
                key: "gate",
                label: t("quality.gate"),
                children: quality ? (
                  <Space direction="vertical" size={10} style={{ width: "100%" }}>
                    {quality.disclaimer ? <Alert type="warning" showIcon message={quality.disclaimer} /> : null}
                    {(() => {
                      const caseEvidence = (quality.raw?.case_evidence ?? {}) as Record<string, unknown>;
                      const finalEvidence = (caseEvidence.final ?? {}) as Record<string, unknown>;
                      const v1 = (finalEvidence.counts ?? {}) as Record<string, number>;
                      const needs = Number(v1.NEEDS_EVIDENCE ?? 0);
                      if (!needs) return null;
                      return (
                        <Alert type="warning" showIcon message={t("quality.evidenceV1Warning")}
                               description={t("quality.evidenceV1Detail", {
                                 pass: String(v1.PASS ?? 0),
                                 fail: String(v1.FAIL ?? 0),
                                 needs: String(needs),
                               })} />
                      );
                    })()}
                    <Space wrap>
                      <Tooltip title={t("quality.validatorLayersHint")}>
                        <Tag>evidence V1</Tag>
                      </Tooltip>
                      <Tag>counts_v2</Tag>
                    </Space>
                    {(() => {
                      const issueDoc = (quality.raw?.issue_controller ?? {}) as Record<string, unknown>;
                      const issues = (issueDoc.issues ?? []) as Record<string, unknown>[];
                      const open = issues.filter((item) => String(item.status) === "OPEN");
                      if (!open.length) return null;
                      return (
                        <Alert type="warning" showIcon message={t("quality.openIssues", { count: open.length })}
                               description={open.slice(0, 8).map((item) => (
                                 `${String(item.target_id ?? "")} · ${String(item.detail ? (item.detail as Record<string, unknown>).gap_type ?? "" : "")} · ${String(item.route ?? "")}`
                               )).join("\n")} />
                      );
                    })()}

                    {quality.blocking_reasons.length ? (
                      <Table
                        rowKey={(record, index) => `${index}`}
                        size="small"
                        pagination={false}
                        dataSource={quality.blocking_reasons}
                        columns={[
                          { title: "Code", dataIndex: "code", width: 220 },
                          { title: "Severity", dataIndex: "severity", width: 110 },
                          { title: "Source", dataIndex: "source", width: 110 },
                          { title: "Message", key: "message",
                  render: (_v, record) => {
                    const code = String((record as Record<string, unknown>).code ?? "");
                    const key = `quality.gateReason.${code}`;
                    const translated = code ? t(key) : "";
                    if (translated && translated !== key) return translated;
                    return language === "en"
                      ? (code || String((record as Record<string, unknown>).message ?? ""))
                      : String((record as Record<string, unknown>).message ?? "");
                  } },
                        ]}
                      />
                    ) : <Alert type="success" showIcon message={t("quality.noBlocking")} />}
                    <JsonBlock value={quality.raw.final_gate} title="final_pipeline_status.json" />
                  </Space>
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "validator",
                label: `${t("quality.validator")} (${quality?.validator_cases.length ?? 0})`,
                children: quality ? (
                  <Space direction="vertical" size={10} style={{ width: "100%" }}>
                    <Space wrap>
                      <Tag color="blue">counts_v2: {JSON.stringify(quality.counts_v2)}</Tag>
                      <Tag color="geekblue">counts_v1: {JSON.stringify(quality.counts_v1 ?? {})}</Tag>
                      <Tag>evidence_v1: {JSON.stringify(quality.counts_evidence_v1 ?? {})}</Tag>
                      <Tag>initial: {JSON.stringify(quality.counts_initial)}</Tag>
                      <Tag>{quality.counts_v2_count_unit || ""} · {quality.counts_v2_evidence_layer || ""}</Tag>
                    </Space>
                    <Table
                      rowKey={(record, index) => String((record as Record<string, unknown>).case_id ?? index)}
                      size="small"
                      pagination={{ pageSize: 20 }}
                      dataSource={quality.validator_cases}
                      columns={[
                        { title: "Case", dataIndex: "case_id", width: 130 },
                        { title: "Requirement", dataIndex: "requirement_id", width: 120 },
                        { title: "Status", dataIndex: "status", width: 110 },
                        { title: "Status v2", dataIndex: "status_v2", width: 120 },
                        { title: "Score", dataIndex: "score", width: 90 },
                        { title: t("quality.issues"), dataIndex: "issues",
                          render: (value: unknown[]) => (Array.isArray(value) && value.length
                            ? value.map((item) => JSON.stringify(item)).join("；") : "—") },
                      ]}
                    />
                    <JsonBlock value={quality.raw.validator_final} title="final_validation.json" />
                  </Space>
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "reviewer",
                label: t("quality.reviewer"),
                children: quality ? (
                  quality.reviewer.available ? (
                    <Space direction="vertical" size={10} style={{ width: "100%" }}>
                      <Space wrap>
                        <Tag>counts: {JSON.stringify(quality.reviewer.counts)}</Tag>
                      </Space>
                      {quality.reviewer.summary ? <Paragraph>{quality.reviewer.summary}</Paragraph> : null}
                      {Array.isArray(quality.reviewer.issues) && quality.reviewer.issues.length ? (
                        <JsonBlock value={quality.reviewer.issues} title={t("quality.issues")} />
                      ) : null}
                      <JsonBlock value={quality.raw.reviewer} title="reviewer_semantics.json" />
                    </Space>
                  ) : <Empty description={t("quality.noData")} />
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "coverage",
                label: t("quality.coverage"),
                children: quality ? (
                  <Space direction="vertical" size={10} style={{ width: "100%" }}>
                    <Descriptions size="small" bordered column={2}
                      items={[
                        { key: "total", label: t("quality.coverageTotal"), children: String(quality.coverage.total_formal_acs ?? "—") },
                        { key: "covered", label: t("quality.coverageCandidate"), children: String(quality.coverage.candidate_covered ?? "—") },
                        { key: "uncovered", label: t("quality.coverageUncovered"), children: String(quality.coverage.candidate_uncovered ?? "—") },
                        { key: "status", label: t("quality.coverageStatus"), children: String(quality.coverage.candidate_coverage_status ?? "—") },
                      ]}
                    />
                    <Table rowKey="key" size="small" pagination={{ pageSize: 20 }}
                           dataSource={coverageItems}
                           columns={[
                             { title: "Requirement", dataIndex: "requirement_id" },
                             { title: "Formal AC", dataIndex: "total", width: 120 },
                             { title: "Covered", dataIndex: "covered", width: 120 },
                             { title: "Status", dataIndex: "status", width: 200 },
                           ]} />
                    <JsonBlock value={quality.raw.coverage} title="final_ac_coverage.json" />
                  </Space>
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "evidence",
                label: t("quality.evidence"),
                children: quality ? (
                  quality.evidence.available ? (
                    <Space direction="vertical" size={10} style={{ width: "100%" }}>
                      <Tag>counts: {JSON.stringify(quality.evidence.counts)}</Tag>
                      <JsonBlock value={quality.raw.evidence_registry} title="formal_evidence_registry.json" />
                      {quality.raw.case_evidence ? (
                        <JsonBlock value={quality.raw.case_evidence} title="case_evidence.json" maxHeight={280} />
                      ) : null}
                    </Space>
                  ) : <Empty description={t("quality.noData")} />
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "repair",
                label: `${t("quality.repair")} (${quality?.repair.records.length ?? 0})`,
                children: quality ? (
                  quality.repair.available ? (
                    <Space direction="vertical" size={10} style={{ width: "100%" }}>
                      <Space wrap>
                        <Tag color="blue">max rounds: 3</Tag>
                        {(quality.repair.rounds ?? []).map((round) => (
                          <Tag key={round.round} color="geekblue">
                            Round {round.round}: {round.status} · batches {round.batch_count} · max {round.batch_size_config}
                          </Tag>
                        ))}
                        {Object.entries(quality.repair.classification?.counts ?? {}).map(([key, value]) => (
                          <Tag key={key} color={key === "PASS" ? "green" : key === "FALSE" ? "red" : "orange"}>
                            {key}: {value}
                          </Tag>
                        ))}
                      </Space>
                      {(quality.repair.rounds ?? []).length ? (
                        <Table
                          rowKey="round"
                          size="small"
                          pagination={false}
                          dataSource={quality.repair.rounds ?? []}
                          columns={[
                            { title: "Round", dataIndex: "round", width: 80 },
                            { title: "Status", dataIndex: "status", width: 150 },
                            { title: "Batches", dataIndex: "batch_count", width: 90 },
                            { title: "Batch size", dataIndex: "batch_size_config", width: 100 },
                            { title: "Authorized cases", dataIndex: "authorized_case_ids",
                              render: (value: string[]) => (value ?? []).join(", ") || "—" },
                            { title: "Repair results", key: "repairs",
                              render: (_v, record) => (record.repairs ?? []).map((item) => {
                                const row = item as Record<string, unknown>;
                                return `${row.case_id ?? "?"}:${row.status ?? "?"}`;
                              }).join("  ") || "—" },
                          ]}
                        />
                      ) : null}
                      {(quality.repair.classification?.cases ?? []).length ? (
                        <Table
                          rowKey="case_id"
                          size="small"
                          pagination={{ pageSize: 20 }}
                          dataSource={quality.repair.classification?.cases ?? []}
                          columns={[
                            { title: "Case", dataIndex: "case_id", width: 120 },
                            { title: "Requirement", dataIndex: "requirement_id", width: 110 },
                            { title: "Classification", dataIndex: "classification", width: 130,
                              render: (value: string) => (
                                <Tag color={value === "PASS" ? "green" : value === "FALSE" ? "red" : "orange"}>
                                  {value}
                                </Tag>
                              ) },
                            { title: "Reason", dataIndex: "classification_reason" },
                            { title: "Rounds", key: "rounds", width: 210,
                              render: (_v, record) => (record.rounds ?? []).map((row) => (
                                `R${row.round}:${row.status}${row.validator_passed === false ? "/VF" : ""}`
                              )).join("  ") },
                            { title: "Final version", dataIndex: "final_case_version", width: 160,
                              render: (value: string) => (value ? value.slice(0, 12) : "—") },
                            { title: "Rollback", key: "rollback", width: 100,
                              render: (_v, record) => (
                                record.final_version && record.final_version !== record.locked_version
                                  && record.classification === "NEED_HUMAN" ? <Tag color="orange">LEGAL</Tag> : "—"
                              ) },
                          ]}
                        />
                      ) : null}
                      <JsonBlock value={quality.raw.repair} title="repair_history.json" />
                    </Space>
                  ) : <Empty description={t("quality.noData")} />
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "gaps",
                label: t("quality.gaps"),
                children: quality ? (
                  <Space direction="vertical" size={10} style={{ width: "100%" }}>
                    <Tag>counts: {JSON.stringify(quality.gaps.counts)}</Tag>
                    <JsonBlock value={quality.raw.gaps_v2} title="requirement_gaps_v2.json" />
                    {quality.raw.gaps_preflight ? (
                      <JsonBlock value={quality.raw.gaps_preflight} title="requirement_gaps_preflight.json" maxHeight={260} />
                    ) : null}
                  </Space>
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "human",
                label: t("quality.humanReviewRecord"),
                children: quality ? (
                  quality.human_review.available ? (
                    <JsonBlock value={quality.human_review.data} title="human_evidence_review.json" />
                  ) : <Empty description={t("quality.noData")} />
                ) : <Text>{t("common.loading")}</Text>,
              },
              {
                key: "human-review",
                label: t("quality.humanCandidates"),
                children: (
                  <QualityHumanReview runId={runId}
                                     editable={app.editingRun?.run_id === runId} />
                ),
              },
              {
                key: "artifacts",
                label: t("quality.artifacts"),
                children: quality ? (
                  <Table
                    rowKey="key"
                    size="small"
                    pagination={false}
                    dataSource={Object.entries(quality.artifacts).map(([key, value]) => ({
                      key, ...value,
                    }))}
                    columns={[
                      { title: "Artifact", dataIndex: "key", width: 190 },
                      { title: "File", dataIndex: "file" },
                      { title: "Size", dataIndex: "size", width: 100,
                        render: (value: number) => humanSize(value) },
                      { title: t("common.status"), dataIndex: "available", width: 110,
                        render: (value: boolean, record) => (
                          <Tag color={value ? "green" : "default"}>
                            {value ? t("quality.artifactAvailable") : t("quality.artifactMissing")}
                            {record.truncated ? " (truncated)" : ""}
                          </Tag>
                        ) },
                      { title: t("common.download"), key: "download", width: 90,
                        render: (_v, record) => record.available ? (
                          <Button size="small" href={downloadUrl(
                            `/api/runs/${runId}/quality/artifact/${record.key}/download`)}>
                            {t("common.download")}
                          </Button>
                        ) : "—" },
                    ]}
                  />
                ) : <Text>{t("common.loading")}</Text>,
              },

            ]}
          />
        </SectionCard>
      ) : null}
    </div>
  );
}
