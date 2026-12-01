import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, errorMessage } from "../api/client";
import type {
  ConfigResponse, Language, WorkspaceInfo, WorkspacesResponse,
} from "../api/types";

const LANGUAGE_KEY = "uat_v2_language";

interface AppState {
  config?: ConfigResponse;
  workspaces?: WorkspacesResponse;
  configError?: string;
  loading: boolean;
  language: Language;
  setLanguage: (language: Language) => void;
  preferences: WorkspacesResponse["preferences"];
  setPreferences: (patch: Partial<WorkspacesResponse["preferences"]>) => void;
  viewingRun: WorkspaceInfo | null;
  editingRun: WorkspaceInfo | null;
  activeJob: WorkspacesResponse["active_job"];
  switchWorkspace: (runId: string, mode: "preview" | "edit") => Promise<void>;
  clearWorkspace: () => Promise<void>;
  refresh: () => void;
  selectedCase: { runId: string; caseId: string; requirementId: string } | null;
  setSelectedCase: (value: AppState["selectedCase"]) => void;
  notify: (message: string, kind?: "success" | "error" | "info" | "warning") => void;
  notification: { message: string; kind: string; at: number } | null;
}

const initial: AppState = {
  loading: true,
  language: "zh",
  setLanguage: () => undefined,
  preferences: { backend: "codebuddy_cli", model: "hy4-preview", prompt_version: "H2", bank_v1: false, react: false, issue_agent: false },
  setPreferences: () => undefined,
  viewingRun: null,
  editingRun: null,
  activeJob: null,
  switchWorkspace: async () => undefined,
  clearWorkspace: async () => undefined,
  refresh: () => undefined,
  selectedCase: null,
  setSelectedCase: () => undefined,
  notify: () => undefined,
  notification: null,
};

const AppContext = createContext<AppState>(initial);

function readLanguage(): Language | "" {
  try {
    const stored = window.localStorage.getItem(LANGUAGE_KEY);
    return stored === "en" || stored === "zh" ? stored : "";
  } catch {
    return "";
  }
}

export function AppProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [language, setLanguageState] = useState<Language | "">(readLanguage);
  const [selectedCase, setSelectedCase] = useState<AppState["selectedCase"]>(null);
  const [notification, setNotification] = useState<AppState["notification"]>(null);

  const configQuery = useQuery({
    queryKey: ["config"],
    queryFn: ({ signal }) => api.get<ConfigResponse>("/api/config", signal),
    staleTime: 5 * 60_000,
    retry: 1,
  });

  const workspacesQuery = useQuery({
    queryKey: ["workspaces"],
    queryFn: ({ signal }) => api.get<WorkspacesResponse>("/api/workspaces", signal),
    refetchInterval: 10_000,
    refetchIntervalInBackground: false,
    staleTime: 3_000,
    retry: 1,
  });

  useEffect(() => {
    // Only initialise from the saved session when this browser has no local
    // choice yet; a language switch must render immediately and never wait
    // for a server round-trip.
    if (!workspacesQuery.data) return;
    setLanguageState((current) => current || workspacesQuery.data.language);
  }, [workspacesQuery.data]);

  const preferenceMutation = useMutation({
    mutationFn: (patch: Partial<WorkspacesResponse["preferences"]> & { language?: Language }) =>
      api.patch<{ ok: boolean }>("/api/workspaces/preferences", patch),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["workspaces"] }),
  });

  const switchMutation = useMutation({
    mutationFn: ({ runId, mode }: { runId: string; mode: "preview" | "edit" }) =>
      api.post<{ ok: boolean }>("/api/workspaces/switch", { run_id: runId, mode }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["workspaces"] });
      queryClient.invalidateQueries({ queryKey: ["cases"] });
      queryClient.invalidateQueries({ queryKey: ["chat"] });
    },
  });

  const setLanguage = useCallback((next: Language) => {
    setLanguageState(next);
    try {
      window.localStorage.setItem(LANGUAGE_KEY, next);
    } catch {
      /* storage is optional */
    }
    preferenceMutation.mutate({ language: next });
  }, [preferenceMutation]);

  const setPreferences = useCallback((patch: Partial<WorkspacesResponse["preferences"]>) => {
    preferenceMutation.mutate(patch);
  }, [preferenceMutation]);

  const notify = useCallback((message: string, kind: "success" | "error" | "info" | "warning" = "info") => {
    setNotification({ message, kind, at: Date.now() });
  }, []);

  const switchWorkspace = useCallback(async (runId: string, mode: "preview" | "edit") => {
    await switchMutation.mutateAsync({ runId, mode });
  }, [switchMutation]);

  const clearWorkspace = useCallback(async () => {
    await api.del("/api/workspaces");
    queryClient.invalidateQueries({ queryKey: ["workspaces"] });
  }, [queryClient]);

  const value = useMemo<AppState>(() => {
    const workspaces = workspacesQuery.data;
    return {
      config: configQuery.data,
      workspaces,
      configError: configQuery.error ? errorMessage(configQuery.error) : undefined,
      loading: configQuery.isLoading || workspacesQuery.isLoading,
      language: language || "zh",
      setLanguage,
      preferences: workspaces?.preferences ?? initial.preferences,
      setPreferences,
      viewingRun: workspaces?.viewing ?? null,
      editingRun: workspaces?.editing ?? null,
      activeJob: workspaces?.active_job ?? null,
      switchWorkspace,
      clearWorkspace,
      refresh: () => {
        configQuery.refetch();
        workspacesQuery.refetch();
      },
      selectedCase,
      setSelectedCase,
      notify,
      notification,
    };
  }, [configQuery.data, configQuery.error, configQuery.isLoading, workspacesQuery.data,
      workspacesQuery.isLoading, language, setLanguage, setPreferences, switchWorkspace,
      clearWorkspace, selectedCase, notify, notification]);

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppState {
  return useContext(AppContext);
}
