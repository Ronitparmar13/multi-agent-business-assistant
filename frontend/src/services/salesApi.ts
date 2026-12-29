import type {
  CreateLeadPayload,
  DeliveryStatusResponse,
  EditFollowUpDraftPayload,
  FollowUpDraft,
  FollowUpDraftActionResponse,
  FollowUpDraftListResponse,
  FollowUpSendResponse,
  GenerateFollowUpDraftPayload,
  LeadListResponse,
  LeadProcessResponse,
  LeadRecord,
  LeadStatus,
  PrincipalInfo,
  UpdateLeadPayload,
} from "../types/sales";

export class SalesApiError extends Error {
  readonly status: number;
  readonly requestId: string | null;

  constructor(message: string, status: number, requestId: string | null = null) {
    super(message);
    this.name = "SalesApiError";
    this.status = status;
    this.requestId = requestId;
  }
}

export interface SalesClientOptions {
  baseUrl?: string;
  getAccessToken: () => string | null;
  isCookieSession?: () => boolean;
  fetchImpl?: typeof fetch;
}

export interface ListLeadsParams {
  status?: LeadStatus | "";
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
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

export function createSalesApiClient(options: SalesClientOptions) {
  const baseUrl = normalizeBaseUrl(options.baseUrl);
  const fetchImpl = options.fetchImpl ?? fetch;

  async function request<T>(
    path: string,
    init: RequestInit = {},
    acceptedErrorStatuses: number[] = []
  ): Promise<T> {
    const token = options.getAccessToken()?.trim();
    if (!token && !options.isCookieSession?.()) {
      throw new SalesApiError("Authentication required. Please enter a bearer token.", 401);
    }

    const headers = new Headers(init.headers);
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (init.body !== undefined && !headers.has("Content-Type")) {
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

    if (!response.ok && !acceptedErrorStatuses.includes(response.status)) {
      const detail =
        typeof data?.detail === "string"
          ? data.detail
          : `Request failed with status ${response.status}.`;
      throw new SalesApiError(detail, response.status, requestId);
    }

    if (data === null) {
      throw new SalesApiError("Received empty response from server.", response.status, requestId);
    }

    return data as unknown as T;
  }

  return {
    getPrincipal(): Promise<PrincipalInfo> {
      return request<PrincipalInfo>("/api/v1/sales/me");
    },

    listLeads(params: ListLeadsParams = {}): Promise<LeadListResponse> {
      const query = new URLSearchParams();
      if (params.status) query.set("status", params.status);
      if (params.search?.trim()) query.set("search", params.search.trim());
      if (params.limit !== undefined) query.set("limit", String(params.limit));
      if (params.offset !== undefined) query.set("offset", String(params.offset));
      const suffix = query.toString() ? `?${query.toString()}` : "";
      return request<LeadListResponse>(`/api/v1/sales/leads${suffix}`);
    },

    getLead(leadId: string): Promise<LeadRecord> {
      return request<LeadRecord>(`/api/v1/sales/leads/${encodeURIComponent(leadId)}`);
    },

    createLead(payload: CreateLeadPayload): Promise<LeadProcessResponse> {
      return request<LeadProcessResponse>(
        "/api/v1/sales/leads",
        {
          method: "POST",
          body: JSON.stringify(payload),
        },
        [422]
      );
    },

    updateLead(leadId: string, payload: UpdateLeadPayload): Promise<LeadRecord> {
      return request<LeadRecord>(`/api/v1/sales/leads/${encodeURIComponent(leadId)}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
    },

    listLeadDrafts(leadId: string): Promise<FollowUpDraftListResponse> {
      return request<FollowUpDraftListResponse>(
        `/api/v1/sales/leads/${encodeURIComponent(leadId)}/follow-up-drafts`
      );
    },

    generateDraft(
      leadId: string,
      payload: GenerateFollowUpDraftPayload = {}
    ): Promise<FollowUpDraftActionResponse> {
      return request<FollowUpDraftActionResponse>(
        `/api/v1/sales/leads/${encodeURIComponent(leadId)}/follow-up-drafts`,
        {
          method: "POST",
          body: JSON.stringify(payload),
        }
      );
    },

    getDraft(draftId: string): Promise<FollowUpDraft> {
      return request<FollowUpDraft>(`/api/v1/sales/follow-up-drafts/${encodeURIComponent(draftId)}`);
    },

    getDeliveryStatus(draftId: string): Promise<DeliveryStatusResponse> {
      return request<DeliveryStatusResponse>(
        `/api/v1/sales/follow-up-drafts/${encodeURIComponent(draftId)}/delivery-status`
      );
    },

    editDraft(
      draftId: string,
      payload: EditFollowUpDraftPayload
    ): Promise<FollowUpDraftActionResponse> {
      return request<FollowUpDraftActionResponse>(
        `/api/v1/sales/follow-up-drafts/${encodeURIComponent(draftId)}`,
        {
          method: "PATCH",
          body: JSON.stringify(payload),
        }
      );
    },

    submitDraft(draftId: string): Promise<FollowUpDraftActionResponse> {
      return request<FollowUpDraftActionResponse>(
        `/api/v1/sales/follow-up-drafts/${encodeURIComponent(draftId)}/submit`,
        { method: "POST" }
      );
    },

    approveDraft(draftId: string): Promise<FollowUpDraftActionResponse> {
      return request<FollowUpDraftActionResponse>(
        `/api/v1/sales/follow-up-drafts/${encodeURIComponent(draftId)}/approve`,
        { method: "POST" }
      );
    },

    rejectDraft(draftId: string, reason?: string): Promise<FollowUpDraftActionResponse> {
      return request<FollowUpDraftActionResponse>(
        `/api/v1/sales/follow-up-drafts/${encodeURIComponent(draftId)}/reject`,
        {
          method: "POST",
          body: JSON.stringify({ reason: reason?.trim() || undefined }),
        }
      );
    },

    cancelDraft(draftId: string, reason?: string): Promise<FollowUpDraftActionResponse> {
      return request<FollowUpDraftActionResponse>(
        `/api/v1/sales/follow-up-drafts/${encodeURIComponent(draftId)}/cancel`,
        {
          method: "POST",
          body: JSON.stringify({ reason: reason?.trim() || undefined }),
        }
      );
    },

    sendDraft(draftId: string, idempotencyKey?: string): Promise<FollowUpSendResponse> {
      return request<FollowUpSendResponse>(
        `/api/v1/sales/follow-up-drafts/${encodeURIComponent(draftId)}/send`,
        {
          method: "POST",
          body: JSON.stringify({ idempotency_key: idempotencyKey?.trim() || undefined }),
        },
        [502]
      );
    },
  };
}

export type SalesApiClient = ReturnType<typeof createSalesApiClient>;
