export interface HandoffTicket {
  id: string;
  workspace_id: string;
  conversation_id: string;
  user_id: string;
  selected_agent: string;
  reason: string;
  summary: string;
  query_excerpt: string;
  status: "open" | "in_review" | "resolved" | "dismissed";
  assigned_to: string | null;
  resolution_note: string | null;
  resolved_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface KnowledgeDocItem {
  id: string;
  filename: string;
  file_size_bytes: number;
  page_count: number | null;
  chunk_count: number | null;
  is_bundled: boolean;
  status: string;
  uploaded_by: string;
  created_at: string | null;
}

export interface PlatformClientOptions {
  baseUrl?: string;
  getAccessToken: () => string | null;
  isCookieSession?: () => boolean;
  fetchImpl?: typeof fetch;
}

export function createPlatformApiClient(options: PlatformClientOptions) {
  const base = (options.baseUrl ?? "").replace(/\/+$/, "");
  const fetchImpl = options.fetchImpl ?? fetch;

  async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
    const token = options.getAccessToken()?.trim();
    if (!token && !options.isCookieSession?.()) {
      throw new Error("Authentication required.");
    }
    const headers = new Headers(init.headers);
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const resp = await fetchImpl(`${base}${path}`, {
      ...init,
      headers,
      credentials: "include",
    });
    const text = await resp.text();
    const data = text ? (JSON.parse(text) as Record<string, unknown>) : null;
    if (!resp.ok) {
      throw new Error(
        typeof data?.detail === "string"
          ? data.detail
          : `Request failed with status ${resp.status}.`
      );
    }
    return data as unknown as T;
  }

  return {
    createHandoff(payload: {
      conversation_id: string;
      query: string;
      reason?: string;
      selected_agent?: string;
    }): Promise<HandoffTicket> {
      return req<HandoffTicket>("/api/v1/handoffs", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    },

    listHandoffs(statusFilter?: string): Promise<{ items: HandoffTicket[]; open_count: number }> {
      const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
      return req<{ items: HandoffTicket[]; open_count: number }>(`/api/v1/handoffs${qs}`);
    },

    updateHandoff(
      ticketId: string,
      payload: { status: HandoffTicket["status"]; resolution_note?: string }
    ): Promise<HandoffTicket> {
      return req<HandoffTicket>(`/api/v1/handoffs/${encodeURIComponent(ticketId)}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
    },

    listKbDocuments(): Promise<{ items: KnowledgeDocItem[] }> {
      return req<{ items: KnowledgeDocItem[] }>("/api/v1/admin/kb/documents");
    },

    uploadKbPdf(file: File): Promise<KnowledgeDocItem> {
      const formData = new FormData();
      formData.append("file", file);
      return req<KnowledgeDocItem>("/api/v1/admin/kb/documents", {
        method: "POST",
        body: formData,
      });
    },

    deleteKbDocument(docId: string): Promise<{ deleted: boolean; id: string }> {
      return req<{ deleted: boolean; id: string }>(
        `/api/v1/admin/kb/documents/${encodeURIComponent(docId)}`,
        { method: "DELETE" }
      );
    },
  };
}

export type PlatformApiClient = ReturnType<typeof createPlatformApiClient>;
