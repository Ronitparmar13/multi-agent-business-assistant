import type {
  AdminPrincipalInfo,
  AdminQAStatusResponse,
  SalesExtractPreviewResponse,
  SecurityChecksResponse,
  SyntheticDatasetsResponse,
} from "../types/adminQa";

export class AdminQaApiError extends Error {
  readonly status: number;
  readonly requestId: string | null;

  constructor(message: string, status: number, requestId: string | null = null) {
    super(message);
    this.name = "AdminQaApiError";
    this.status = status;
    this.requestId = requestId;
  }
}

export interface AdminQaClientOptions {
  baseUrl?: string;
  getAccessToken: () => string | null;
  isCookieSession?: () => boolean;
  fetchImpl?: typeof fetch;
}

function normalizeBaseUrl(baseUrl: string | undefined): string {
  return (baseUrl ?? "").replace(/\/+$/, "");
}

async function parseJsonSafe(response: Response): Promise<Record<string, unknown> | null> {
  const text = await response.text();
  if (!text) return null;
  try {
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

export function createAdminQaApiClient(options: AdminQaClientOptions) {
  const baseUrl = normalizeBaseUrl(options.baseUrl);
  const fetchImpl = options.fetchImpl ?? fetch;

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const token = options.getAccessToken()?.trim();
    if (!token && !options.isCookieSession?.()) {
      throw new AdminQaApiError("Authentication required. Please enter a bearer token.", 401);
    }

    const headers = new Headers(init.headers);
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (init.body !== undefined && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }

    const response = await fetchImpl(`${baseUrl}${path}`, {
      ...init,
      headers,
      credentials: "include",
    });
    const data = await parseJsonSafe(response);
    const requestId =
      response.headers.get("X-Request-ID") ??
      (typeof data?.request_id === "string" ? data.request_id : null);

    if (!response.ok) {
      const detail =
        typeof data?.detail === "string"
          ? data.detail
          : `Request failed with status ${response.status}.`;
      throw new AdminQaApiError(detail, response.status, requestId);
    }
    if (!data) {
      throw new AdminQaApiError("Received empty response from server.", response.status, requestId);
    }
    return data as unknown as T;
  }

  return {
    getPrincipal(): Promise<AdminPrincipalInfo> {
      return request<AdminPrincipalInfo>("/api/v1/admin/qa/principal");
    },

    getStatus(probeLlm = false): Promise<AdminQAStatusResponse> {
      const suffix = probeLlm ? "?probe_llm=true" : "";
      return request<AdminQAStatusResponse>(`/api/v1/admin/qa/status${suffix}`);
    },

    runSecurityChecks(signal?: AbortSignal): Promise<SecurityChecksResponse> {
      return request<SecurityChecksResponse>("/api/v1/admin/qa/security-checks", {
        method: "POST",
        signal,
      });
    },

    previewSalesExtraction(
      query: string,
      signal?: AbortSignal
    ): Promise<SalesExtractPreviewResponse> {
      return request<SalesExtractPreviewResponse>("/api/v1/admin/qa/sales/extract-preview", {
        method: "POST",
        body: JSON.stringify({ query }),
        signal,
      });
    },

    listSyntheticDatasets(): Promise<SyntheticDatasetsResponse> {
      return request<SyntheticDatasetsResponse>("/api/v1/admin/qa/synthetic-datasets");
    },

    async probeUnauthenticatedChat(): Promise<{ status: number; requestId: string | null }> {
      const response = await fetchImpl(`${baseUrl}/api/v1/chat/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: "unauthenticated probe" }),
        credentials: "omit",
      });
      return {
        status: response.status,
        requestId: response.headers.get("X-Request-ID"),
      };
    },

    async probeInvalidJwtChat(): Promise<{ status: number; requestId: string | null }> {
      const response = await fetchImpl(`${baseUrl}/api/v1/chat/messages`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer invalid.token.value",
        },
        body: JSON.stringify({ query: "invalid token probe" }),
        credentials: "omit",
      });
      return {
        status: response.status,
        requestId: response.headers.get("X-Request-ID"),
      };
    },

    async probeHealthReady(): Promise<{ status: number; body: Record<string, unknown> | null }> {
      const response = await fetchImpl(`${baseUrl}/health/ready`, {
        method: "GET",
        credentials: "omit",
      });
      const body = await parseJsonSafe(response);
      return { status: response.status, body };
    },
  };
}

export type AdminQaApiClient = ReturnType<typeof createAdminQaApiClient>;
