import { Fragment, useEffect, useMemo, useState } from "react";
import { Link, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  App as AntApp, Badge, Button, Divider, Layout, Menu, Segmented, Select, Space, Tag,
  Tooltip, Typography,
} from "antd";
import {
  AppstoreOutlined, AuditOutlined, BankOutlined, CalculatorOutlined, DiffOutlined,
  ExperimentOutlined, HistoryOutlined, LockOutlined, MenuFoldOutlined, MenuUnfoldOutlined,
  MessageOutlined, MonitorOutlined, SettingOutlined, StopOutlined, ThunderboltOutlined,
  UnlockOutlined,
} from "@ant-design/icons";
import { useI18n } from "../i18n";
import { useApp } from "../state/AppContext";
import { StatusTag } from "./StatusTag";
import { api, errorMessage } from "../api/client";
import type { SystemStatus } from "../api/types";

const { Header, Sider, Content } = Layout;
const { Text } = Typography;

const NAV_GROUPS = [
  {
    labelKey: "nav.groupWorkspace",
    items: [
      { key: "/workbench", icon: <ExperimentOutlined />, labelKey: "nav.workbench" },
      { key: "/tasks", icon: <ThunderboltOutlined />, labelKey: "nav.tasks" },
      { key: "/history", icon: <HistoryOutlined />, labelKey: "nav.history" },
      { key: "/cases", icon: <AppstoreOutlined />, labelKey: "nav.cases" },
      { key: "/assistant", icon: <MessageOutlined />, labelKey: "nav.assistant" },
    ],
  },
  {
    labelKey: "nav.groupGovernance",
    items: [
      { key: "/quality", icon: <AuditOutlined />, labelKey: "nav.quality" },
      { key: "/monitor", icon: <MonitorOutlined />, labelKey: "nav.monitor" },
      { key: "/settings", icon: <SettingOutlined />, labelKey: "nav.settings" },
    ],
  },
  {
    labelKey: "nav.groupComparison",
    items: [
      { key: "/scoring", icon: <CalculatorOutlined />, labelKey: "nav.caseScoring" },
      { key: "/comparison", icon: <DiffOutlined />, labelKey: "nav.modelComparison" },
    ],
  },
];

const TITLES: Record<string, string> = {
  "/workbench": "workbench.title",
  "/tasks": "tasks.title",
  "/history": "history.title",
  "/cases": "cases.title",
  "/assistant": "assistant.title",
  "/quality": "quality.title",
  "/monitor": "monitor.title",
  "/settings": "settings.title",
  "/scoring": "nav.caseScoring",
  "/comparison": "nav.modelComparison",
};

