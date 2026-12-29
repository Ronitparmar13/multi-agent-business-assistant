import type { AgentResult, ChatCallResult, ChatMessageRequest } from "../types/chat";

export class ChatApiError extends Error {
  readonly status: number;
  readonly requestId: string | null;

  constructor(message: string, status: number, requestId: string | null = null) {
    super(message);
    this.name = "ChatApiError";
    this.status = status;
    this.requestId = requestId;
  }
}

export interface ChatClientOptions {
  baseUrl?: string;
  getAccessToken: () => string | null;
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

export function createChatApiClient(options: ChatClientOptions) {
  const baseUrl = normalizeBaseUrl(options.baseUrl);
  const fetchImpl = options.fetchImpl ?? fetch;

  return {
    async sendMessage(
      payload: ChatMessageRequest,
      signal?: AbortSignal
    ): Promise<ChatCallResult> {
      const token = options.getAccessToken()?.trim();
      if (!token) {
        throw new ChatApiError("Authentication required. Please enter a bearer token.", 401);
      }
      const started = performance.now();
      const response = await fetchImpl(`${baseUrl}/api/v1/chat/messages`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
        credentials: "omit",
        signal,
      });
      const durationMs = Math.max(0, Math.round(performance.now() - started));
      const data = await parseJsonSafe(response);
      const requestId =
        response.headers.get("X-Request-ID") ??
        (typeof data?.request_id === "string" ? data.request_id : null);

      if (!response.ok) {
        const detail =
          typeof data?.detail === "string"
            ? data.detail
            : `Chat request failed with status ${response.status}.`;
        throw new ChatApiError(detail, response.status, requestId);
      }
      if (!data) {
        throw new ChatApiError("Received empty response from chat endpoint.", response.status, requestId);
      }

      return {
        result: data as unknown as AgentResult,
        requestId,
        durationMs,
      };
    },
  };
}

export type ChatApiClient = ReturnType<typeof createChatApiClient>;
