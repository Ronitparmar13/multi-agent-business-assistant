import type { AgentResult } from "../../types/chat";

export interface ChatEntry {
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

export interface ChatThread {
  id: string;
  title: string;
  updatedAt: number;
  datasetId: string;
  entries: ChatEntry[];
  lastAgent: string | null;
  isGreeting: boolean;
  isGeneralChat: boolean;
  handoffRequired: boolean;
}

export type SessionDotKind =
  | "support"
  | "sales"
  | "analytics"
  | "greeting"
  | "assistant"
  | "handoff";

export const MAX_RECENT_THREADS = 30;

const PURE_GREETING_RE =
  /^\s*(?:hi+|hlo+|he+l+o+w*|he+y+a*|hye+|yo+|sup|wassup|howdy|hiya|hola|namaste+|namaskar|greetings?|gm|gn|good\s+(?:morning|afternoon|evening|night|day)|how\s+(?:are\s+you|r\s+u|is\s+it\s+going|do\s+you\s+do)|what'?s\s+up)(?:[\s,]+(?:there|team|assistant|bot|ai|everyone|all|novatech|friend|buddy|guys|sir|ma'?am|bro))*[!.,?~\s]*$/i;

export function makeConversationId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `conv-${Date.now()}-${Math.floor(Math.random() * 10000)}`;
}

export function deriveThreadTitle(rawText: string, maxLen = 40): string {
  const collapsed = rawText.replace(/\s+/g, " ").trim();
  if (!collapsed) return "New chat";
  if (collapsed.length <= maxLen) return collapsed;
  return `${collapsed.slice(0, maxLen - 1).trimEnd()}…`;
}

export function summarizeThreadMeta(entries: ChatEntry[]): {
  title: string;
  lastAgent: string | null;
  isGreeting: boolean;
  isGeneralChat: boolean;
  handoffRequired: boolean;
} {
  const userEntries = entries.filter((e) => e.role === "user" && e.text.trim().length > 0);
  const substantiveUser = userEntries.find((e) => !PURE_GREETING_RE.test(e.text));
  const titleSource = substantiveUser ?? userEntries[0];

  const lastAssistantWithResult = [...entries]
    .reverse()
    .find((e) => e.role === "assistant" && e.result);
  const res = lastAssistantWithResult?.result;
  return {
    title: deriveThreadTitle(titleSource?.text ?? "New chat"),
    lastAgent: res?.selected_agent ?? null,
    isGreeting: Boolean(res?.metadata?.greeting === true),
    isGeneralChat: Boolean(res?.metadata?.general_chat === true),
    handoffRequired: Boolean(res?.handoff_required),
  };
}

export function upsertThread(
  threads: ChatThread[],
  updated: ChatThread,
  max = MAX_RECENT_THREADS
): ChatThread[] {
  if (updated.entries.length === 0) return threads;
  const withoutCurrent = threads.filter((t) => t.id !== updated.id);
  return [updated, ...withoutCurrent]
    .sort((a, b) => b.updatedAt - a.updatedAt)
    .slice(0, max);
}

export function removeThread(threads: ChatThread[], threadId: string): ChatThread[] {
  return threads.filter((t) => t.id !== threadId);
}

export function getThreadDotKind(thread: ChatThread): SessionDotKind {
  if (thread.isGreeting) return "greeting";
  if (thread.isGeneralChat) return "assistant";
  if (thread.handoffRequired) return "handoff";
  if (thread.lastAgent === "support") return "support";
  if (thread.lastAgent === "sales") return "sales";
  if (thread.lastAgent === "analytics") return "analytics";
  return "assistant";
}

export function formatShortTime(ts: number): string {
  return new Date(ts).toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });
}