export function AppLayout() {
  const { t, language } = useI18n();
  const app = useApp();
  const location = useLocation();
  const navigate = useNavigate();
  const [collapsed, setCollapsed] = useState(false);
  const { message, modal } = AntApp.useApp();
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!app.notification) return;
    const method = app.notification.kind === "error" ? message.error
      : app.notification.kind === "success" ? message.success
        : app.notification.kind === "warning" ? message.warning : message.info;
    method(app.notification.message);
  }, [app.notification, message]);

  const selectedKey = useMemo(() => {
    const match = NAV_GROUPS.flatMap((group) => group.items)
      .find((item) => location.pathname.startsWith(item.key));
    return match?.key ?? "/workbench";
  }, [location.pathname]);

  const run = app.editingRun ?? app.viewingRun;
  const backendLabel = app.preferences.backend === "direct_api" ? "Direct API" : "CodeBuddy";
  const taskStatus = app.activeJob?.status;

  const systemQuery = useQuery({
    queryKey: ["system-status"],
    queryFn: ({ signal }) => api.get<SystemStatus>("/api/system/status", signal),
    refetchInterval: 5000,
    staleTime: 3000,
    retry: 0,
  });
  const system = systemQuery.data;
  const blocked = Boolean(system?.control.models_blocked);
  const refreshControl = () => {
    queryClient.invalidateQueries({ queryKey: ["system-status"] });
    queryClient.invalidateQueries({ queryKey: ["workspaces"] });
    queryClient.invalidateQueries({ queryKey: ["tasks"] });
  };
  const stopAllMutation = useMutation({
    mutationFn: () => api.post<{ stopping: string[]; paused: string[]; graceful?: boolean }>(
      "/api/system/stop-all", { reason: "operator stop from header" }),
    onSuccess: (result) => {
      message.warning(t("header.stopAllResult", {
        stopping: result.stopping?.length ?? 0,
        paused: result.paused?.length ?? 0,
      }));
      refreshControl();
    },
    onError: (error) => message.error(errorMessage(error)),
  });
  const blockMutation = useMutation({
    mutationFn: (block: boolean) => block
      ? api.post("/api/system/block-models", { reason: "operator block from header" })
      : api.post("/api/system/allow-models"),
    onSuccess: () => { refreshControl(); message.success(blocked ? t("header.allowModels") : t("header.blockModels")); },
    onError: (error) => message.error(errorMessage(error)),
  });
  const limitMutation = useMutation({
    mutationFn: (value: number) => api.patch("/api/system/limits", { concurrency_limit: value }),
    onSuccess: () => refreshControl(),
    onError: (error) => message.error(errorMessage(error)),
  });

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sider
        width={224}
        collapsedWidth={64}
        collapsible
        collapsed={collapsed}
        trigger={null}
        breakpoint="lg"
        onBreakpoint={(broken) => setCollapsed(broken)}
        style={{ position: "sticky", top: 0, height: "100vh", overflow: "auto" }}
      >
        <div style={{ padding: collapsed ? "16px 12px" : "18px 18px", display: "flex",
                      alignItems: "center", gap: 10, borderBottom: "1px solid #173a66" }}>
          <BankOutlined style={{ color: "#8fb8f0", fontSize: 22 }} />
          {!collapsed && (
            <div>
              <div style={{ color: "#fff", fontWeight: 700, fontSize: 14, lineHeight: "18px" }}>
                {t("app.title")}
              </div>
              <div style={{ color: "#8fa6c6", fontSize: 11 }}>{t("app.subtitle")}</div>
            </div>
          )}
        </div>
        {NAV_GROUPS.map((group) => (
          <Fragment key={group.labelKey}>
            {!collapsed && (
              <div style={{ color: "#7f97b7", fontSize: 10, letterSpacing: 1,
                            padding: "14px 20px 4px" }}>
                {t(group.labelKey).toUpperCase()}
              </div>
            )}
            <Menu
              theme="dark"
              mode="inline"
              selectedKeys={[selectedKey]}
              items={group.items.map((item) => ({
                key: item.key, icon: item.icon, label: t(item.labelKey),
              }))}
              onClick={({ key }) => navigate(key)}
              style={{ borderInlineEnd: "none", paddingTop: collapsed ? 4 : 0 }}
            />
          </Fragment>
        ))}
        {!collapsed && (
          <div style={{ padding: 16, color: "#6f88a8", fontSize: 11, lineHeight: 1.6 }}>
            <Divider style={{ borderColor: "#1c3a60", margin: "8px 0 12px" }} />
            {t("app.localOnly")}
          </div>
        )}
      </Sider>

      <Layout>
        <Header
          style={{
            paddingInline: 16, display: "flex", alignItems: "center", gap: 12,
            borderBottom: "1px solid #e3e9f2", position: "sticky", top: 0, zIndex: 20,
            flexWrap: "wrap", height: "auto", minHeight: 56,
          }}
        >
          <Button
            type="text"
            aria-label={t("header.collapse")}
            icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => setCollapsed((value) => !value)}
          />
          <Link to={selectedKey} style={{ color: "#16324f", fontWeight: 600, fontSize: 15 }}>
            {t(TITLES[selectedKey] ?? "app.title")}
          </Link>
          <div style={{ flex: 1 }} />
          <Space size={[10, 6]} wrap>
            <Tooltip title={t("header.workspace")}>
              <Tag icon={<BankOutlined />} color={run ? "blue" : "default"} style={{ marginInlineEnd: 0 }}>
                {run ? `${run.run_id}${app.editingRun ? " · EDIT" : ""}` : t("header.noWorkspace")}
              </Tag>
            </Tooltip>
            <Tag style={{ marginInlineEnd: 0 }}>
              {t("header.backend")}: <b>{backendLabel}</b>
            </Tag>
            <Tag style={{ marginInlineEnd: 0 }}>
              {t("header.model")}: <b>{app.preferences.model}</b> · {app.preferences.prompt_version}
            </Tag>
            <Link to="/tasks">
              <Space size={4}>
                <Badge status={(system?.running_count ?? 0) > 0 ? "processing" : "default"}
                       text={`${t("header.running")} ${system?.running_count ?? 0}`} />
                <Badge status={(system?.queued_count ?? 0) > 0 ? "warning" : "default"}
                       text={`${t("header.queue")} ${system?.queued_count ?? 0}`} />
              </Space>
            </Link>
            <Tooltip title={`${t("header.limit")} (1-2)`}>
              <Select
                size="small"
                style={{ width: 78 }}
                value={system?.concurrency_limit ?? 2}
                options={[{ value: 1, label: "1" }, { value: 2, label: "2" }]}
                onChange={(value) => limitMutation.mutate(Number(value))}
              />
            </Tooltip>
            {blocked ? <Tag color="red">{t("header.modelsBlocked")}</Tag> : null}
            <Tooltip title={blocked ? t("header.allowModels") : t("header.blockModels")}>
              <Button size="small" type={blocked ? "primary" : "default"}
                      icon={blocked ? <UnlockOutlined /> : <LockOutlined />}
                      loading={blockMutation.isPending}
                      onClick={() => blockMutation.mutate(!blocked)} />
            </Tooltip>
            <Tooltip title={t("header.stopAll")}>
              <Button size="small" danger icon={<StopOutlined />}
                      loading={stopAllMutation.isPending}
                      onClick={() => modal.confirm({
                        title: t("header.stopAll"),
                        content: t("header.stopConfirm"),
                        okButtonProps: { danger: true },
                        onOk: () => stopAllMutation.mutateAsync(),
                      })} />
            </Tooltip>
            <Segmented
              size="small"
              value={language}
              options={[{ label: "中文", value: "zh" }, { label: "English", value: "en" }]}
              onChange={(value) => app.setLanguage(value as "zh" | "en")}
            />
          </Space>
        </Header>
        <Content style={{ padding: 20, minHeight: 0 }}>
          <div style={{ maxWidth: 1680, margin: "0 auto" }}>
            {!app.config?.project.ai_main_exists && (
              <div style={{ marginBottom: 12 }}>
                <Tag color="red">ai_main.py missing</Tag>
                <Text type="secondary">{t("error.apiOffline")}</Text>
              </div>
            )}
            <Outlet />
          </div>
        </Content>
      </Layout>
    </Layout>
  );
}
