import { useState } from "react";

import type { DatasetDetail, DatasetPreview, DatasetSummary } from "../../types/analytics";
import { formatBytes, formatScalar, resolveDisplayedSheet } from "./analyticsUtils";

interface DatasetManagerPanelProps {
  datasets: DatasetSummary[];
  selectedId: string | null;
  selectedDetail: DatasetDetail | null;
  preview: DatasetPreview | null;
  previewLoading: boolean;
  loading: boolean;
  canDelete: boolean;
  activeSheet: string | null;
  onSelect: (datasetId: string) => void;
  onDelete: (datasetId: string) => Promise<void>;
  onRefresh: () => void;
  onChangeSheet: (sheetName: string) => void;
  onPreviewPage: (offset: number) => void;
}

export function DatasetManagerPanel({
  datasets,
  selectedId,
  selectedDetail,
  preview,
  previewLoading,
  loading,
  canDelete,
  activeSheet,
  onSelect,
  onDelete,
  onRefresh,
  onChangeSheet,
  onPreviewPage,
}: DatasetManagerPanelProps) {
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  async function handleConfirmDelete(id: string) {
    setDeleting(true);
    try {
      await onDelete(id);
      setConfirmDeleteId(null);
    } finally {
      setDeleting(false);
    }
  }

  return (
    <section className="card" aria-labelledby="dataset-manager-heading">
      <div className="panel-header-row">
        <h2 id="dataset-manager-heading" style={{ margin: 0 }}>
          Workspace Datasets ({datasets.length})
        </h2>
        <button type="button" className="btn-outline btn-sm" onClick={onRefresh} disabled={loading}>
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {loading && datasets.length === 0 ? (
        <p className="muted">Loading datasets…</p>
      ) : datasets.length === 0 ? (
        <div className="empty-state">
          No datasets uploaded yet. Upload a CSV or Excel workbook to start profiling and asking
          questions.
        </div>
      ) : (
        <div className="dataset-list">
          {datasets.map((ds) => {
            const isSelected = ds.id === selectedId;
            const displayedSheet = resolveDisplayedSheet(ds, selectedId, activeSheet);
            return (
              <div
                key={ds.id}
                className={`dataset-item ${isSelected ? "dataset-item-selected" : ""}`}
              >
                <div className="dataset-item-main">
                  <button
                    type="button"
                    className="link-btn dataset-item-title"
                    title={ds.original_filename}
                    onClick={() => onSelect(ds.id)}
                    aria-current={isSelected ? "true" : undefined}
                  >
                    {ds.original_filename}
                  </button>
                  <div className="dataset-meta">
                    <span className="badge badge-neutral">{ds.file_type.toUpperCase()}</span>
                    {displayedSheet && (
                      <span
                        className="badge badge-neutral"
                        data-testid={`dataset-sheet-badge-${ds.id}`}
                      >
                        {displayedSheet}
                      </span>
                    )}
                    <span className="badge badge-ok">{ds.status}</span>
                    <span className="muted">
                      {ds.row_count.toLocaleString()} rows · {ds.column_count} cols ·{" "}
                      {formatBytes(ds.file_size_bytes)}
                    </span>
                  </div>
                  {ds.created_at && (
                    <span className="muted" style={{ fontSize: "0.78rem" }}>
                      Uploaded {new Date(ds.created_at).toLocaleString()}
                    </span>
                  )}
                </div>

                {canDelete && (
                  <div className="dataset-item-actions">
                    {confirmDeleteId === ds.id ? (
                      <>
                        <button
                          type="button"
                          className="btn-danger btn-sm"
                          disabled={deleting}
                          onClick={() => handleConfirmDelete(ds.id)}
                        >
                          {deleting ? "Deleting…" : "Confirm"}
                        </button>
                        <button
                          type="button"
                          className="btn-outline btn-sm"
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="btn-outline btn-sm"
                        onClick={() => setConfirmDeleteId(ds.id)}
                      >
                        Delete
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {selectedDetail && (
        <div className="preview-block">
          <div className="panel-header-row" style={{ marginBlockStart: "1rem" }}>
            <h3 style={{ margin: 0 }}>Dataset Preview</h3>
            {selectedDetail.available_sheets.length > 1 && (
              <label className="sheet-picker">
                <span className="muted" style={{ fontSize: "0.82rem" }}>
                  Worksheet:
                </span>
                <select
                  value={
                    resolveDisplayedSheet(selectedDetail, selectedId, activeSheet) ??
                    selectedDetail.available_sheets[0]
                  }
                  onChange={(e) => onChangeSheet(e.target.value)}
                >
                  {selectedDetail.available_sheets.map((sheet) => (
                    <option key={sheet} value={sheet}>
                      {sheet}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>

          {previewLoading ? (
            <p className="muted">Loading preview rows…</p>
          ) : !preview || preview.rows.length === 0 ? (
            <div className="empty-state">No preview rows available.</div>
          ) : (
            <>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      {preview.columns.map((col) => (
                        <th key={col}>{col}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {preview.rows.map((row, rIdx) => (
                      <tr key={rIdx}>
                        {preview.columns.map((col) => (
                          <td key={col} data-label={col}>
                            {formatScalar(row[col])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="pagination-row">
                <span className="muted" style={{ fontSize: "0.82rem" }}>
                  Rows {preview.offset + 1}–{Math.min(preview.offset + preview.rows.length, preview.total_rows)} of{" "}
                  {preview.total_rows.toLocaleString()}
                </span>
                <div style={{ display: "flex", gap: "0.4rem" }}>
                  <button
                    type="button"
                    className="btn-outline btn-sm"
                    disabled={preview.offset === 0 || previewLoading}
                    onClick={() => onPreviewPage(Math.max(0, preview.offset - preview.limit))}
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    className="btn-outline btn-sm"
                    disabled={preview.offset + preview.limit >= preview.total_rows || previewLoading}
                    onClick={() => onPreviewPage(preview.offset + preview.limit)}
                  >
                    Next
                  </button>
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </section>
  );
}
