import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { type AnalyticsApiClient } from "../../services/analyticsApi";
import { ChatApiError, type ChatApiClient } from "../../services/chatApi";
import type { DatasetSummary } from "../../types/analytics";
import type { AgentResult, RoutingMetadata } from "../../types/chat";

interface ChatWorkspaceProps {
  chatClient: ChatApiClient;
  analyticsClient: AnalyticsApiClient;
  onUnauthorized: () => void;
}

interface ChatEntry {
  id: string;
  role: "user" | "assistant";
  text: string;
  timestamp: string;
  datasetId?: string;
  result?: AgentResult;
  requestId?: string | null;
  durationMs?: number;
  error?: string;
}

const STARTER_PROMPTS: Array<{ label: string; prompt: string }> = [
  {
    label: "Support — Return Policy",
    prompt: "What is NovaTech Electronics' return window and refund policy?",
  },
  {
    label: "Sales — Buying Enquiry",
    prompt:
      "My name is Priya Shah. I work at Acme Retail. My email is priya.shah@acmeretail.example and we want to buy 25 laptops this quarter with a $35,000 budget.",
  },
  {
    label: "Analytics — Monthly Revenue",
    prompt: "Show monthly revenue trends and summarize the key numbers.",
  },
  {
    label: "Router — Clarification",
    prompt: "Hello there!",
  },
];

function extractRouting(result: AgentResult): RoutingMetadata | null {
  const raw = result.metadata?.routing;
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  if (typeof obj.selected_agent !== "string" || typeof obj.confidence !== "number") {
    return null;
  }
  return {
    selected_agent: obj.selected_agent as RoutingMetadata["selected_agent"],
    confidence: obj.confidence,
    handoff_required: Boolean(obj.handoff_required),
    reason: typeof obj.reason === "string" ? obj.reason : null,
  };
}

function makeConversationId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `conv-${Date.now()}-${Math.floor(Math.random() * 10000)}`;
}

