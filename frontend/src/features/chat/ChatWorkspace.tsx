import {
  useEffect,
  useId,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import { SafeMarkdown } from "../../components/SafeMarkdown";
import { AnalyticsResultsPanel } from "../analytics/AnalyticsResultsPanel";
import { type AnalyticsApiClient } from "../../services/analyticsApi";
import { ChatApiError, type ChatApiClient } from "../../services/chatApi";
import type { PlatformApiClient } from "../../services/platformApi";
import type {
  AnalyticsQueryResponse,
  ChartSpec,
  DatasetSummary,
  ScalarValue,
} from "../../types/analytics";
import type { AgentResult, RoutingMetadata } from "../../types/chat";

interface ChatWorkspaceProps {
  chatClient: ChatApiClient;
  analyticsClient: AnalyticsApiClient;
  platformClient?: PlatformApiClient;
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

function extractAnalyticsResult(result: AgentResult): AnalyticsQueryResponse | null {
  if (result.selected_agent !== "analytics") return null;
  const raw = result.metadata?.result;
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  if (typeof obj.dataset_id !== "string" || typeof obj.status !== "string") return null;
  return raw as AnalyticsQueryResponse;
}

/**
 * Guarantee a real chart derived strictly from computed sandbox values whenever
 * an analytical query succeeded with tabular or KPI numbers.
 */
function ensureAnalyticsChart(analytics: AnalyticsQueryResponse): AnalyticsQueryResponse {
  if (analytics.chart || analytics.status !== "success") return analytics;

  let fallbackChart: ChartSpec | null = null;
  const table = analytics.table;
  if (table && table.columns.length >= 2 && table.rows.length >= 1) {
    const xCol = table.columns[0];
    const yCol = table.columns.find((col) => {
      if (col === xCol) return false;
      return table.rows.some((row) => typeof row[col] === "number" && Number.isFinite(row[col]));
    });
    if (yCol) {
      const slice = table.rows.slice(0, 30);
      const xVals: ScalarValue[] = slice.map((r) => r[xCol] ?? "");
      const yVals: (number | null)[] = slice.map((r) => {
        const v = r[yCol];
        return typeof v === "number" && Number.isFinite(v) ? v : null;
      });
      if (yVals.some((v) => v !== null)) {
        fallbackChart = {
          chart_type: "bar",
          title: `${yCol.replaceAll("_", " ")} by ${xCol.replaceAll("_", " ")}`,
          x_label: xCol,
          y_label: yCol,
          point_count: slice.length,
          truncated: table.rows.length > 30,
          traces: [
            {
              type: "bar",
              mode: null,
              name: yCol.replaceAll("_", " "),
              x: xVals,
              y: yVals,
              labels: [],
              values: [],
              text: [],
            },
          ],
          layout: {},
        };
      }
    }
  }

  if (!fallbackChart && analytics.kpis.length >= 1) {
    const numericKpis = analytics.kpis.filter(
      (k) => typeof k.value === "number" && Number.isFinite(k.value)
    );
    if (numericKpis.length >= 1) {
      fallbackChart = {
        chart_type: "bar",
        title: "Computed Metrics Overview",
        x_label: "Metric",
        y_label: "Value",
        point_count: numericKpis.length,
        truncated: false,
        traces: [
          {
            type: "bar",
            mode: null,
            name: "Value",
            x: numericKpis.map((k) => k.label),
            y: numericKpis.map((k) => Number(k.value)),
            labels: [],
            values: [],
            text: [],
          },
        ],
        layout: {},
      };
    }
  }

  return fallbackChart ? { ...analytics, chart: fallbackChart } : analytics;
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
  platformClient,
  onUnauthorized,
}: ChatWorkspaceProps) {
  const [conversationId, setConversationId] = useState<string>(makeConversationId);
  const [entries, setEntries] = useState<ChatEntry[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [streamStage, setStreamStage] = useState<string | null>(null);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [selectedDatasetId, setSelectedDatasetId] = useState("");
  const [uploadingFile, setUploadingFile] = useState(false);
  const [globalError, setGlobalError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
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
  }, [entries, sending, streamStage]);

  async function handleInlineDatasetUpload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploadingFile(true);
    setGlobalError(null);
    setNotice(null);
    try {
      const uploaded = await analyticsClient.uploadDataset(file);
      const listRes = await analyticsClient.listDatasets({ limit: 50 });
      setDatasets(listRes.items);
      setSelectedDatasetId(uploaded.id);
      setNotice(`Uploaded & attached "${uploaded.original_filename}" (${uploaded.row_count} rows).`);
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : "Dataset upload failed.");
    } finally {
      setUploadingFile(false);
    }
  }

  async function handleRequestHuman() {
    if (!platformClient || sending) return;
    const lastUserText = [...entries].reverse().find((e) => e.role === "user")?.text;
    setGlobalError(null);
    setNotice(null);
    try {
      const ticket = await platformClient.createHandoff({
        conversation_id: conversationId,
        query: lastUserText || input.trim() || "User requested direct human support.",
        reason: "Customer requested a human agent from Chat.",
      });
      setNotice(`Escalated to human hand-off queue (ticket ID: ${ticket.id.slice(0, 8)}).`);
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : "Unable to request human hand-off.");
    }
  }

  async function sendQuery(rawText: string, overrideDatasetId?: string) {
    const query = rawText.trim();
    if (!query || sending) return;
    const effectiveDatasetId = overrideDatasetId ?? selectedDatasetId;
    setGlobalError(null);
    setNotice(null);
    setSending(true);
    setStreamStage("Classifying intent with Main Router...");
    const userEntry: ChatEntry = {
      id: `u-${Date.now()}-${Math.random()}`,
      role: "user",
      text: query,
      timestamp: new Date().toLocaleTimeString(),
      datasetId: effectiveDatasetId || undefined,
    };
    setEntries((prev) => [...prev, userEntry]);
    setInput("");

    try {
      const response =
        typeof chatClient.streamMessage === "function"
          ? await chatClient.streamMessage(
              {
                query,
                conversation_id: conversationId,
                dataset_id: effectiveDatasetId || undefined,
              },
              (st) => setStreamStage(st.message)
            )
          : await chatClient.sendMessage({
              query,
              conversation_id: conversationId,
              dataset_id: effectiveDatasetId || undefined,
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
      setStreamStage(null);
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
    setNotice(null);
    setConversationId(makeConversationId());
  }

  const lastAssistantAgent = [...entries].reverse().find((e) => e.result)?.result?.selected_agent ?? null;
  const activeNode = sending
    ? streamStage?.toLowerCase().includes("support")
      ? "support"
      : streamStage?.toLowerCase().includes("sales")
        ? "sales"
        : streamStage?.toLowerCase().includes("analytics")
          ? "analytics"
          : streamStage?.toLowerCase().includes("hand-off")
            ? "unknown"
            : "router"
    : lastAssistantAgent;

  return (
    <section className="card chat-shell" aria-labelledby="chat-heading">
      <div className="row space-between" style={{ marginBlockEnd: "0.25rem" }}>
        <div>
          <h2 id="chat-heading" style={{ marginBlockEnd: "0.15rem" }}>
            Unified Router &amp; Assistant Chat
          </h2>
          <p className="muted" style={{ margin: 0 }}>
            Streams live dispatch stages via <span className="mono">POST /api/v1/chat/stream</span>{" "}
            into Support RAG, Sales, Analytics, or the Human Hand-off Queue.
          </p>
        </div>
        <div className="row">
          {platformClient && (
            <button
              type="button"
              className="btn-outline btn-sm"
              onClick={() => void handleRequestHuman()}
              disabled={sending}
            >
              Talk to human
            </button>
          )}
          <button type="button" className="btn-outline btn-sm" onClick={handleReset} disabled={sending}>
            New conversation
          </button>
        </div>
      </div>

      <div className="dispatch-strip" aria-label="Live specialist dispatch state">
        <span
          className={`dispatch-node ${
            activeNode === "router" || sending ? "dispatch-node-active-router" : ""
          } ${sending && activeNode === "router" ? "dispatch-pulse" : ""}`}
        >
          Router
        </span>
        <span className="dispatch-arrow">→</span>
        <span className={`dispatch-node ${activeNode === "support" ? "dispatch-node-active-support" : ""}`}>
          <span className="spoke-dot dot-support" />
          Support
        </span>
        <span className={`dispatch-node ${activeNode === "sales" ? "dispatch-node-active-sales" : ""}`}>
          <span className="spoke-dot dot-sales" />
          Sales
        </span>
        <span className={`dispatch-node ${activeNode === "analytics" ? "dispatch-node-active-analytics" : ""}`}>
          <span className="spoke-dot dot-analytics" />
          Analytics
        </span>
        <span className={`dispatch-node ${activeNode === "unknown" ? "dispatch-node-active-unknown" : ""}`}>
          <span className="spoke-dot dot-handoff" />
          Hand-off
        </span>
        {sending && streamStage && (
          <span className="muted" style={{ marginInlineStart: "auto" }}>
            {streamStage}
          </span>
        )}
      </div>

      <div className="chat-toolbar">
        <div className="chat-dataset-picker">
          <label htmlFor={datasetSelectId}>Optional Analytics dataset context</label>
          <div className="row" style={{ flexWrap: "nowrap" }}>
            <select
              id={datasetSelectId}
              value={selectedDatasetId}
              onChange={(event) => setSelectedDatasetId(event.target.value)}
              disabled={sending || uploadingFile}
            >
              <option value="">None (Support / Sales / clarification only)</option>
              {datasets.map((ds) => (
                <option key={ds.id} value={ds.id}>
                  {ds.original_filename} ({ds.row_count} rows · {ds.file_type.toUpperCase()})
                </option>
              ))}
            </select>
            <label className="btn-outline btn-sm file-upload-label" style={{ whiteSpace: "nowrap" }}>
              {uploadingFile ? "Uploading..." : "+ CSV/XLSX"}
              <input
                type="file"
                accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                disabled={uploadingFile || sending}
                onChange={(e) => void handleInlineDatasetUpload(e)}
                hidden
              />
            </label>
          </div>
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
        <div role="alert" className="banner banner-error">
          {globalError}
        </div>
      )}
      {notice && (
        <div className="banner banner-success">
          {notice}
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
            Ask a Support policy question, share a Sales enquiry, upload/select a CSV or Excel
            dataset for Analytics, or request a human agent.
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
            const analyticsPayload = result ? extractAnalyticsResult(result) : null;
            const dashboardResult = analyticsPayload
              ? ensureAnalyticsChart(analyticsPayload)
              : null;
            const needsDatasetHint = Boolean(
              result?.handoff_required &&
                (result.handoff_reason ?? "").toLowerCase().includes("dataset")
            );
            const previousUserQuery =
              needsDatasetHint
                ? entries
                    .slice(0, entries.findIndex((item) => item.id === entry.id))
                    .reverse()
                    .find((item) => item.role === "user")?.text
                : undefined;

            return (
              <article
                key={entry.id}
                className={`chat-bubble chat-assistant ${
                  dashboardResult ? "chat-bubble-wide" : ""
                } ${entry.error ? "chat-error" : ""}`}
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

                {dashboardResult ? (
                  <div className="chat-dashboard-wrap">
                    <AnalyticsResultsPanel
                      result={dashboardResult}
                      onExportCsv={async (queryId) => {
                        const { blob, filename } = await analyticsClient.exportQueryCsv(
                          dashboardResult.dataset_id,
                          queryId
                        );
                        const url = URL.createObjectURL(blob);
                        const anchor = document.createElement("a");
                        anchor.href = url;
                        anchor.download = filename;
                        document.body.appendChild(anchor);
                        anchor.click();
                        anchor.remove();
                        URL.revokeObjectURL(url);
                      }}
                    />
                  </div>
                ) : (
                  <SafeMarkdown text={entry.text} />
                )}

                {needsDatasetHint && (
                  <div className="chip-row" style={{ marginBlockStart: "0.65rem" }}>
                    {datasets.map((ds) => (
                      <button
                        key={`${entry.id}-${ds.id}`}
                        type="button"
                        className="chip-btn"
                        disabled={sending}
                        onClick={() => {
                          setSelectedDatasetId(ds.id);
                          if (previousUserQuery) {
                            void sendQuery(previousUserQuery, ds.id);
                          }
                        }}
                      >
                        Run on {ds.original_filename}
                      </button>
                    ))}
                    <label className="chip-btn" style={{ cursor: "pointer" }}>
                      + Upload CSV/XLSX
                      <input
                        type="file"
                        accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        disabled={uploadingFile || sending}
                        onChange={(e) => void handleInlineDatasetUpload(e)}
                        hidden
                      />
                    </label>
                  </div>
                )}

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
            {streamStage || "Routing message through LangGraph orchestrator..."}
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
          {sending ? "Streaming..." : "Send"}
        </button>
      </form>
    </section>
  );
}
