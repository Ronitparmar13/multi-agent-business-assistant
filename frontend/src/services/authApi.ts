export interface AuthProvidersResponse {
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

    async getMe(bearerToken?: string | null): Promise<AuthMeResponse | null> {
      const headers = new Headers();
      if (bearerToken?.trim()) {
        headers.set("Authorization", `Bearer ${bearerToken.trim()}`);
      }
      const resp = await fetchImpl(`${base}/api/v1/auth/me`, {
        headers,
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
        throw new Error(`Unable to switch workspace (${resp.status}).`);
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
