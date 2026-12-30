import {
  BentoBarsVisual,
  BentoProgressVisual,
  MagicBento,
  type MagicBentoItem,
} from "../../components/MagicBento";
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

      <MagicBento
        columns={4}
        rowHeight="auto"
        gap={12}
        radius={14}
        theme="light"
        glowColor="#0f766e"
        enableBorderGlow
        enableSpotlight
        spotlightRadius={220}
        enableTilt
        clickEffect
        intro={false}
        ariaLabel="Dataset profile summary"
        items={[
          {
            id: "prof-rows",
            label: "Rows",
            glowColor: "#0f766e",
            visual: (
              <BentoProgressVisual
                displayValue={profile.row_count.toLocaleString()}
                note="Profiled rows"
                percent={profile.row_count > 0 ? 100 : 0}
                accentColor="#0f766e"
              />
            ),
          },
          {
            id: "prof-cols",
            label: "Columns",
            glowColor: "#0e7490",
            visual: (
              <BentoBarsVisual
                items={[
                  { label: "Numeric", value: profile.numeric_columns.length },
                  { label: "Dates", value: profile.datetime_columns.length },
                  { label: "Categorical", value: profile.categorical_columns.length },
                  { label: "Text", value: profile.text_columns.length },
                  { label: "Empty", value: profile.empty_columns.length },
                ]}
                displayValue={String(profile.column_count)}
                note="By type"
                accentColor="#0e7490"
                height={38}
              />
            ),
          },
          {
            id: "prof-missing",
            label: "Missing Cells",
            glowColor: profile.missing_cell_pct > 5 ? "#d97706" : "#059669",
            visual: (
              <BentoProgressVisual
                displayValue={`${profile.missing_cell_pct.toFixed(1)}%`}
                note={`${profile.missing_cell_count.toLocaleString()} missing`}
                percent={Math.max(0, 100 - profile.missing_cell_pct)}
                valueColor={profile.missing_cell_pct > 5 ? "var(--warn)" : "var(--ok)"}
                accentColor={profile.missing_cell_pct > 5 ? "#d97706" : "#059669"}
              />
            ),
          },
          {
            id: "prof-dupes",
            label: "Duplicate Rows",
            glowColor: profile.duplicate_row_count > 0 ? "#d97706" : "#059669",
            visual: (
              <BentoProgressVisual
                displayValue={profile.duplicate_row_count.toLocaleString()}
                note={
                  profile.row_count > 0
                    ? `${((profile.duplicate_row_count / profile.row_count) * 100).toFixed(1)}% of rows`
                    : "0% of rows"
                }
                percent={
                  profile.row_count > 0
                    ? Math.max(0, 100 - (profile.duplicate_row_count / profile.row_count) * 100)
                    : 100
                }
                valueColor={profile.duplicate_row_count > 0 ? "var(--warn)" : "var(--ok)"}
                accentColor={profile.duplicate_row_count > 0 ? "#d97706" : "#059669"}
              />
            ),
          },
        ] satisfies MagicBentoItem[]}
      />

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