export function ChatWorkspace({
  chatClient,
  analyticsClient,
  onUnauthorized,
}: ChatWorkspaceProps) {
  const [conversationId, setConversationId] = useState<string>(makeConversationId);
  const [entries, setEntries] = useState<ChatEntry[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [selectedDatasetId, setSelectedDatasetId] = useState("");
  const [globalError, setGlobalError] = useState<string | null>(null);
  const logEndRef = useRef<HTMLDivElement | null>(null);
  const inputId = useId();
  const datasetSelectId = useId();

  useEffect(() => {
    let active = true;
    analyticsClient
      .listDatasets({ limit: 50 })
      .then((res) => {
        if (active) setDatasets(res.items);
      })
      .catch(() => {
        // Non-blocking: dataset selector stays optional if user lacks analytics read.
      });
    return () => {
      active = false;
    };
  }, [analyticsClient]);

  useEffect(() => {
    logEndRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [entries, sending]);

  async function sendQuery(rawText: string) {
    const query = rawText.trim();
    if (!query || sending) return;
    setGlobalError(null);
    setSending(true);
    const userEntry: ChatEntry = {
      id: `u-${Date.now()}-${Math.random()}`,
      role: "user",
      text: query,
      timestamp: new Date().toLocaleTimeString(),
      datasetId: selectedDatasetId || undefined,
    };
    setEntries((prev) => [...prev, userEntry]);
    setInput("");

    try {
      const response = await chatClient.sendMessage({
        query,
        conversation_id: conversationId,
        dataset_id: selectedDatasetId || undefined,
      });
      setEntries((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}-${Math.random()}`,
          role: "assistant",
          text:
            response.result.answer ||
            response.result.handoff_reason ||
            "Request handed off for clarification.",
          timestamp: new Date().toLocaleTimeString(),
          result: response.result,
          requestId: response.requestId,
          durationMs: response.durationMs,
        },
      ]);
    } catch (err) {
      if (err instanceof ChatApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      const message = err instanceof Error ? err.message : "Unable to send message.";
      setGlobalError(message);
      setEntries((prev) => [
        ...prev,
        {
          id: `e-${Date.now()}-${Math.random()}`,
          role: "assistant",
          text: message,
          timestamp: new Date().toLocaleTimeString(),
          error: message,
          requestId: err instanceof ChatApiError ? err.requestId : null,
        },
      ]);
    } finally {
      setSending(false);
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    void sendQuery(input);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void sendQuery(input);
    }
  }

  function handleReset() {
    setEntries([]);
    setGlobalError(null);
    setConversationId(makeConversationId());
  }

  return (
    <section className="card chat-shell" aria-labelledby="chat-heading">
      <div className="row space-between" style={{ marginBlockEnd: "0.75rem" }}>
        <div>
          <h2 id="chat-heading" style={{ marginBlockEnd: "0.15rem" }}>
            Unified Router &amp; Assistant Chat
          </h2>
          <p className="muted" style={{ margin: 0 }}>
            Routes every message through <span className="mono">POST /api/v1/chat/messages</span>{" "}
            to Support RAG, Sales, Analytics, or safe handoff. History lives in this browser
            session only (no cross-session memory yet).
          </p>
        </div>
        <div className="row">
          <button type="button" className="btn-outline btn-sm" onClick={handleReset} disabled={sending}>
            New conversation
          </button>
        </div>
      </div>

      <div className="chat-toolbar">
        <div className="chat-dataset-picker">
          <label htmlFor={datasetSelectId}>Optional Analytics dataset context</label>
          <select
            id={datasetSelectId}
            value={selectedDatasetId}
            onChange={(event) => setSelectedDatasetId(event.target.value)}
            disabled={sending}
          >
            <option value="">None (Support / Sales / clarification only)</option>
            {datasets.map((ds) => (
              <option key={ds.id} value={ds.id}>
                {ds.original_filename} ({ds.row_count} rows · {ds.file_type.toUpperCase()})
              </option>
            ))}
          </select>
        </div>
        <div className="chip-row" aria-label="Sample prompts">
          {STARTER_PROMPTS.map((item) => (
            <button
              key={item.label}
              type="button"
              className="chip-btn"
              disabled={sending}
              onClick={() => setInput(item.prompt)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {globalError && (
        <div role="alert" className="banner banner-error" style={{ marginBlockEnd: "0.75rem" }}>
          {globalError}
        </div>
      )}

      <div
        className="chat-log"
        role="log"
        aria-live="polite"
        aria-label="Conversation transcript"
      >
        {entries.length === 0 ? (
          <div className="empty-state">
            Ask a Support policy question, share a Sales enquiry, select a dataset for Analytics,
            or test how the Router handles greetings and ambiguous requests.
          </div>
        ) : (
          entries.map((entry) => {
            if (entry.role === "user") {
              return (
                <article key={entry.id} className="chat-bubble chat-user">
                  <div className="chat-meta">
                    <strong>You</strong>
                    <span className="muted">{entry.timestamp}</span>
                    {entry.datasetId && (
                      <span className="badge badge-info">dataset attached</span>
                    )}
                  </div>
                  <p className="chat-text">{entry.text}</p>
                </article>
              );
            }

            const result = entry.result;
            const routing = result ? extractRouting(result) : null;

            return (
              <article
                key={entry.id}
                className={`chat-bubble chat-assistant ${entry.error ? "chat-error" : ""}`}
              >
                <div className="chat-meta">
                  <strong>Assistant</strong>
                  {result && (
                    <span className={`badge agent-badge-${result.selected_agent}`}>
                      {result.selected_agent}
                    </span>
                  )}
                  {result?.handoff_required && (
                    <span className="badge badge-warn">
                      handoff → {result.handoff_to ?? "main_router"}
                    </span>
                  )}
                  {routing && (
                    <span className="muted mono">
                      router {Math.round(routing.confidence * 100)}%
                    </span>
                  )}
                  {result && (
                    <span className="muted mono">
                      specialist {Math.round(result.confidence * 100)}%
                    </span>
                  )}
                  {entry.durationMs !== undefined && (
                    <span className="muted mono">{entry.durationMs} ms</span>
                  )}
                  {entry.requestId && (
                    <span className="muted mono" title="Request ID">
                      id:{entry.requestId.slice(0, 8)}
                    </span>
                  )}
                </div>

                {result?.handoff_required && result.handoff_reason && (
                  <p className="banner banner-warn" style={{ margin: "0.4rem 0" }}>
                    Handoff reason: {result.handoff_reason}
                  </p>
                )}

                <p className="chat-text">{entry.text}</p>

                {result && result.citations.length > 0 && (
                  <details className="provenance-details">
                    <summary>Citations ({result.citations.length})</summary>
                    <ul className="citation-list">
                      {result.citations.map((cit, idx) => (
                        <li key={`${entry.id}-c-${idx}`}>
                          <strong>{cit.source}</strong>
                          {cit.page ? ` · Page ${cit.page}` : ""}
                          {cit.chunk_id ? ` · ${cit.chunk_id}` : ""}
                          {cit.quote && <p className="muted" style={{ margin: "0.2rem 0 0" }}>{cit.quote}</p>}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}

                {result && (
                  <details className="provenance-details">
                    <summary>Routing &amp; structured metadata</summary>
                    <pre className="plan-json">{JSON.stringify(result.metadata, null, 2)}</pre>
                  </details>
                )}
              </article>
            );
          })
        )}
        {sending && (
          <div className="chat-bubble chat-assistant muted">
            Routing message through LangGraph orchestrator...
          </div>
        )}
        <div ref={logEndRef} />
      </div>

      <form onSubmit={handleSubmit} className="chat-composer">
        <label htmlFor={inputId} className="sr-only">
          Message
        </label>
        <textarea
          id={inputId}
          rows={2}
          placeholder="Type a message... (Enter to send, Shift+Enter for new line)"
          value={input}
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={handleKeyDown}
          disabled={sending}
        />
        <button type="submit" className="btn-primary" disabled={sending || !input.trim()}>
          {sending ? "Sending..." : "Send"}
        </button>
      </form>
    </section>
  );
}
