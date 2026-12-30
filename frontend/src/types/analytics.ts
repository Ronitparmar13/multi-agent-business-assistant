/**
 * Strict TypeScript mirrors of FastAPI Analytics API Pydantic schemas
 * (backend/app/api/schemas/analytics.py and app/agents/analytics_agent/schemas.py).
 */

export type ScalarValue = string | number | boolean | null;

export type InferredColumnType =
  | "numeric"
  | "datetime"
  | "boolean"
  | "categorical"
  | "text"
  | "empty";

export type ChartType = "none" | "bar" | "line" | "pie" | "histogram" | "scatter";

export type AnalyticsQueryStatus =
  | "success"
  | "clarification_needed"
  | "unsupported"
  | "rejected_unsafe"
  | "failed";

export interface AnalyticsPrincipalInfo {
  actor_id: string;
  workspace_id: string;
  roles: string[];
  can_read_datasets: boolean;
  can_upload_datasets: boolean;
  can_query_datasets: boolean;
  can_delete_datasets: boolean;
}

export interface NumericStats {
  min: number | null;
  max: number | null;
  mean: number | null;
  median: number | null;
  std: number | null;
  q25: number | null;
  q75: number | null;
  sum: number | null;
}

export interface DatetimeStats {
  min_date: string | null;
  max_date: string | null;
  span_days: number | null;
}

export interface CategoryCount {
  value: string;
  count: number;
}

export interface ColumnProfile {
  name: string;
  original_name: string;
  inferred_type: InferredColumnType;
  raw_dtype: string;
  non_null_count: number;
  null_count: number;
  null_pct: number;
  distinct_count: number;
  sample_values: string[];
  numeric_stats: NumericStats | null;
  datetime_stats: DatetimeStats | null;
  top_values: CategoryCount[];
}

export interface DatasetProfile {
  row_count: number;
  column_count: number;
  duplicate_row_count: number;
  missing_cell_count: number;
  missing_cell_pct: number;
  total_cell_count: number;
  numeric_columns: string[];
  datetime_columns: string[];
  boolean_columns: string[];
  categorical_columns: string[];
  text_columns: string[];
  empty_columns: string[];
  sheet_name: string | null;
  available_sheets: string[];
  warnings: string[];
  columns: ColumnProfile[];
}

export interface DatasetPreview {
  columns: string[];
  rows: Record<string, ScalarValue>[];
  total_rows: number;
  offset: number;
  limit: number;
}

export interface DatasetSummary {
  id: string;
  workspace_id: string;
  original_filename: string;
  file_type: string;
  file_size_bytes: number;
  content_sha256: string;
  sheet_name: string | null;
  available_sheets: string[];
  row_count: number;
  column_count: number;
  uploaded_by: string;
  status: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface DatasetDetail extends DatasetSummary {
  profile: DatasetProfile;
  preview: DatasetPreview | null;
}

export interface DatasetListResponse {
  items: DatasetSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface DatasetProfileResponse {
  dataset_id: string;
  filename: string;
  sheet_name: string | null;
  available_sheets: string[];
  profile: DatasetProfile;
}

export interface DatasetDeleteResponse {
  dataset_id: string;
  status: string;
}

export interface KPIItem {
  label: string;
  value: ScalarValue;
  formatted_value: string;
  column: string | null;
  aggregation: string | null;
}

export interface TableResult {
  columns: string[];
  rows: Record<string, ScalarValue>[];
  total_rows: number;
  page: number;
  page_size: number;
  truncated: boolean;
}

export interface PlotlyTrace {
  type: "bar" | "scatter" | "pie" | "histogram";
  mode: "lines+markers" | "lines" | "markers" | null;
  name: string | null;
  x: ScalarValue[];
  y: (number | null)[];
  labels: string[];
  values: number[];
  text: string[];
}

export interface ChartSpec {
  chart_type: Exclude<ChartType, "none">;
  title: string;
  x_label: string | null;
  y_label: string | null;
  point_count: number;
  truncated: boolean;
  traces: PlotlyTrace[];
  layout: Record<string, unknown>;
}

export interface ProvenanceInfo {
  dataset_id: string | null;
  filename: string | null;
  sheet_name: string | null;
  content_sha256: string | null;
  columns_used: string[];
  rows_analyzed: number;
  rows_after_filter: number;
  operation: string | null;
}

export interface ExecutionMetadata {
  sandbox_mode: string;
  model_used: string | null;
  prompt_version: string | null;
  latency_ms: number;
  execution_ms: number;
  cache_hit: boolean;
  result_row_count: number;
  truncated: boolean;
  confidence: number;
  diagnostic_code?: string | null;
}

export interface AnalysisPlan {
  intent_status: "ready" | "clarification_needed" | "unsupported" | "rejected_unsafe";
  operation: string | null;
  filters: { column: string; op: string; value: ScalarValue | ScalarValue[] }[];
  group_by: string[];
  aggregations: { func: string; column: string | null; alias: string | null }[];
  target_columns: string[];
  date_column: string | null;
  date_interval: string | null;
  sort_by: { column: string; direction: "asc" | "desc" } | null;
  limit: number;
  top_n: number | null;
  anomaly_method: "iqr" | "zscore";
  anomaly_threshold: number;
  chart: {
    chart_type: ChartType;
    title: string | null;
    x_column: string | null;
    y_column: string | null;
    series_column: string | null;
    bins: number | null;
  };
  include_table: boolean;
  confidence: number;
  clarification_question: string | null;
  refusal_reason: string | null;
  reasoning_note: string | null;
}

export interface AnalyticsQueryResponse {
  query_id: string | null;
  dataset_id: string;
  question: string;
  status: AnalyticsQueryStatus;
  summary: string;
  clarification_question: string | null;
  plan: AnalysisPlan | null;
  kpis: KPIItem[];
  table: TableResult | null;
  chart: ChartSpec | null;
  metrics: Record<string, unknown>;
  provenance: ProvenanceInfo;
  execution: ExecutionMetadata;
  warnings: string[];
  handoff_required: boolean;
  handoff_reason: string | null;
  created_at: string | null;
}

export interface AnalyticsQueryRequest {
  question: string;
  sheet_name?: string;
  table_page?: number;
  table_page_size?: number;
  bypass_cache?: boolean;
}

export interface QueryHistoryItem {
  id: string;
  dataset_id: string;
  actor_id: string;
  question: string;
  status: AnalyticsQueryStatus;
  summary: string | null;
  operation: string | null;
  chart_type: string | null;
  result_row_count: number | null;
  cache_hit: boolean;
  model_used: string | null;
  prompt_version: string | null;
  latency_ms: number | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string | null;
}

export interface QueryHistoryDetail extends QueryHistoryItem {
  plan: Record<string, unknown> | null;
  result: AnalyticsQueryResponse | null;
}

export interface QueryHistoryListResponse {
  items: QueryHistoryItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface OperationsStreamCount {
  key: string;
  label: string;
  live: number;
  completed: number;
}

export interface OperationsDailyPoint {
  date: string;
  live: number;
  completed: number;
}

export interface OperationsMetricsResponse {
  workspace_id: string;
  live_requests: number;
  completed_requests: number;
  total_requests: number;
  completion_rate_pct: number;
  pending_sales_callbacks: number;
  streams: OperationsStreamCount[];
  daily: OperationsDailyPoint[];
}
