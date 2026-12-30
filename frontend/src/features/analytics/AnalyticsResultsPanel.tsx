import { useState } from "react";

import { MagicBento, type MagicBentoItem } from "../../components/MagicBento";
import type { AnalyticsQueryResponse } from "../../types/analytics";
import { AnalyticsChart } from "./AnalyticsChart";
import { formatScalar } from "./analyticsUtils";

interface AnalyticsResultsPanelProps {
  result: AnalyticsQueryResponse;
  onExportCsv: (queryId: string) => Promise<void>;
}

export function AnalyticsResultsPanel({ result, onExportCsv }: AnalyticsResultsPanelProps) {
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  async function handleExport() {
    if (!result.query_id) return;
    setExporting(true);
    setExportError(null);
    try {
      await onExportCsv(result.query_id);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "CSV export failed.");
    } finally {
      setExporting(false);
    }
  }

  const bannerClass =
    result.status === "success"
      ? "banner-success"
      : result.status === "clarification_needed"
        ? "banner-info"
        : result.status === "rejected_unsafe"
          ? "banner-error"
          : "banner-warn";

  return (
    <div className="results-stack">
      <div className={`banner ${bannerClass}`} role="status">
        <div className="result-status-row">
          <span className={`badge status-${result.status}`}>{result.status.replaceAll("_", " ")}</span>
          {result.execution.cache_hit && <span className="badge badge-info">Cache Hit</span>}
          {result.handoff_required && <span className="badge badge-warn">Human Review Suggested</span>}
          <span className="muted" style={{ fontSize: "0.78rem" }}>
            {result.execution.sandbox_mode} · {result.execution.latency_ms} ms
            {result.execution.model_used ? ` · ${result.execution.model_used}` : ""}
          </span>
        </div>
        <p style={{ margin: "0.45rem 0 0", fontWeight: 500 }}>{result.summary}</p>
      </div>

      {result.warnings.length > 0 && (
        <div className="banner banner-warn">
          <strong>Notes & Limitations</strong>
          <ul style={{ margin: "0.3rem 0 0", paddingInlineStart: "1.15rem" }}>
            {result.warnings.map((w, idx) => (
              <li key={idx}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {result.kpis.length > 0 && (
        <MagicBento
          columns={Math.max(1, Math.min(4, result.kpis.length))}
          rowHeight="auto"
          gap={12}
          radius={14}
          theme="light"
          glowColor="#0f766e"
          enableBorderGlow
          enableSpotlight
          spotlightRadius={220}
          enableStars
          particleCount={12}
          enableTilt
          clickEffect
          ariaLabel="Calculated analytics KPIs"
          items={result.kpis.map(
            (kpi, idx): MagicBentoItem => ({
              id: `kpi-${kpi.label}-${idx}`,
              label: kpi.label,
              glowColor: idx % 2 === 0 ? "#0f766e" : "#0e7490",
              content: (
                <div className="magic-bento__kpi-inner">
                  <span className="kpi-label">{kpi.label}</span>
                  <strong className="kpi-value">{kpi.formatted_value}</strong>
                  {kpi.column && (
                    <span className="muted mono" style={{ fontSize: "0.74rem" }}>
                      {kpi.aggregation ? `${kpi.aggregation}(${kpi.column})` : kpi.column}
                    </span>
                  )}
                </div>
              ),
            })
          )}
        />
      )}

      {result.chart && <AnalyticsChart spec={result.chart} />}

      {result.table && result.table.columns.length > 0 && (
        <div className="card">
          <div className="panel-header-row">
            <div>
              <h3 style={{ margin: 0 }}>Calculated Table</h3>
              <p className="muted" style={{ margin: 0, fontSize: "0.8rem" }}>
                Showing {result.table.rows.length} of {result.table.total_rows.toLocaleString()} row(s)
                {result.table.truncated ? " (capped for safety)" : ""}
              </p>
            </div>
            {result.query_id && (
              <button
                type="button"
                className="btn-outline btn-sm"
                disabled={exporting}
                onClick={handleExport}
              >
                {exporting ? "Exporting…" : "Export Safe CSV"}
              </button>
            )}
          </div>
          {exportError && (
            <div role="alert" className="banner banner-error" style={{ marginBlockEnd: "0.6rem" }}>
              {exportError}
            </div>
          )}
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  {result.table.columns.map((col) => (
                    <th key={col}>{col}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.table.rows.map((row, idx) => (
                  <tr key={idx}>
                    {result.table!.columns.map((col) => (
                      <td key={col} data-label={col}>
                        {formatScalar(row[col])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <details className="provenance-details">
        <summary>Provenance, Validated Plan & Execution Metadata</summary>
        <div className="provenance-grid">
          <div>
            <strong>Source:</strong> {result.provenance.filename ?? "—"}
            {result.provenance.sheet_name ? ` (${result.provenance.sheet_name})` : ""}
          </div>
          <div>
            <strong>Operation:</strong>{" "}
            <span className="mono">{result.provenance.operation ?? "—"}</span>
          </div>
          <div>
            <strong>Rows Analyzed:</strong> {result.provenance.rows_analyzed.toLocaleString()} (
            {result.provenance.rows_after_filter.toLocaleString()} after filter)
          </div>
          <div>
            <strong>Columns Used:</strong>{" "}
            <span className="mono">{result.provenance.columns_used.join(", ") || "—"}</span>
          </div>
          <div>
            <strong>Prompt Version:</strong>{" "}
            <span className="mono">{result.execution.prompt_version ?? "—"}</span>
          </div>
          <div>
            <strong>Confidence:</strong> {(result.execution.confidence * 100).toFixed(0)}%
          </div>
          {result.execution.diagnostic_code && (
            <div>
              <strong>Diagnostic Code:</strong>{" "}
              <span className="mono">{result.execution.diagnostic_code}</span>
            </div>
          )}
        </div>
        {result.plan && (
          <pre className="plan-json">{JSON.stringify(result.plan, null, 2)}</pre>
        )}
      </details>
    </div>
  );
}
