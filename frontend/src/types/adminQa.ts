/**
 * TypeScript mirrors of Admin-only QA API schemas
 * (backend/app/api/schemas/admin_qa.py).
 */

export type ComponentStatus = "operational" | "warning" | "unavailable" | "not_tested";
export type QACheckStatus = "pass" | "fail" | "skipped" | "error";

export interface ComponentHealthItem {
  key: string;
  label: string;
  status: ComponentStatus;
  summary: string;
  details: Record<string, unknown>;
}

export interface AdminPrincipalInfo {
  actor_id: string;
  workspace_id: string;
  roles: string[];
  is_admin: boolean;
  issuer: string;
  audience: string[];
  expires_at: string;
  capabilities: Record<string, boolean>;
}

export interface AdminQAStatusResponse {
  checked_at: string;
  overall_status: ComponentStatus;
  components: ComponentHealthItem[];
  principal: AdminPrincipalInfo;
  smtp_is_local_sandbox: boolean;
  llm_probe_executed: boolean;
}

export interface QACheckResult {
  id: string;
  category: string;
  name: string;
  status: QACheckStatus;
  duration_ms: number;
  expected: string;
  actual: string;
  detail: string;
  request_id?: string | null;
  responsePayload?: unknown;
}

export interface SecurityChecksResponse {
  executed_at: string;
  passed: number;
  failed: number;
  skipped: number;
  errors: number;
  checks: QACheckResult[];
}

export interface SalesExtractPreviewResponse {
  extraction_status: string;
  persisted: boolean;
  fields: Record<string, string | null>;
  evidence: Record<string, string>;
  rejected_fields: Record<string, string>;
  errors: string[];
  completeness_score: number;
  completeness_rubric_version: string;
  missing_fields: string[];
  invalid_fields: string[];
  qualification_score: number;
  qualification_rubric_version: string;
  qualification_breakdown: Record<string, Record<string, unknown>>;
  qualified_signals: string[];
  missing_signals: string[];
  auto_qualified: boolean;
  duration_ms: number;
  note: string;
}

export interface SyntheticDatasetItem {
  filename: string;
  title: string;
  description: string;
  row_count: number;
  suggested_questions: string[];
  csv_content: string;
}

export interface SyntheticDatasetsResponse {
  items: SyntheticDatasetItem[];
}

export interface QARunRecord {
  id: string;
  startedAt: string;
  suite: string;
  passed: number;
  failed: number;
  skipped: number;
  errors: number;
  results: QACheckResult[];
}
