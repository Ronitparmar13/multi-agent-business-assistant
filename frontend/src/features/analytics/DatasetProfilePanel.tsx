import type { DatasetProfile } from "../../types/analytics";
import { formatScalar } from "./analyticsUtils";

interface DatasetProfilePanelProps {
  profile: DatasetProfile;
  filename: string;
}

export function DatasetProfilePanel({ profile, filename }: DatasetProfilePanelProps) {
  return (
    <section className="card" aria-labelledby="dataset-profile-heading">
      <div className="panel-header-row">
        <div>
          <h2 id="dataset-profile-heading" style={{ margin: 0 }}>
            Dataset Profile
          </h2>
          <p className="muted" style={{ margin: "0.15rem 0 0" }}>
            {filename}
            {profile.sheet_name ? ` · Sheet: ${profile.sheet_name}` : ""}
          </p>
        </div>
      </div>

      <div className="kpi-grid">
        <div className="kpi-card">
          <span className="kpi-label">Rows</span>
          <strong className="kpi-value">{profile.row_count.toLocaleString()}</strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Columns</span>
          <strong className="kpi-value">{profile.column_count}</strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Missing Cells</span>
          <strong className="kpi-value">
            {profile.missing_cell_count.toLocaleString()} ({profile.missing_cell_pct.toFixed(1)}%)
          </strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Duplicate Rows</span>
          <strong className="kpi-value">{profile.duplicate_row_count.toLocaleString()}</strong>
        </div>
      </div>

      <div className="type-chips">
        <span className="badge badge-info">Numeric: {profile.numeric_columns.length}</span>
        <span className="badge badge-ok">Dates: {profile.datetime_columns.length}</span>
        <span className="badge badge-neutral">Categorical: {profile.categorical_columns.length}</span>
        <span className="badge badge-neutral">Text: {profile.text_columns.length}</span>
        {profile.empty_columns.length > 0 && (
          <span className="badge badge-warn">Empty: {profile.empty_columns.length}</span>
        )}
      </div>

      {profile.warnings.length > 0 && (
        <div className="banner banner-warn" style={{ marginBlockEnd: "0.85rem" }}>
          <strong>Data Quality Warnings</strong>
          <ul style={{ margin: "0.35rem 0 0", paddingInlineStart: "1.15rem" }}>
            {profile.warnings.map((w, idx) => (
              <li key={idx}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>Column</th>
              <th>Type</th>
              <th>Missing</th>
              <th>Distinct</th>
              <th>Statistics / Range</th>
            </tr>
          </thead>
          <tbody>
            {profile.columns.map((col) => (
              <tr key={col.name}>
                <td data-label="Column">
                  <div className="mono">{col.name}</div>
                  {col.original_name !== col.name && (
                    <div className="muted" style={{ fontSize: "0.75rem" }}>
                      raw: {col.original_name}
                    </div>
                  )}
                </td>
                <td data-label="Type">
                  <span className={`badge type-${col.inferred_type}`}>{col.inferred_type}</span>
                </td>
                <td data-label="Missing">
                  {col.null_count.toLocaleString()} ({col.null_pct.toFixed(1)}%)
                </td>
                <td data-label="Distinct">{col.distinct_count.toLocaleString()}</td>
                <td data-label="Statistics / Range" style={{ fontSize: "0.84rem" }}>
                  {col.numeric_stats ? (
                    <span>
                      min {formatScalar(col.numeric_stats.min)} · mean{" "}
                      {formatScalar(col.numeric_stats.mean)} · median{" "}
                      {formatScalar(col.numeric_stats.median)} · max{" "}
                      {formatScalar(col.numeric_stats.max)}
                    </span>
                  ) : col.datetime_stats ? (
                    <span>
                      {col.datetime_stats.min_date ?? "—"} → {col.datetime_stats.max_date ?? "—"} (
                      {col.datetime_stats.span_days ?? 0}d)
                    </span>
                  ) : col.top_values.length > 0 ? (
                    <span>
                      {col.top_values
                        .slice(0, 3)
                        .map((tv) => `${tv.value} (${tv.count})`)
                        .join(", ")}
                    </span>
                  ) : (
                    <span className="muted">
                      {col.sample_values.slice(0, 2).join(", ") || "—"}
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
