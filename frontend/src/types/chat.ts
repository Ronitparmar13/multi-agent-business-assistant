/**
 * TypeScript mirrors of canonical AgentResult / Citation / ChatMessageRequest schemas
 * (backend/app/schemas/agent.py and backend/app/api/schemas/chat.py).
 */

export type SelectedAgent = "support" | "sales" | "analytics" | "unknown";

export interface Citation {
  source: string;
  page?: number | null;
  chunk_id?: string | null;
  quote?: string | null;
}

export interface RoutingMetadata {
  selected_agent: SelectedAgent;
  confidence: number;
  handoff_required: boolean;
  reason?: string | null;
}

export interface ConversationTurn {
  role: "user" | "assistant";
  content: string;
}

export interface ChatMessageRequest {
  query: string;
  conversation_id?: string;
  message_id?: string;
  dataset_id?: string;
  sheet_name?: string;
  history?: ConversationTurn[];
  save_lead_on_contact?: boolean;
}

export interface AgentResult {
  answer: string;
  selected_agent: SelectedAgent;
  confidence: number;
  citations: Citation[];
  handoff_required: boolean;
  handoff_to?: string | null;
  handoff_reason?: string | null;
  metadata: Record<string, unknown>;
}

export interface ChatCallResult {
  result: AgentResult;
  requestId: string | null;
  durationMs: number;
}
