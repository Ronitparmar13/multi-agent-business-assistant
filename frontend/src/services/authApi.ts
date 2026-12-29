export interface AuthProvidersResponse {
  email_password?: {
    enabled: boolean;
  };
  google: {
    enabled: boolean;
    login_url: string | null;
    setup_hint: string | null;
  };
  bearer_jwt: {
    enabled: boolean;
  };
}

export interface WorkspaceSummary {
  id: string;
  name: string;
  is_personal: boolean;
  roles: string[];
}

export interface AuthMeResponse {
  actor_id: string;
  display_name: string;
  avatar_url: string | null;
  workspace_id: string;
  roles: string[];
  auth_source: string;
  expires_at: string;
  workspaces: WorkspaceSummary[];
  can_edit_leads: boolean;
  can_generate_drafts: boolean;
  can_approve_and_send: boolean;
}

export interface AuthSessionResult {
  actor_id: string;
  display_name: string;
  workspace_id: string;
  auth_source: string;
}

async function parseErrorDetail(resp: Response, fallback: string): Promise<string> {
  try {
    const data = (await resp.json()) as Record<string, unknown>;
    if (typeof data?.detail === "string") return data.detail;
    if (Array.isArray(data?.errors) && data.errors.length > 0) {
      const first = data.errors[0] as Record<string, unknown>;
      if (typeof first?.msg === "string") return first.msg;
    }
  } catch {
    // ignore JSON errors
  }
  return fallback;
}

export function createAuthApiClient(baseUrl = "", fetchImpl: typeof fetch = fetch) {
  const base = baseUrl.replace(/\/+$/, "");

  return {
    async getProviders(): Promise<AuthProvidersResponse> {
      const resp = await fetchImpl(`${base}/api/v1/auth/providers`, {
        credentials: "include",
      });
      if (!resp.ok) {
        throw new Error(`Failed to fetch auth providers (${resp.status}).`);
      }
      return (await resp.json()) as AuthProvidersResponse;
    },

    async register(payload: {
      email: string;
      password: string;
      display_name: string;
    }): Promise<AuthSessionResult> {
      const resp = await fetchImpl(`${base}/api/v1/auth/register`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        credentials: "include",
      });
      if (!resp.ok) {
        throw new Error(await parseErrorDetail(resp, "Unable to create account."));
      }
      return (await resp.json()) as AuthSessionResult;
    },

    async login(payload: {
      email: string;
      password: string;
    }): Promise<AuthSessionResult> {
      const resp = await fetchImpl(`${base}/api/v1/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        credentials: "include",
      });
      if (!resp.ok) {
        throw new Error(await parseErrorDetail(resp, "Invalid email or password."));
      }
      return (await resp.json()) as AuthSessionResult;
    },

    async getMe(): Promise<AuthMeResponse | null> {
      const resp = await fetchImpl(`${base}/api/v1/auth/me`, {
        credentials: "include",
      });
      if (resp.status === 401) return null;
      if (!resp.ok) {
        throw new Error(`Session check failed (${resp.status}).`);
      }
      return (await resp.json()) as AuthMeResponse;
    },

    async switchWorkspace(workspaceId: string): Promise<{ workspace_id: string }> {
      const resp = await fetchImpl(`${base}/api/v1/auth/switch-workspace`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workspace_id: workspaceId }),
        credentials: "include",
      });
      if (!resp.ok) {
        throw new Error(await parseErrorDetail(resp, "Unable to switch workspace."));
      }
      return (await resp.json()) as { workspace_id: string };
    },

    async logout(): Promise<void> {
      await fetchImpl(`${base}/api/v1/auth/logout`, {
        method: "POST",
        credentials: "include",
      });
    },
  };
}

export type AuthApiClient = ReturnType<typeof createAuthApiClient>;
