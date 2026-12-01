import { StrictMode, useMemo } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App as AntApp, ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import enGB from "antd/locale/en_GB";
import App from "./App";
import { AppProvider, useApp } from "./state/AppContext";
import { I18nProvider } from "./i18n";
import { theme } from "./theme";
import "./styles.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 0,
      refetchOnWindowFocus: false,
      staleTime: 15_000,
      gcTime: 5 * 60_000,
    },
    mutations: { retry: 0 },
  },
});

function Shell() {
  const app = useApp();
  const locale = useMemo(() => (app.language === "en" ? enGB : zhCN), [app.language]);
  return (
    <I18nProvider language={app.language}>
      <ConfigProvider theme={theme} locale={locale}>
        <AntApp>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </AntApp>
      </ConfigProvider>
    </I18nProvider>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <AppProvider>
        <Shell />
      </AppProvider>
    </QueryClientProvider>
  </StrictMode>,
);
