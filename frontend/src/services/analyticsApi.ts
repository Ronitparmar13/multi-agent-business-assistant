import type {
  AnalyticsPrincipalInfo,
  AnalyticsQueryRequest,
  AnalyticsQueryResponse,
  DatasetDeleteResponse,
  DatasetDetail,
  DatasetListResponse,
  DatasetPreview,
  DatasetProfileResponse,
  OperationsMetricsResponse,
  QueryHistoryDetail,
  QueryHistoryListResponse,
} from "../types/analytics";

export class AnalyticsApiError extends Error {
  readonly status: number;
  readonly requestId: string | null;

  constructor(message: string, status: number, requestId: string | null = null) {
    super(message);
    this.name = "AnalyticsApiError";
    this.status = status;
    this.requestId = requestId;
  }
}

export interface AnalyticsClientOptions {
  baseUrl?: string;
  getAccessToken: () => string | null;
  isCookieSession?: () => boolean;
  fetchImpl?: typeof fetch;
}

export interface ListDatasetsParams {
  search?: string;
  limit?: number;
  offset?: number;
}

function normalizeBaseUrl(baseUrl: string | undefined): string {
  return (baseUrl ?? "").replace(/\/+$/, "");
}

async function parseJsonSafe(response: Response): Promise<Record<string, unknown> | null> {
  const text = await response.text();
  if (!text) {
    return null;
  }
  try {
    const parsed: unknown = JSON.parse(text);
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

export function createAnalyticsApiClient(options: AnalyticsClientOptions) {
  const baseUrl = normalizeBaseUrl(options.baseUrl);
  const fetchImpl = options.fetchImpl ?? fetch;

  function requireToken(): string | null {
    const token = options.getAccessToken()?.trim() ?? null;
    if (!token && !options.isCookieSession?.()) {
      throw new AnalyticsApiError("Authentication required. Please enter a bearer token.", 401);
    }
    return token;
  }

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const token = requireToken();
    const headers = new Headers(init.headers);
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (init.body !== undefined && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }

    const response = await fetchImpl(`${baseUrl}${path}`, {
      ...init,
      headers,
      credentials: options.isCookieSession?.() ? "include" : "omit",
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
      throw new AnalyticsApiError(detail, response.status, requestId);
    }

    if (data === null) {
      throw new AnalyticsApiError("Received empty response from server.", response.status, requestId);
    }

    return data as unknown as T;
  }

  return {
    getPrincipal(): Promise<AnalyticsPrincipalInfo> {
      return request<AnalyticsPrincipalInfo>("/api/v1/analytics/me");
    },

    getOperationsMetrics(): Promise<OperationsMetricsResponse> {
      return request<OperationsMetricsResponse>("/api/v1/analytics/operations-metrics");
    },

    listDatasets(params: ListDatasetsParams = {}): Promise<DatasetListResponse> {
      const qs = new URLSearchParams();
      if (params.search?.trim()) qs.set("search", params.search.trim());
      if (params.limit !== undefined) qs.set("limit", String(params.limit));
      if (params.offset !== undefined) qs.set("offset", String(params.offset));
      const suffix = qs.toString() ? `?${qs.toString()}` : "";
      return request<DatasetListResponse>(`/api/v1/analytics/datasets${suffix}`);
    },

    uploadDataset(
      file: File,
      optionsArg: { sheetName?: string; onProgress?: (percent: number) => void } = {}
    ): Promise<DatasetDetail> {
      const token = requireToken();
      const formData = new FormData();
      formData.append("file", file);
      if (optionsArg.sheetName?.trim()) {
        formData.append("sheet_name", optionsArg.sheetName.trim());
      }

      // Use XMLHttpRequest when available in browser for real upload progress events.
      if (typeof XMLHttpRequest !== "undefined") {
        return new Promise<DatasetDetail>((resolve, reject) => {
          const xhr = new XMLHttpRequest();
          xhr.open("POST", `${baseUrl}/api/v1/analytics/datasets`);
          xhr.withCredentials = Boolean(options.isCookieSession?.());
          if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);

          xhr.upload.addEventListener("progress", (event) => {
            if (event.lengthComputable && optionsArg.onProgress) {
              const pct = Math.min(100, Math.round((event.loaded / event.total) * 100));
              optionsArg.onProgress(pct);
            }
          });

          xhr.addEventListener("load", () => {
            const requestId = xhr.getResponseHeader("X-Request-ID");
            let parsed: Record<string, unknown> | null = null;
            try {
              const raw: unknown = JSON.parse(xhr.responseText || "{}");
              if (raw && typeof raw === "object") {
                parsed = raw as Record<string, unknown>;
              }
            } catch {
              parsed = null;
            }
            if (xhr.status >= 200 && xhr.status < 300 && parsed) {
              optionsArg.onProgress?.(100);
              resolve(parsed as unknown as DatasetDetail);
            } else {
              const detail =
                typeof parsed?.detail === "string"
                  ? parsed.detail
                  : `Upload failed with status ${xhr.status}.`;
              reject(new AnalyticsApiError(detail, xhr.status, requestId));
            }
          });

          xhr.addEventListener("error", () => {
            reject(new AnalyticsApiError("Network error during dataset upload.", 0));
          });

          xhr.send(formData);
        });
      }

      return request<DatasetDetail>("/api/v1/analytics/datasets", {
        method: "POST",
        body: formData,
      });
    },

    getDataset(datasetId: string, sheetName?: string): Promise<DatasetDetail> {
      const qs = new URLSearchParams({ include_preview: "true", preview_rows: "25" });
      if (sheetName?.trim()) qs.set("sheet_name", sheetName.trim());
      return request<DatasetDetail>(
        `/api/v1/analytics/datasets/${encodeURIComponent(datasetId)}?${qs.toString()}`
      );
    },

    getProfile(datasetId: string, sheetName?: string): Promise<DatasetProfileResponse> {
      const qs = sheetName?.trim() ? `?sheet_name=${encodeURIComponent(sheetName.trim())}` : "";
      return request<DatasetProfileResponse>(
        `/api/v1/analytics/datasets/${encodeURIComponent(datasetId)}/profile${qs}`
      );
    },

    getPreview(
      datasetId: string,
      params: { offset?: number; limit?: number; sheetName?: string } = {}
    ): Promise<DatasetPreview> {
      const qs = new URLSearchParams();
      if (params.offset !== undefined) qs.set("offset", String(params.offset));
      if (params.limit !== undefined) qs.set("limit", String(params.limit));
      if (params.sheetName?.trim()) qs.set("sheet_name", params.sheetName.trim());
      const suffix = qs.toString() ? `?${qs.toString()}` : "";
      return request<DatasetPreview>(
        `/api/v1/analytics/datasets/${encodeURIComponent(datasetId)}/preview${suffix}`
      );
    },

    deleteDataset(datasetId: string): Promise<DatasetDeleteResponse> {
      return request<DatasetDeleteResponse>(
        `/api/v1/analytics/datasets/${encodeURIComponent(datasetId)}`,
        { method: "DELETE" }
      );
    },

    runQuery(
      datasetId: string,
      payload: AnalyticsQueryRequest
    ): Promise<AnalyticsQueryResponse> {
      return request<AnalyticsQueryResponse>(
        `/api/v1/analytics/datasets/${encodeURIComponent(datasetId)}/queries`,
        {
          method: "POST",
          body: JSON.stringify(payload),
        }
      );
    },

    listQueries(
      datasetId: string,
      params: { limit?: number; offset?: number } = {}
    ): Promise<QueryHistoryListResponse> {
      const qs = new URLSearchParams();
      if (params.limit !== undefined) qs.set("limit", String(params.limit));
      if (params.offset !== undefined) qs.set("offset", String(params.offset));
      const suffix = qs.toString() ? `?${qs.toString()}` : "";
      return request<QueryHistoryListResponse>(
        `/api/v1/analytics/datasets/${encodeURIComponent(datasetId)}/queries${suffix}`
      );
    },

    getQueryDetail(datasetId: string, queryId: string): Promise<QueryHistoryDetail> {
      return request<QueryHistoryDetail>(
        `/api/v1/analytics/datasets/${encodeURIComponent(datasetId)}/queries/${encodeURIComponent(queryId)}`
      );
    },

    async exportQueryCsv(datasetId: string, queryId: string): Promise<{ filename: string; blob: Blob }> {
      const token = requireToken();
      const headers = new Headers();
      if (token) headers.set("Authorization", `Bearer ${token}`);
      const response = await fetchImpl(
        `${baseUrl}/api/v1/analytics/datasets/${encodeURIComponent(datasetId)}/queries/${encodeURIComponent(queryId)}/export`,
        {
          method: "GET",
          headers,
          credentials: options.isCookieSession?.() ? "include" : "omit",
        }
      );
      if (!response.ok) {
        const data = await parseJsonSafe(response);
        const detail =
          typeof data?.detail === "string" ? data.detail : `Export failed (${response.status}).`;
        throw new AnalyticsApiError(detail, response.status, response.headers.get("X-Request-ID"));
      }
      const disposition = response.headers.get("Content-Disposition") ?? "";
      const match = /filename="([^"]+)"/.exec(disposition);
      const filename = match ? match[1] : `analytics_result_${queryId.slice(0, 8)}.csv`;
      return { filename, blob: await response.blob() };
    },
  };
}

export type AnalyticsApiClient = ReturnType<typeof createAnalyticsApiClient>;
