import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import {
  Alert, App as AntApp, Button, Col, Input, InputNumber, Row, Space, Table, Typography, Upload,
} from "antd";
import { DeleteOutlined, PlusOutlined, UploadOutlined } from "@ant-design/icons";
import { api, errorMessage } from "../api/client";
import type { ScoringUpload } from "../api/types";
import { useI18n } from "../i18n";
import { JsonBlock } from "./JsonBlock";

const { Text } = Typography;

type Kind = "evaluation_results" | "uat" | "usage" | "timing" | "plan" | "metadata";

interface GroupState {
  label: string;
  evaluation_results?: ScoringUpload;
  uat?: ScoringUpload;
  usage?: ScoringUpload;
  timing?: ScoringUpload;
  plan?: ScoringUpload;
  metadata?: ScoringUpload;
}

const emptyGroup = (label: string): GroupState => ({ label });

export function QualityScoringUploads() {
  const { t, language } = useI18n();
  const { message } = AntApp.useApp();
  const [groups, setGroups] = useState<GroupState[]>([
    emptyGroup("Model A"), emptyGroup("Model B"),
  ]);
  const [requirementCount, setRequirementCount] = useState(20);
  const [uploading, setUploading] = useState("");

  const compare = useMutation({
    mutationFn: () => api.post<{
      outcomes: { label: string; score: Record<string, unknown> }[];
      fairness?: { comparable: boolean; warning_zh: string; warning_en: string };
    }>(
      "/api/scoring/compare-uploads",
      {
        requirement_count: requirementCount,
        groups: groups.map((group) => ({
          label: group.label.trim() || "Model",
          evaluation_upload: group.evaluation_results?.upload_id,
          uat_upload: group.uat?.upload_id,
          usage_upload: group.usage?.upload_id,
          timing_upload: group.timing?.upload_id,
          plan_upload: group.plan?.upload_id,
          metadata_upload: group.metadata?.upload_id,
        })),
      }),
    onError: (error) => message.error(errorMessage(error)),
  });

  const updateGroup = (index: number, patch: Partial<GroupState>) => {
    setGroups((current) => current.map((group, itemIndex) =>
      itemIndex === index ? { ...group, ...patch } : group));
  };

  const upload = async (index: number, kind: Kind | "metadata", file: File) => {
    setUploading(`${index}_${kind}`);
    try {
      const result = await api.uploadScoring<ScoringUpload>(kind, file);
      updateGroup(index, { [kind]: result });
      message.success(`${result.name} OK`);
    } catch (error) {
      message.error(errorMessage(error));
    } finally {
      setUploading("");
    }
  };

  const canCompare = groups.length >= 2 && groups.every(
    (group) => group.evaluation_results && group.uat);

  const renderGroup = (group: GroupState, index: number) => {
    const names = [t("quality.groupA"), t("quality.groupB"), t("quality.groupC")];
    return (
      <Space direction="vertical" size={8} style={{ width: "100%" }}>
        <Space wrap>
          <Text strong>{names[index] ?? `Model ${index + 1}`}</Text>
          {index === 2 ? (
            <Button size="small" danger icon={<DeleteOutlined />}
                    onClick={() => setGroups((current) => current.slice(0, 2))}>
              {t("quality.removeThirdGroup")}
            </Button>
          ) : null}
        </Space>
        <Input size="small" value={group.label}
               placeholder={t("quality.displayName")}
               onChange={(event) => updateGroup(index, { label: event.target.value })} />
        <Space wrap>
          <Upload showUploadList={false} accept=".json"
                  beforeUpload={(file) => { void upload(index, "evaluation_results", file as File); return false; }}>
            <Button size="small" icon={<UploadOutlined />}
                    loading={uploading === `${index}_evaluation_results`}>
              {t("quality.evaluationFile")}
            </Button>
          </Upload>
          <Upload showUploadList={false} accept=".xlsx,.json"
                  beforeUpload={(file) => { void upload(index, "uat", file as File); return false; }}>
            <Button size="small" icon={<UploadOutlined />}
                    loading={uploading === `${index}_uat`}>{t("quality.uatFile")}</Button>
          </Upload>
        </Space>
        <Space wrap>
          {(["usage", "timing", "plan"] as const).map((kind) => (
            <Upload key={kind} showUploadList={false}
                    accept={kind === "plan" ? ".json" : ".jsonl"}
                    beforeUpload={(file) => { void upload(index, kind, file as File); return false; }}>
              <Button size="small" loading={uploading === `${index}_${kind}`}>
                {group[kind]?.name ?? kind}
              </Button>
            </Upload>
          ))}
          <Upload showUploadList={false} accept=".json"
                  beforeUpload={(file) => { void upload(index, "metadata", file as File); return false; }}>
            <Button size="small" loading={uploading === `${index}_metadata`}>
              {group.metadata?.name ?? "evaluation metadata"}
            </Button>
          </Upload>
        </Space>
        <Text type="secondary" style={{ fontSize: 11, wordBreak: "break-all" }}>
          {t("quality.evaluationFile")}: {group.evaluation_results?.name ?? "—"} ·
          {" "}{t("quality.uatFile")}: {group.uat?.name ?? "—"}
        </Text>
      </Space>
    );
  };

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Alert type="info" showIcon message={t("quality.scoringUploads")}
             description={t("quality.scoringNote")} />
      <Row gutter={[16, 16]}>
        {groups.map((group, index) => (
          <Col key={index} xs={24} lg={groups.length === 3 ? 8 : 12}>
            {renderGroup(group, index)}
          </Col>
        ))}
      </Row>
      <Space wrap>
        {groups.length === 2 ? (
          <Button icon={<PlusOutlined />}
                  onClick={() => setGroups((current) => [...current, emptyGroup("Model C")])}>
            {t("quality.addThirdGroup")}
          </Button>
        ) : null}
        <Text style={{ fontSize: 12 }}>{t("quality.requirementCount")}</Text>
        <InputNumber min={1} max={10000} value={requirementCount}
                     onChange={(value) => setRequirementCount(Number(value ?? 20))} />
        <Button type="primary" disabled={!canCompare}
                loading={compare.isPending} onClick={() => compare.mutate()}>
          {t("quality.compareUploads")}
        </Button>
      </Space>
      {compare.data?.fairness && !compare.data.fairness.comparable ? (
        <Alert type="warning" showIcon
               message={language === "en" ? compare.data.fairness.warning_en
                 : compare.data.fairness.warning_zh} />
      ) : null}
      {compare.data ? (
        <Table
          rowKey="label"
          size="small"
          pagination={false}
          dataSource={compare.data.outcomes}
          columns={[
            { title: "Model", dataIndex: "label", width: 220 },
            { title: t("quality.finalScore"), key: "final",
              render: (_v, record) => String((record.score as Record<string, unknown>).final_score ?? "—") },
            { title: "Scored weight", key: "weight",
              render: (_v, record) => String((record.score as Record<string, unknown>).scored_weight ?? "—") },
            { title: "Cases", key: "cases",
              render: (_v, record) => String((record.score as Record<string, unknown>).case_count ?? "—") },
            { title: t("common.details"), key: "details",
              render: (_v, record) => (
                <details><summary style={{ cursor: "pointer", color: "#1c4e8f" }}>JSON</summary>
                  <JsonBlock value={record.score} maxHeight={260} />
                </details>
              ) },
          ]}
        />
      ) : null}
      <Text type="secondary" style={{ fontSize: 11 }}>{t("quality.modelCallsZero")}</Text>
    </Space>
  );
}
