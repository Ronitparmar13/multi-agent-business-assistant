import type { ChatThread } from "../features/chat/chatHistory";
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
  isCookieSession?: () => boolean;
  fetchImpl?: typeof fetch;
}

export interface ChatStreamStatus {
  stage: string;
  message: string;
  selected_agent?: string;
  confidence?: number;
  handoff_required?: boolean;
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

  function buildHeaders(): Headers {
    const token = options.getAccessToken()?.trim();
    if (!token && !options.isCookieSession?.()) {
      throw new ChatApiError("Authentication required. Please sign in.", 401);
    }
    const headers = new Headers({ "Content-Type": "application/json" });
    if (token) headers.set("Authorization", `Bearer ${token}`);
    return headers;
  }

  return {
    async sendMessage(
      payload: ChatMessageRequest,
      signal?: AbortSignal
    ): Promise<ChatCallResult> {
      const headers = buildHeaders();
      const started = performance.now();
      const response = await fetchImpl(`${baseUrl}/api/v1/chat/messages`, {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
        credentials: "include",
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

    async streamMessage(
      payload: ChatMessageRequest,
      onStatus: (status: ChatStreamStatus) => void,
      signal?: AbortSignal
    ): Promise<ChatCallResult> {
      const headers = buildHeaders();
      const started = performance.now();
      const response = await fetchImpl(`${baseUrl}/api/v1/chat/stream`, {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
        credentials: "include",
        signal,
      });
      const requestId = response.headers.get("X-Request-ID");
      if (!response.ok) {
        const data = await parseJsonSafe(response);
        const detail =
          typeof data?.detail === "string"
            ? data.detail
            : `Chat stream failed with status ${response.status}.`;
        throw new ChatApiError(detail, response.status, requestId);
      }
      if (!response.body) {
        return this.sendMessage(payload, signal);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalResult: AgentResult | null = null;
      let finalRequestId = requestId;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split("\n\n");
        buffer = chunks.pop() ?? "";
        for (const chunk of chunks) {
          let eventName = "message";
          let dataRaw = "";
          for (const line of chunk.split("\n")) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            if (line.startsWith("data:")) dataRaw += line.slice(5).trim();
          }
          if (!dataRaw) continue;
          const parsed = JSON.parse(dataRaw) as Record<string, unknown>;
          if (eventName === "status") {
            onStatus(parsed as unknown as ChatStreamStatus);
          } else if (eventName === "agent_result" || eventName === "handoff") {
            finalResult = parsed.result as AgentResult;
            if (typeof parsed.request_id === "string") finalRequestId = parsed.request_id;
          } else if (eventName === "error") {
            throw new ChatApiError(
              typeof parsed.detail === "string" ? parsed.detail : "Chat stream error.",
              503,
              finalRequestId
            );
          }
        }
      }

      if (!finalResult) {
        throw new ChatApiError("Chat stream ended without a result.", 502, finalRequestId);
      }
      return {
        result: finalResult,
        requestId: finalRequestId,
        durationMs: Math.max(0, Math.round(performance.now() - started)),
      };
    },

    async listThreads(): Promise<ChatThread[]> {
      const headers = buildHeaders();
      const response = await fetchImpl(`${baseUrl}/api/v1/chat/threads`, {
        method: "GET",
        headers,
        credentials: "include",
      });
      const data = await parseJsonSafe(response);
      if (!response.ok) {
        const detail =
          typeof data?.detail === "string"
            ? data.detail
            : `Failed to load chat history (${response.status}).`;
        throw new ChatApiError(detail, response.status);
      }
      const items = Array.isArray(data?.items) ? data.items : [];
      return items as unknown as ChatThread[];
    },

    async saveThread(thread: ChatThread): Promise<ChatThread | null> {
      const headers = buildHeaders();
      const response = await fetchImpl(
        `${baseUrl}/api/v1/chat/threads/${encodeURIComponent(thread.id)}`,
        {
          method: "PUT",
          headers,
          body: JSON.stringify({
            title: thread.title,
            dataset_id: thread.datasetId || null,
            last_agent: thread.lastAgent ?? null,
            is_greeting: Boolean(thread.isGreeting),
            is_general_chat: Boolean(thread.isGeneralChat),
            handoff_required: Boolean(thread.handoffRequired),
            updated_at_ms: Math.max(0, Math.round(thread.updatedAt)),
            entries: thread.entries.slice(-100),
          }),
          credentials: "include",
        }
      );
      if (!response.ok) {
        return null;
      }
      const data = await parseJsonSafe(response);
      return (data as unknown as ChatThread) ?? null;
    },

    async deleteThread(threadId: string): Promise<void> {
      const headers = buildHeaders();
      const response = await fetchImpl(
        `${baseUrl}/api/v1/chat/threads/${encodeURIComponent(threadId)}`,
        {
          method: "DELETE",
          headers,
          credentials: "include",
        }
      );
      if (!response.ok && response.status !== 204 && response.status !== 404) {
        throw new ChatApiError(`Failed to delete chat session (${response.status}).`, response.status);
      }
    },
  };
}

export type ChatApiClient = ReturnType<typeof createChatApiClient>;
