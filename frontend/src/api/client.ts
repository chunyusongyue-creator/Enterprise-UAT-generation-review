export interface ApiErrorPayload {
  code: string;
  message: string;
  detail?: unknown;
}

export class ApiError extends Error {
  code: string;
  status: number;
  detail?: unknown;

  constructor(status: number, code: string, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

const CLIENT_KEY = "uat_v2_client_id";
let cachedClientId = "";

export function clientId(): string {
  if (cachedClientId) return cachedClientId;
  try {
    const existing = window.localStorage.getItem(CLIENT_KEY);
    if (existing && /^[A-Za-z0-9_-]{1,64}$/.test(existing)) {
      cachedClientId = existing;
      return existing;
    }
    const generated = `web_${(crypto.randomUUID?.() ?? Math.random().toString(16).slice(2)).replace(/-/g, "")}`;
    window.localStorage.setItem(CLIENT_KEY, generated);
    cachedClientId = generated;
    return generated;
  } catch {
    cachedClientId = "default";
    return cachedClientId;
  }
}

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

async function request<T>(path: string, init: RequestInit = {}, signal?: AbortSignal): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-UAT-Client", clientId());
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, { ...init, headers, signal });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError(0, "NETWORK_ERROR", "无法连接本地服务，请确认 FastAPI 已启动。", String(error));
  }
  const text = await response.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
  }
  if (!response.ok) {
    const payload = parsed as { error?: ApiErrorPayload } | null;
    const error = payload?.error;
    throw new ApiError(response.status, error?.code ?? "HTTP_ERROR",
      error?.message ?? `请求失败（HTTP ${response.status}）`, error?.detail);
  }
  return parsed as T;
}

function jsonBody(body: unknown): RequestInit {
  return { method: "POST", body: JSON.stringify(body) };
}

export const api = {
  get<T>(path: string, signal?: AbortSignal) {
    return request<T>(path, { method: "GET" }, signal);
  },
  post<T>(path: string, body: unknown = {}, signal?: AbortSignal) {
    return request<T>(path, jsonBody(body), signal);
  },
  patch<T>(path: string, body: unknown = {}, signal?: AbortSignal) {
    return request<T>(path, { method: "PATCH", body: JSON.stringify(body) }, signal);
  },
  del<T>(path: string, body?: unknown, signal?: AbortSignal) {
    return request<T>(path,
      body === undefined ? { method: "DELETE" } : { method: "DELETE", body: JSON.stringify(body) },
      signal);
  },
  upload<T>(path: string, file: File, signal?: AbortSignal) {
    const form = new FormData();
    form.append("file", file);
    return request<T>(path, { method: "POST", body: form }, signal);
  },
  uploadScoring<T>(kind: string, file: File, signal?: AbortSignal) {
    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file);
    return request<T>("/api/scoring/uploads", { method: "POST", body: form }, signal);
  },
};

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return `${error.message}${error.code ? ` [${error.code}]` : ""}`;
  }
  if (error instanceof Error) return error.message;
  return String(error);
}

export function queryString(params: Record<string, string | number | boolean | undefined>): string {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === "" || value === null) return;
    search.set(key, String(value));
  });
  const text = search.toString();
  return text ? `?${text}` : "";
}

export function downloadUrl(path: string): string {
  return `${BASE}${path}`;
}

export function humanSize(bytes: number): string {
  if (!bytes) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}
