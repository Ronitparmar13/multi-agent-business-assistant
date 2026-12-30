/**
 * TypeScript mirrors of FastAPI Sales API Pydantic schemas
 * (backend/app/api/schemas/sales.py).
 */

export type LeadStatus =
  | "new"
  | "qualified"
  | "contacted"
  | "converted"
  | "lost"
  | "disqualified";

export type FollowUpDraftStatus =
  | "draft"
  | "pending_approval"
  | "approved"
  | "sent"
  | "rejected"
  | "failed"
  | "cancelled";

export interface PrincipalInfo {
  actor_id: string;
  workspace_id: string;
  roles: string[];
  can_edit_leads: boolean;
  can_generate_drafts: boolean;
  can_approve_and_send: boolean;
}

export interface LeadCompletenessBreakdown {
  lead_data_completeness_score: number;
  rubric_version: string;
  breakdown: Record<string, number>;
  missing_fields: string[];
  invalid_fields: string[];
}

export type SignalProvenance =
  | "conversation_extracted"
  | "manually_verified"
  | "missing"
  | "rejected";

export interface SignalContribution {
  field: string;
  status: string;
  provenance?: SignalProvenance;
  points_awarded: number;
  max_points: number;
  value_present: boolean;
  evidence: string | null;
  verified_by?: string | null;
  verified_at?: string | null;
  reason: string;
}

export interface LeadQualificationBreakdown {
  qualification_score: number;
  rubric_version: string;
  breakdown: Record<string, SignalContribution>;
  qualified_signals: string[];
  missing_signals: string[];
  unqualified_or_rejected_signals: string[];
  notes: string[];
  auto_qualified: false;
  disclaimer: string;
}

export interface LeadRecord {
  id: string;
  workspace_id: string;
  contact_name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  company: string | null;
  interest: string | null;
  budget: string | null;
  timeline: string | null;
  status: LeadStatus;
  source: string | null;
  callback_topic?: string | null;
  idempotency_key: string | null;
  version: number;
  completeness_score: number | null;
  completeness_rubric_version: string | null;
  completeness_breakdown: LeadCompletenessBreakdown | null;
  qualification_score: number | null;
  qualification_rubric_version: string | null;
  qualification_breakdown: LeadQualificationBreakdown | null;
  qualification_notes: string[];
  scoring_disclaimer: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface CreateLeadPayload {
  query: string;
  conversation_id?: string;
  message_id?: string;
  source?: string;
  idempotency_key?: string;
}

export interface UpdateLeadPayload {
  expected_version?: number;
  contact_name?: string | null;
  contact_email?: string | null;
  contact_phone?: string | null;
  company?: string | null;
  interest?: string | null;
  budget?: string | null;
  timeline?: string | null;
  status?: LeadStatus;
  source?: string | null;
}

export interface LeadProcessResponse {
  outcome: "persisted" | "duplicate" | "rejected";
  lead: LeadRecord | null;
  extraction_status: "success" | "failed";
  reason: string | null;
  errors: string[];
}

export interface LeadListResponse {
  items: LeadRecord[];
  total: number;
  limit: number;
  offset: number;
}

export interface FollowUpDraft {
  id: string;
  workspace_id: string;
  lead_id: string;
  recipient_email: string | null;
  subject: string;
  body: string;
  status: FollowUpDraftStatus;
  approved_by: string | null;
  approved_at: string | null;
  sent_at: string | null;
  provider_message_id: string | null;
  sanitized_error: string | null;
  idempotency_key: string | null;
  send_idempotency_key: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface GenerateFollowUpDraftPayload {
  conversation_context?: string;
  recipient_email?: string;
  idempotency_key?: string;
}

export interface EditFollowUpDraftPayload {
  subject?: string;
  body?: string;
  recipient_email?: string;
  clear_recipient_email?: boolean;
}

export interface FollowUpDraftActionResponse {
  outcome: string;
  draft: FollowUpDraft;
  model_used: string | null;
}

export interface FollowUpDraftListResponse {
  items: FollowUpDraft[];
  total: number;
  limit: number;
  offset: number;
}

export interface FollowUpSendResponse {
  outcome: "sent" | "failed" | "already_sent";
  draft: FollowUpDraft;
  provider_called: boolean;
  provider_message_id: string | null;
  sanitized_error: string | null;
}

export interface DeliveryStatusResponse {
  draft_id: string;
  lead_id: string;
  status: FollowUpDraftStatus;
  recipient_email: string | null;
  approved_by: string | null;
  approved_at: string | null;
  sent_at: string | null;
  provider_message_id: string | null;
  sanitized_error: string | null;
  can_send: boolean;
}
