import { useQuery } from "@tanstack/react-query";
import {
  Alert, Button, Col, Descriptions, Divider, Row, Segmented, Select, Space, Switch, Tag, Typography,
} from "antd";
import { CheckCircleOutlined, CloseCircleOutlined, ReloadOutlined } from "@ant-design/icons";
import { api, errorMessage } from "../api/client";
import type { HealthResponse } from "../api/types";
import { useI18n } from "../i18n";
import { useApp } from "../state/AppContext";
import { SectionCard } from "../components/SectionCard";
import { JsonBlock } from "../components/JsonBlock";

const { Text, Link } = Typography;

export function Settings() {
  const { t, pick, language } = useI18n();
  const app = useApp();
  const config = app.config;
  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => api.get<HealthResponse>("/api/config/health", signal),
    staleTime: 15_000,
    refetchInterval: 30_000,
  });

  const models = config?.models ?? [];
  const modelOption = models.find((item) => item.id === app.preferences.model);
  const promptOptions = modelOption?.prompt_versions ?? [];

  return (
    <div>
      <p className="uat-page-desc">{t("settings.desc")}</p>
      <Row gutter={[16, 16]}>
        <Col xs={24} xl={12}>
          <SectionCard title={t("settings.language")} subtitle={t("settings.languageHint")}>
            <Segmented
              value={language}
              options={[{ label: "中文", value: "zh" }, { label: "English", value: "en" }]}
              onChange={(value) => app.setLanguage(value as "zh" | "en")}
            />
            <Divider />
            <Alert type="info" showIcon message={t("settings.languageHint")} />
          </SectionCard>

          <SectionCard title={t("settings.defaults")}>
            <Row gutter={12}>
              <Col span={12}>
                <Text strong>{t("header.backend")}</Text>
                <Select
                  style={{ width: "100%", marginTop: 6 }}
                  value={app.preferences.backend}
                  options={(config?.backends ?? []).map((item) => ({
                    value: item.id, label: language === "en" ? item.label_en : item.label_zh,
                  }))}
                  onChange={(value) => app.setPreferences({
                    backend: value as "codebuddy_cli" | "direct_api",
                    ...(value === "codebuddy_cli" ? { bank_v1: false, react: false } : {}),
                  })}
                />
              </Col>
              <Col span={12}>
                <Text strong>{t("header.model")}</Text>
                <Select
                  style={{ width: "100%", marginTop: 6 }}
                  value={app.preferences.model}
                  options={models.map((item) => ({ value: item.id, label: pick(item.label, item.id) }))}
                  onChange={(value) => app.setPreferences({ model: value })}
                />
              </Col>
              <Col span={12} style={{ marginTop: 12 }}>
                <Text strong>{t("workbench.prompt")}</Text>
                <Select
                  style={{ width: "100%", marginTop: 6 }}
                  value={app.preferences.prompt_version}
                  options={promptOptions.map((item) => ({
                    value: item.id, label: pick(item.label, item.id),
                  }))}
                  onChange={(value) => app.setPreferences({ prompt_version: value })}
                />
              </Col>
              <Col span={12} style={{ marginTop: 12 }}>
                <Text strong>{t("settings.experiments")}</Text>
                <Space direction="vertical" size={6} style={{ marginTop: 6, width: "100%" }}>
                  <Space size={8}>
                    <Switch size="small" disabled={app.preferences.backend !== "direct_api"}
                            checked={app.preferences.bank_v1}
                            onChange={(value) => app.setPreferences({
                              bank_v1: value, ...(value ? {} : { react: false }),
                            })} />
                    <Text>BANK_V1</Text>
                  </Space>
                  <Space size={8}>
                    <Switch size="small" disabled={app.preferences.backend !== "direct_api" || !app.preferences.bank_v1}
                            checked={app.preferences.react}
                            onChange={(value) => app.setPreferences({ react: value })} />
                    <Text>BANK_V1 ReAct</Text>
                  </Space>
                  <Space size={8}>
                    <Switch size="small" checked={app.preferences.issue_agent}
                            onChange={(value) => app.setPreferences({ issue_agent: value })} />
                    <Text>Global Issue Controller</Text>
                  </Space>
                </Space>
              </Col>
            </Row>
            <Alert style={{ marginTop: 12 }} type="info" showIcon message={t("workbench.directApiOnly")} />
          </SectionCard>

          <SectionCard title={t("settings.apiKeys")} subtitle={t("settings.keyNotice")}>
            <Space direction="vertical" size={6} style={{ width: "100%" }}>
              {Object.entries(config?.secrets ?? {}).map(([name, configured]) => (
                <Space key={name} size={8}>
                  {configured
                    ? <CheckCircleOutlined style={{ color: "#1f8a52" }} />
                    : <CloseCircleOutlined style={{ color: "#bb3b32" }} />}
                  <Text className="uat-mono">{name.toUpperCase()}</Text>
                  <Tag color={configured ? "green" : "default"}>
                    {configured ? t("settings.configured") : t("settings.notConfigured")}
                  </Tag>
                </Space>
              ))}
              <Text type="secondary" style={{ fontSize: 12 }}>{t("settings.keyNotice")}</Text>
            </Space>
          </SectionCard>

          <SectionCard title={t("settings.permissions")}>
            <Space direction="vertical" size={6}>
              <Text>· {t("settings.localOnly")}</Text>
              <Text>· {t("settings.workspaceIsolation")}</Text>
              <Text>· {t("settings.runDeletion")}</Text>
              <Text>· {t("settings.keyNotice")}</Text>
            </Space>
          </SectionCard>
        </Col>

        <Col xs={24} xl={12}>
          <SectionCard
            title={t("settings.health")}
            extra={<Button icon={<ReloadOutlined />} onClick={() => healthQuery.refetch()}>
              {t("common.refresh")}
            </Button>}
          >
            {healthQuery.error ? (
              <Alert type="error" showIcon message={t("error.apiOffline")}
                     description={errorMessage(healthQuery.error)} />
            ) : (
              <Descriptions size="small" bordered column={1}
                items={Object.entries(healthQuery.data?.checks ?? {}).map(([key, value]) => ({
                  key, label: key,
                  children: typeof value === "boolean"
                    ? (value ? <Tag color="green">OK</Tag> : <Tag color="red">MISSING</Tag>)
                    : String(value),
                }))}
              />
            )}
            <Divider />
            <Descriptions size="small" column={1}
              items={[
                { key: "root", label: "Project root", children: <span className="uat-mono">{healthQuery.data?.project_root ?? "—"}</span> },
                { key: "frontend", label: t("settings.frontendBuilt"),
                  children: config?.project.frontend_built ? t("settings.built") : t("settings.notBuilt") },
                { key: "streamlit", label: "Streamlit app.py",
                  children: config?.project.streamlit_app_exists ? "present" : "missing" },
              ]}
            />
          </SectionCard>

          <SectionCard title={t("settings.demo")} subtitle={t("settings.demoDesc")}>
            <Alert type="warning" showIcon message={t("workbench.demoTitle")}
                   description={language === "en" ? config?.demonstration.note_en : config?.demonstration.note_zh} />
          </SectionCard>

          <SectionCard title={t("settings.help")} subtitle={t("settings.helpDesc")}>
            <Space direction="vertical" size={6}
                   style={{ width: "100%", whiteSpace: "normal", overflowWrap: "anywhere" }}>
              <Text>· {t("settings.helpWorkbench")}</Text>
              <Text>· {t("settings.helpTasks")}</Text>
              <Text>· {t("settings.helpHistory")}</Text>
              <Text>· {t("settings.helpCases")}</Text>
              <Text>· {t("settings.helpAssistant")}</Text>
              <Text>· {t("settings.helpQuality")}</Text>
              <Text>· {t("settings.helpMonitoring")}</Text>
              <Text>· {t("settings.helpScoring")}</Text>
              <Text>· {t("settings.helpComparison")}</Text>
              <Text>· {t("settings.helpSettings")}</Text>
            </Space>
            <Divider />
            <Space direction="vertical" size={4}>
              <Text strong>{t("settings.streamlit")}</Text>
              <Text type="secondary">{t("settings.streamlitDesc")}</Text>
              <Link href="http://127.0.0.1:8501" target="_blank" rel="noreferrer">
                http://127.0.0.1:8501
              </Link>
              <Text strong style={{ marginTop: 8 }}>{t("settings.timing")}</Text>
              <Text type="secondary">{t("settings.timingDesc")}</Text>
            </Space>
          </SectionCard>

          <SectionCard title={t("settings.version")}>
            <Descriptions size="small" column={1}
              items={[
                { key: "app", label: "App", children: `${config?.app.name ?? "Bank AI UAT"} ${config?.app.version ?? "V2"}` },
                { key: "mode", label: "Mode", children: config?.app.mode ?? "local" },
                { key: "api", label: "API docs", children: <Link href="/api/docs" target="_blank">/api/docs</Link> },
                { key: "features", label: "Features",
                  children: Object.entries(config?.features ?? {}).map(([key, value]) => (
                    <Tag key={key} color={value ? "green" : "default"}>{key}: {value ? "on" : "off"}</Tag>
                  )) },
              ]}
            />
            <Alert style={{ marginTop: 12 }} type="info" showIcon message={t("settings.aboutBody")} />
          </SectionCard>

          {config ? (
            <SectionCard title="Raw configuration" size="small">
              <JsonBlock value={config} maxHeight={260} />
            </SectionCard>
          ) : null}
        </Col>
      </Row>
    </div>
  );
}
