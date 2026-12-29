import type {
  AgentSpec,
  Profile,
  RunDetail,
  RunEvent,
  SkillRecord,
  SkillSearchResponse,
  TaskDetail,
  TaskSummary,
} from "./types";

const API_PREFIX = "/api/v1";
const TOKEN_KEY = "propagate.access_token";

export function getAccessToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setAccessToken(token: string | null): void {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getAccessToken();
  const response = await fetch(`${API_PREFIX}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `Request failed: ${response.status}`);
  }

  return response.json() as Promise<T>;
}

export const api = {
  bootstrapAdmin: (payload: { username: string; password: string; display_name?: string }) =>
    request<{ access_token: string; token_type: string; expires_at: string; user: Record<string, unknown> }>(
      "/auth/bootstrap",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  login: (payload: { username: string; password: string }) =>
    request<{ access_token: string; token_type: string; expires_at: string; user: Record<string, unknown> }>(
      "/auth/login",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  logout: () => request<{ logged_out: boolean }>("/auth/logout", { method: "POST" }),
  getMe: () =>
    request<{ actor_id: string; username: string; display_name: string; role: string; authenticated: boolean }>(
      "/auth/me",
    ),
  listUsers: () =>
    request<
      Array<{
        id: string;
        username: string;
        display_name: string;
        role: string;
        is_active: boolean;
        created_at: string | null;
      }>
    >("/users"),
  createUser: (payload: {
    username: string;
    password: string;
    display_name?: string;
    role: "admin" | "operator" | "viewer";
  }) => request("/users", { method: "POST", body: JSON.stringify(payload) }),
  updateUser: (
    userId: string,
    payload: { display_name?: string; role?: "admin" | "operator" | "viewer"; is_active?: boolean },
  ) => request(`/users/${userId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  listTasks: () => request<TaskSummary[]>("/tasks"),
  createTask: (payload: Record<string, unknown>) =>
    request<TaskDetail>("/tasks", { method: "POST", body: JSON.stringify(payload) }),
  getTask: (taskId: string) => request<TaskDetail>(`/tasks/${taskId}`),
  getRun: (taskId: string, runId: string) => request<RunDetail>(`/tasks/${taskId}/runs/${runId}`),
  getRunEvents: (taskId: string, runId: string, afterSequence = 0) =>
    request<RunEvent[]>(`/tasks/${taskId}/runs/${runId}/events?after_sequence=${afterSequence}`),
  listAgents: () => request<AgentSpec[]>("/agents"),
  listSkills: (query?: string) =>
    request<SkillRecord[]>(query ? `/skills?q=${encodeURIComponent(query)}` : "/skills"),
  searchSkills: (payload: { query: string; top_k?: number; threshold?: number }) =>
    request<SkillSearchResponse>("/skills/search", { method: "POST", body: JSON.stringify(payload) }),
  deleteSkill: (skillId: string) =>
    request<{ deleted: boolean; skill_id: string }>(`/skills/${skillId}`, { method: "DELETE" }),
  listAuditLogs: (queryString?: string) =>
    request<Array<Record<string, unknown>>>(queryString ? `/audit-logs?${queryString}` : "/audit-logs"),
  getSettings: () => request<Record<string, unknown>>("/settings"),
  updateSetting: (section: string, value: Record<string, unknown>) =>
    request<Record<string, unknown>>(`/settings/${encodeURIComponent(section)}`, {
      method: "PUT",
      body: JSON.stringify({ value }),
    }),
  testHook: (payload: { tool_name: string; command: string; allowed_tools?: string[] }) =>
    request<Record<string, unknown>>("/settings/test-hook", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listProfiles: () => request<Profile[]>("/profiles"),
  createProfile: (payload: Record<string, unknown>) =>
    request<Profile>("/profiles", { method: "POST", body: JSON.stringify(payload) }),
  approveStep: (taskId: string, runId: string, payload: Record<string, unknown>) =>
    request(`/tasks/${taskId}/runs/${runId}/approve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rejectStep: (taskId: string, runId: string, payload: Record<string, unknown>) =>
    request(`/tasks/${taskId}/runs/${runId}/reject`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  reconcileRun: (
    taskId: string,
    runId: string,
    resolution: "mark_completed" | "mark_failed" | "requeue",
  ) =>
    request(`/tasks/${taskId}/runs/${runId}/reconcile`, {
      method: "POST",
      body: JSON.stringify({ resolution }),
    }),
  resumeRun: (taskId: string, runId: string) =>
    request(`/tasks/${taskId}/runs/${runId}/resume`, { method: "POST" }),
};

export function subscribeToRunEvents(
  taskId: string,
  runId: string,
  onMessage: (event: MessageEvent<string>) => void,
) {
  const source = new EventSource(`${API_PREFIX}/tasks/${taskId}/runs/${runId}/stream`);
  source.onmessage = onMessage;
  return () => source.close();
}
