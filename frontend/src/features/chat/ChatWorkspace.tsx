import {
  useEffect,
  useId,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import { Antigravity } from "../../components/Antigravity";
import { BorderGlow } from "../../components/BorderGlow";
import { LatticeLoader } from "../../components/LatticeLoader";
import { MagicBento } from "../../components/MagicBento";
import { MentionDeck, type MentionItem } from "../../components/MentionDeck";
import { SafeMarkdown } from "../../components/SafeMarkdown";
import { SourceStack, type SourceStackItem } from "../../components/SourceStack";
import { AnalyticsResultsPanel } from "../analytics/AnalyticsResultsPanel";
import { type AnalyticsApiClient } from "../../services/analyticsApi";
import { ChatApiError, type ChatApiClient } from "../../services/chatApi";
import type { KnowledgeDocItem, PlatformApiClient } from "../../services/platformApi";
import type {
  AnalyticsQueryResponse,
  ChartSpec,
  DatasetSummary,
  ScalarValue,
} from "../../types/analytics";
import type { AgentResult, RoutingMetadata } from "../../types/chat";
import {
  makeConversationId,
  type ChatEntry,
} from "./chatHistory";

interface ChatWorkspaceProps {
  chatClient: ChatApiClient;
  analyticsClient: AnalyticsApiClient;
  platformClient?: PlatformApiClient;
  isActive?: boolean;
  canAttachDatasets?: boolean;
  canManageKb?: boolean;
  conversationId?: string;
  entries?: ChatEntry[];
  selectedDatasetId?: string;
  onThreadUpdate?: (threadId: string, entries: ChatEntry[], datasetId: string) => void;
  onDatasetIdChange?: (threadId: string, datasetId: string) => void;
  onUnauthorized: () => void;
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

export function ChatWorkspace({
  chatClient,
  analyticsClient,
  platformClient,
  isActive = true,
  canAttachDatasets = true,
  canManageKb = false,
  conversationId: controlledConversationId,
  entries: controlledEntries,
  selectedDatasetId: controlledDatasetId,
  onThreadUpdate,
  onDatasetIdChange,
  onUnauthorized,
}: ChatWorkspaceProps) {
  const [localConversationId] = useState<string>(makeConversationId);
  const [localEntries, setLocalEntries] = useState<ChatEntry[]>([]);
  const [localDatasetId, setLocalDatasetId] = useState("");
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [streamStage, setStreamStage] = useState<string | null>(null);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [uploadingFile, setUploadingFile] = useState(false);
  const [dragOverComposer, setDragOverComposer] = useState(false);
  const [kbDocs, setKbDocs] = useState<KnowledgeDocItem[]>([]);
  const [kbDrawerOpen, setKbDrawerOpen] = useState(false);
  const [kbLoading, setKbLoading] = useState(false);
  const [kbUploading, setKbUploading] = useState(false);
  const [kbError, setKbError] = useState<string | null>(null);
  const [mentionIds, setMentionIds] = useState<string[]>([]);
  const [globalError, setGlobalError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const logEndRef = useRef<HTMLDivElement | null>(null);
  const composerFileInputRef = useRef<HTMLInputElement | null>(null);
  const kbFileInputRef = useRef<HTMLInputElement | null>(null);
  const isActiveRef = useRef(isActive);
  const inputId = useId();

  const conversationId = controlledConversationId ?? localConversationId;
  const entries = controlledEntries ?? localEntries;
  const selectedDatasetId = controlledDatasetId ?? localDatasetId;
  const entriesRef = useRef<ChatEntry[]>(entries);
  const datasetIdRef = useRef<string>(selectedDatasetId);

  useEffect(() => {
    entriesRef.current = entries;
  }, [entries]);

  useEffect(() => {
    datasetIdRef.current = selectedDatasetId;
  }, [selectedDatasetId]);

  function setSelectedDatasetId(nextId: string) {
    datasetIdRef.current = nextId;
    setLocalDatasetId(nextId);
    onDatasetIdChange?.(conversationId, nextId);
  }

  function commitEntries(targetThreadId: string, nextEntries: ChatEntry[], dsId: string) {
    if (targetThreadId === conversationId) {
      entriesRef.current = nextEntries;
    }
    if (onThreadUpdate) {
      onThreadUpdate(targetThreadId, nextEntries, dsId);
    } else {
      setLocalEntries(nextEntries);
    }
  }

  useEffect(() => {
    isActiveRef.current = isActive;
  }, [isActive]);

  useEffect(() => {
    if (!isActive || !canAttachDatasets) return;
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
  }, [analyticsClient, isActive, canAttachDatasets]);

  async function refreshKbDocs() {
    if (!canManageKb || !platformClient) return;
    setKbLoading(true);
    setKbError(null);
    try {
      const res = await platformClient.listKbDocuments();
      setKbDocs(res.items);
    } catch (err) {
      setKbError(err instanceof Error ? err.message : "Failed to load RAG documents.");
    } finally {
      setKbLoading(false);
    }
  }

  useEffect(() => {
    if (!isActive || !canManageKb || !platformClient) return;
    let active = true;
    platformClient
      .listKbDocuments()
      .then((res) => {
        if (active) setKbDocs(res.items);
      })
      .catch(() => {
        // Non-blocking until drawer is explicitly opened.
      });
    return () => {
      active = false;
    };
  }, [platformClient, isActive, canManageKb]);

  async function uploadRagPdfFile(file: File) {
    if (!canManageKb || !platformClient) return;
    setKbUploading(true);
    setKbError(null);
    setGlobalError(null);
    setNotice(null);
    try {
      const created = await platformClient.uploadKbPdf(file);
      const listRes = await platformClient.listKbDocuments();
      setKbDocs(listRes.items);
      setNotice(
        `Indexed "${created.filename}" (${created.page_count ?? 0} pages · ${created.chunk_count ?? 0} chunks) into Support RAG.`
      );
      setKbDrawerOpen(true);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "PDF indexing failed.";
      setKbError(msg);
      setGlobalError(msg);
    } finally {
      setKbUploading(false);
    }
  }

  async function handleKbDelete(doc: KnowledgeDocItem) {
    if (!canManageKb || !platformClient) return;
    setKbError(null);
    setNotice(null);
    try {
      await platformClient.deleteKbDocument(doc.id);
      setNotice(`Removed "${doc.filename}" from Support RAG.`);
      await refreshKbDocs();
    } catch (err) {
      setKbError(err instanceof Error ? err.message : "Failed to delete document.");
    }
  }

  useEffect(() => {
    if (!isActiveRef.current) return;
    logEndRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [entries, sending, streamStage]);

  async function uploadDatasetFile(file: File) {
    const lower = file.name.toLowerCase();
    if (lower.endsWith(".pdf") && canManageKb) {
      await uploadRagPdfFile(file);
      return;
    }
    if (!lower.endsWith(".csv") && !lower.endsWith(".xlsx")) {
      setGlobalError(
        canManageKb
          ? "Please attach a .csv, .xlsx (Analytics), or .pdf (Support RAG) file."
          : "Please attach a .csv or .xlsx Excel file."
      );
      return;
    }
    setUploadingFile(true);
    setGlobalError(null);
    setNotice(null);
    try {
      const uploaded = await analyticsClient.uploadDataset(file);
      const listRes = await analyticsClient.listDatasets({ limit: 50 });
      setDatasets(listRes.items);
      setSelectedDatasetId(uploaded.id);
      setNotice(`Attached "${uploaded.original_filename}" (${uploaded.row_count} rows · ready for Analytics).`);
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : "Dataset upload failed.");
    } finally {
      setUploadingFile(false);
    }
  }

  async function handleInlineDatasetUpload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    await uploadDatasetFile(file);
  }

  function handleComposerDragOver(event: DragEvent<HTMLFormElement>) {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    setDragOverComposer(true);
  }

  function handleComposerDragLeave() {
    setDragOverComposer(false);
  }

  function handleComposerDrop(event: DragEvent<HTMLFormElement>) {
    event.preventDefault();
    setDragOverComposer(false);
    const file = event.dataTransfer.files?.[0];
    if (file && !uploadingFile && !sending) {
      void uploadDatasetFile(file);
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

  const mentionItems: MentionItem[] = [
    { id: "agent:support", name: "Support", type: "agent", color: "#0e7490", subtitle: "Policies, orders & warranty" },
    { id: "agent:sales", name: "Sales", type: "agent", color: "#1d4ed8", subtitle: "Product picks & callbacks" },
    ...(canAttachDatasets
      ? [
          {
            id: "agent:analytics",
            name: "Analytics",
            type: "agent" as const,
            color: "#0f766e",
            subtitle: "CSV/XLSX charts & KPIs",
          },
          ...datasets
            .filter(
              (ds, idx, arr) =>
                arr.findIndex((other) => other.original_filename === ds.original_filename) === idx
            )
            .map((ds) => ({
              id: `dataset:${ds.id}`,
              name: ds.original_filename,
              type: "dataset" as const,
              color: "#0f766e",
              subtitle: `${ds.row_count} rows · ${ds.file_type.toUpperCase()}`,
            })),
        ]
      : []),
    ...(canManageKb
      ? kbDocs.map((doc) => ({
          id: `doc:${doc.filename}`,
          name: doc.filename,
          type: "document" as const,
          color: "#0e7490",
          subtitle: `${doc.page_count ?? "—"}p · ${doc.chunk_count ?? 0} chunks`,
        }))
      : []),
  ];

  function handleMentionChange(nextIds: string[], nextItems: MentionItem[]) {
    const prevDatasetId = mentionIds.find((id) => id.startsWith("dataset:"))?.slice("dataset:".length);
    setMentionIds(nextIds);
    const datasetPick = [...nextItems].reverse().find((i) => i.type === "dataset");
    if (datasetPick) {
      setSelectedDatasetId(datasetPick.id.slice("dataset:".length));
    } else if (prevDatasetId && selectedDatasetId === prevDatasetId) {
      setSelectedDatasetId("");
    }
  }

  async function sendQuery(rawText: string, overrideDatasetId?: string) {
    const baseQuery = rawText.trim();
    if (!baseQuery || sending) return;
    const selectedMentions = mentionItems.filter((item) => mentionIds.includes(item.id));
    const chosenDatasetMention = selectedMentions.find((i) => i.type === "dataset");
    const effectiveDatasetId =
      overrideDatasetId ??
      (chosenDatasetMention ? chosenDatasetMention.id.slice("dataset:".length) : selectedDatasetId);
    const contextHints: string[] = [];
    const agentHints = selectedMentions.filter((i) => i.type === "agent").map((i) => i.name);
    const docHints = selectedMentions.filter((i) => i.type === "document").map((i) => i.name);
    if (agentHints.length > 0 && !overrideDatasetId) {
      contextHints.push(`(Focus: ${agentHints.join(", ")})`);
    }
    if (docHints.length > 0 && !overrideDatasetId) {
      contextHints.push(`(Reference: ${docHints.join(", ")})`);
    }
    const query = contextHints.length > 0 ? `${baseQuery} ${contextHints.join(" ")}` : baseQuery;
    const targetThreadId = conversationId;
    const baseEntries = entriesRef.current;
    setGlobalError(null);
    setNotice(null);
    setSending(true);
    setStreamStage("Classifying intent with Main Router...");
    const userEntry: ChatEntry = {
      id: `u-${Date.now()}-${Math.random()}`,
      role: "user",
      text: baseQuery,
      timestamp: new Date().toLocaleTimeString(),
      datasetId: effectiveDatasetId || undefined,
    };
    const withUserEntries = [...baseEntries, userEntry];
    const history = baseEntries
      .filter((e) => !e.error && e.text.trim().length > 0)
      .slice(-10)
      .map((e) => ({
        role: e.role,
        content: e.text.trim().slice(0, 1500),
      }));
    commitEntries(targetThreadId, withUserEntries, effectiveDatasetId);
    setInput("");
    setMentionIds((prev) => prev.filter((id) => !id.startsWith("agent:") && !id.startsWith("doc:")));

    try {
      const response =
        typeof chatClient.streamMessage === "function"
          ? await chatClient.streamMessage(
              {
                query,
                conversation_id: targetThreadId,
                dataset_id: effectiveDatasetId || undefined,
                history: history.length > 0 ? history : undefined,
                save_lead_on_contact: true,
              },
              (st) => setStreamStage(st.message)
            )
          : await chatClient.sendMessage({
              query,
              conversation_id: targetThreadId,
              dataset_id: effectiveDatasetId || undefined,
              history: history.length > 0 ? history : undefined,
              save_lead_on_contact: true,
            });
      const assistantEntry: ChatEntry = {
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
      };
      commitEntries(targetThreadId, [...withUserEntries, assistantEntry], effectiveDatasetId);
    } catch (err) {
      if (err instanceof ChatApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      const message = err instanceof Error ? err.message : "Unable to send message.";
      setGlobalError(message);
      commitEntries(
        targetThreadId,
        [
          ...withUserEntries,
          {
            id: `e-${Date.now()}-${Math.random()}`,
            role: "assistant",
            text: message,
            timestamp: new Date().toLocaleTimeString(),
            error: message,
            requestId: err instanceof ChatApiError ? err.requestId : null,
          },
        ],
        effectiveDatasetId
      );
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

  const selectedDataset = datasets.find((ds) => ds.id === selectedDatasetId) ?? null;
  const citedSources = new Set<string>();
  for (const e of entries) {
    if (e.role === "assistant" && e.result?.citations) {
      for (const c of e.result.citations) {
        if (c.source) citedSources.add(c.source.trim().toLowerCase());
      }
    }
  }
  const canAttachAnyFile = canAttachDatasets || canManageKb;
  const busyUploading = uploadingFile || kbUploading;

  return (
    <section className="card chat-shell" aria-labelledby="chat-heading">
      <Antigravity
        className="antigravity-bg-layer"
        count={650}
        colors={["#0f766e", "#0e7490", "#1d4ed8"]}
        opacity={0.22}
        lightMode
        particleSize={0.92}
        waveSpeed={0.28}
        ambient={0.14}
        clickRipple
      />
      <div className="row space-between">
        <h2 id="chat-heading" style={{ margin: 0 }}>
          Assistant Chat
        </h2>
        <div className="row">
          {canManageKb && platformClient && (
            <button
              type="button"
              className={`btn-outline btn-sm ${kbDrawerOpen ? "chip-btn-active" : ""}`}
              aria-expanded={kbDrawerOpen}
              onClick={() => {
                const next = !kbDrawerOpen;
                setKbDrawerOpen(next);
                if (next) void refreshKbDocs();
              }}
            >
              RAG Docs ({kbDocs.length})
            </button>
          )}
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
        </div>
      </div>

      {canManageKb && kbDrawerOpen && (
        <section className="rag-drawer stack" aria-label="Loaded Support RAG documents">
          <input
            ref={kbFileInputRef}
            type="file"
            accept=".pdf,application/pdf"
            disabled={kbUploading}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) void uploadRagPdfFile(file);
            }}
            hidden
          />
          <div className="row space-between">
            <div>
              <strong style={{ fontSize: "0.9rem" }}>Loaded RAG Documents ({kbDocs.length})</strong>
              <div className="muted" style={{ fontSize: "0.78rem" }}>
                Sources used by Support &amp; Sales agents to ground answers with citations.
              </div>
            </div>
            <div className="row">
              <button
                type="button"
                className="btn-primary btn-sm"
                disabled={kbUploading}
                onClick={() => kbFileInputRef.current?.click()}
              >
                {kbUploading ? "Indexing PDF..." : "+ Upload PDF"}
              </button>
              <button
                type="button"
                className="btn-outline btn-sm"
                disabled={kbLoading}
                onClick={() => void refreshKbDocs()}
              >
                Refresh
              </button>
              <button
                type="button"
                className="btn-outline btn-sm"
                aria-label="Close RAG documents drawer"
                onClick={() => setKbDrawerOpen(false)}
              >
                ×
              </button>
            </div>
          </div>

          {kbError && (
            <div role="alert" className="banner banner-error">
              {kbError}
            </div>
          )}

          {kbLoading && kbDocs.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>Loading indexed PDFs...</p>
          ) : kbDocs.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>No documents indexed yet.</p>
          ) : (
            <ul className="rag-doc-list">
              {kbDocs.map((doc) => {
                const usedHere = citedSources.has(doc.filename.trim().toLowerCase());
                return (
                  <li key={doc.id} className={`rag-doc-item ${usedHere ? "rag-doc-item-cited" : ""}`}>
                    <div className="rag-doc-info">
                      <span className="rag-doc-name">{doc.filename}</span>
                      <span className="muted mono" style={{ fontSize: "0.74rem" }}>
                        {doc.page_count ? `${doc.page_count}p` : "—"} ·{" "}
                        {doc.chunk_count !== null ? `${doc.chunk_count} chunks` : "indexed"} ·{" "}
                        {doc.status}
                      </span>
                    </div>
                    <div className="row" style={{ gap: "0.35rem" }}>
                      {usedHere && (
                        <span className="badge badge-ok">used in this chat</span>
                      )}
                      <span className={`badge ${doc.is_bundled ? "badge-info" : "badge-warn"}`}>
                        {doc.is_bundled ? "bundled" : "uploaded"}
                      </span>
                      {!doc.is_bundled && (
                        <button
                          type="button"
                          className="btn-outline btn-sm"
                          onClick={() => void handleKbDelete(doc)}
                        >
                          Remove
                        </button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      )}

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
          <div className="empty-state chat-empty-gemini">
            <strong>How can I help you today?</strong>
            <p className="muted" style={{ margin: "0.25rem 0 0.85rem" }}>
              {canAttachDatasets
                ? (
                    <>Ask Support, get Sales recommendations, or click <strong>+</strong> below to attach a CSV or Excel file.</>
                  )
                : "Ask Support about orders & policies, or chat with Sales for product recommendations and callbacks."}
            </p>
            <MagicBento
              columns={2}
              rowHeight="auto"
              gap={10}
              radius={14}
              theme="light"
              glowColor="#0f766e"
              enableBorderGlow
              enableSpotlight
              spotlightRadius={230}
              enableStars
              particleCount={12}
              enableTilt
              enableMagnetism
              clickEffect
              selectable={false}
              ariaLabel="Sample prompts"
              items={(canAttachDatasets
                ? STARTER_PROMPTS
                : STARTER_PROMPTS.filter((p) => !p.label.startsWith("Analytics"))
              ).map((item) => {
                const isSupport = item.label.startsWith("Support");
                const isSales = item.label.startsWith("Sales");
                const isAnalytics = item.label.startsWith("Analytics");
                return {
                  id: item.label,
                  label: isSupport
                    ? "Support RAG"
                    : isSales
                      ? "Sales Agent"
                      : isAnalytics
                        ? "Analytics Sandbox"
                        : "Main Router",
                  title: item.label.includes("—") ? item.label.split("—")[1].trim() : item.label,
                  description: item.prompt,
                  glowColor: isSupport
                    ? "#047857"
                    : isSales
                      ? "#1d4ed8"
                      : isAnalytics
                        ? "#0e7490"
                        : "#b45309",
                  onClick: () => {
                    if (!sending) setInput(item.prompt);
                  },
                };
              })}
            />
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
            const previousUserQuery =
              entries
                .slice(0, entries.findIndex((item) => item.id === entry.id))
                .reverse()
                .find((item) => item.role === "user")?.text;
            const looksLikeBuyerMessage = Boolean(
              previousUserQuery &&
                /(?:@[\w.-]+\.\w+|\+?\d[\d\s\-()]{7,}\d|\b(?:buy|order|payment|proceed|call\s+me|callback|consultant)\b)/i.test(
                  previousUserQuery
                )
            );
            const needsDatasetHint = Boolean(
              canAttachDatasets &&
                result?.handoff_required &&
                !looksLikeBuyerMessage &&
                (result.handoff_reason ?? "").toLowerCase().includes("dataset")
            );
            const uniqueDatasets = datasets.filter(
              (ds, idx, arr) =>
                arr.findIndex((other) => other.original_filename === ds.original_filename) === idx
            );

            const isGreeting = result?.metadata?.greeting === true;
            const isGeneralChat = result?.metadata?.general_chat === true;
            const salesMetaObj =
              result?.selected_agent === "sales" &&
              result.metadata?.sales &&
              typeof result.metadata.sales === "object"
                ? (result.metadata.sales as Record<string, unknown>)
                : null;
            const salesScoreRaw = salesMetaObj
              ? salesMetaObj.lead_data_completeness_score
              : null;
            const salesScore =
              typeof salesScoreRaw === "number" && Number.isFinite(salesScoreRaw)
                ? salesScoreRaw
                : null;
            const leadPersistence =
              salesMetaObj &&
              salesMetaObj.lead_persistence &&
              typeof salesMetaObj.lead_persistence === "object"
                ? (salesMetaObj.lead_persistence as Record<string, unknown>)
                : null;
            const leadSavedId =
              leadPersistence && leadPersistence.saved === true && typeof leadPersistence.lead_id === "string"
                ? leadPersistence.lead_id
                : null;
            const leadSavedSource =
              leadPersistence && typeof leadPersistence.source === "string"
                ? leadPersistence.source
                : null;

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
                    <span
                      className={`badge ${
                        isGreeting
                          ? "agent-badge-greeting"
                          : isGeneralChat
                            ? "agent-badge-assistant"
                            : `agent-badge-${result.selected_agent}`
                      }`}
                    >
                      {isGreeting
                        ? "greeting"
                        : isGeneralChat
                          ? "assistant"
                          : result.selected_agent}
                    </span>
                  )}
                  {salesScore !== null && (
                    <span className="muted mono">lead score {salesScore}/100</span>
                  )}
                  {leadSavedId && (
                    <span className="badge badge-ok" title={`Saved lead ID: ${leadSavedId}`}>
                      {leadSavedSource === "chat_order"
                        ? "saved · order callback"
                        : "saved · call/email needed"}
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
                    {uniqueDatasets.map((ds) => (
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
                  <SourceStack
                    label={result.citations.length === 1 ? "Source" : "Sources"}
                    sources={result.citations.map((cit): SourceStackItem => {
                      const lower = cit.source.toLowerCase();
                      const color = lower.includes("product_catalog")
                        ? "#1d4ed8"
                        : lower.includes("return")
                          ? "#0e7490"
                          : lower.includes("shipping")
                            ? "#0284c7"
                            : lower.includes("faq")
                              ? "#047857"
                              : lower.endsWith(".csv") || lower.endsWith(".xlsx")
                                ? "#b45309"
                                : "#0f766e";
                      return {
                        publisher: cit.source,
                        title: cit.source.replace(/\.pdf$/i, "").replaceAll("_", " "),
                        meta: cit.page ? `Page ${cit.page}` : cit.chunk_id ? "Chunk" : undefined,
                        excerpt: cit.quote ?? undefined,
                        color,
                      };
                    })}
                  />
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
          <div className="chat-bubble chat-assistant">
            <LatticeLoader
              label={streamStage || "Thinking"}
              status="working"
              pattern="orbit"
              grid={3}
              color="#0f766e"
              doneColor="#059669"
              errorColor="#be123c"
              cellSize={6}
              gap={2}
              fontSize={13}
              glow
              glowColor="rgba(15, 118, 110, 0.4)"
              showTimer
            />
          </div>
        )}
        <div ref={logEndRef} />
      </div>

      <BorderGlow
        glowColor="174 72 44"
        backgroundColor="#ffffff"
        borderRadius={22}
        glowRadius={24}
        glowIntensity={0.68}
        coneSpread={28}
        colors={["#0f766e", "#0e7490", "#1d4ed8"]}
        fillOpacity={0.12}
        animated={sending}
      >
        <form
          onSubmit={handleSubmit}
          onDragOver={canAttachAnyFile ? handleComposerDragOver : undefined}
          onDragLeave={canAttachAnyFile ? handleComposerDragLeave : undefined}
          onDrop={canAttachAnyFile ? handleComposerDrop : undefined}
          className={`gemini-composer gemini-composer-framed ${dragOverComposer ? "gemini-composer-drag" : ""}`}
        >
        {canAttachAnyFile && (
          <input
            ref={composerFileInputRef}
            type="file"
            accept={
              canManageKb
                ? ".csv,.xlsx,.pdf,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/pdf"
                : ".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            }
            disabled={busyUploading || sending}
            onChange={(e) => void handleInlineDatasetUpload(e)}
            hidden
          />
        )}

        {(selectedDataset || busyUploading || dragOverComposer) && (
          <div className="composer-chip-row">
            {busyUploading && (
              <span className="composer-file-chip composer-file-chip-loading">
                {kbUploading ? "Indexing PDF into Support RAG…" : "Uploading dataset…"}
              </span>
            )}
            {dragOverComposer && !busyUploading && (
              <span className="composer-file-chip composer-file-chip-loading">
                {canManageKb
                  ? "Drop .csv/.xlsx (Analytics) or .pdf (Support RAG) here"
                  : "Drop your .csv or .xlsx file here to attach"}
              </span>
            )}
            {selectedDataset && !busyUploading && (
              <span className="composer-file-chip">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path
                    d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6Z"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinejoin="round"
                  />
                  <path d="M14 2v6h6M8 13h8M8 17h5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                </svg>
                <span className="composer-file-name">
                  {selectedDataset.original_filename}
                </span>
                <span className="muted mono">
                  {selectedDataset.row_count} rows · {selectedDataset.file_type.toUpperCase()}
                </span>
                <button
                  type="button"
                  className="composer-chip-remove"
                  aria-label={`Detach ${selectedDataset.original_filename}`}
                  onClick={() => {
                    setSelectedDatasetId("");
                    setMentionIds((prev) =>
                      prev.filter((id) => id !== `dataset:${selectedDataset.id}`)
                    );
                  }}
                  disabled={sending}
                >
                  ×
                </button>
              </span>
            )}
          </div>
        )}

        <MentionDeck
          items={mentionItems}
          value={mentionIds}
          onChange={handleMentionChange}
          placeholder={
            canManageKb
              ? "Add @agent, @dataset, or @PDF context"
              : canAttachDatasets
                ? "Add @agent or @dataset context"
                : "Add @Support or @Sales context"
          }
          disabled={sending}
          side="top"
        />

        <div
          className="gemini-composer-row"
          style={canAttachAnyFile ? undefined : { gridTemplateColumns: "minmax(0, 1fr) auto" }}
        >
          {canAttachAnyFile && (
            <button
              type="button"
              className="composer-attach-btn"
              aria-label={canManageKb ? "Attach Excel, CSV, or RAG PDF" : "Attach Excel or CSV file"}
              title={canManageKb ? "Attach .csv/.xlsx (Analytics) or .pdf (Support RAG)" : "Attach Excel (.xlsx) or CSV file"}
              disabled={busyUploading || sending}
              onClick={() => composerFileInputRef.current?.click()}
            >
              <svg width="19" height="19" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path
                  d="M12 5v14M5 12h14"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                />
              </svg>
            </button>
          )}

          <label htmlFor={inputId} className="sr-only">
            Message
          </label>
          <textarea
            id={inputId}
            className="gemini-composer-input"
            rows={1}
            placeholder={
              !canAttachAnyFile
                ? "Ask Support, Sales, or request a callback..."
                : selectedDataset
                  ? `Ask about ${selectedDataset.original_filename}, or ask Support / Sales...`
                  : canManageKb
                    ? "Ask Support, Sales, or click + to attach CSV/Excel or RAG PDF..."
                    : "Ask Support, Sales, or click + to attach Excel / CSV for Analytics..."
            }
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={handleKeyDown}
            disabled={sending}
          />

          <button
            type="submit"
            className="composer-send-btn"
            aria-label={sending ? "Sending message" : "Send message"}
            title={sending ? "Streaming…" : "Send (Enter)"}
            disabled={sending || !input.trim()}
          >
            {sending ? (
              <span className="composer-send-spinner" aria-hidden="true" />
            ) : (
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path
                  d="M22 2 11 13M22 2l-7 20-4-9-9-4 20-7Z"
                  stroke="currentColor"
                  strokeWidth="2.1"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            )}
          </button>
        </div>

        <div className="gemini-composer-hint">
          <span>
            {canManageKb
              ? (
                  <>Click <strong>+</strong> or drop <strong>.csv</strong> / <strong>.xlsx</strong> (Analytics) or <strong>.pdf</strong> (Support RAG)</>
                )
              : canAttachDatasets
                ? (
                    <>Click <strong>+</strong> or drag &amp; drop a <strong>.csv</strong> / <strong>.xlsx</strong> file to attach</>
                  )
                : "Need a human? Click Talk to human above anytime"}
          </span>
          <span>Enter to send · Shift+Enter for new line</span>
        </div>
        </form>
      </BorderGlow>
    </section>
  );
}
