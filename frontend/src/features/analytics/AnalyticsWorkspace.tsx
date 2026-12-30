import { useCallback, useEffect, useRef, useState } from "react";

import { MagicBento } from "../../components/MagicBento";
import { WorkspaceMenubar, type WorkspaceMenuItem } from "../../components/WorkspaceMenubar";
import { AnalyticsApiError, type AnalyticsApiClient } from "../../services/analyticsApi";
import type {
  AnalyticsPrincipalInfo,
  AnalyticsQueryResponse,
  DatasetDetail,
  DatasetSummary,
  OperationsMetricsResponse,
  QueryHistoryItem,
} from "../../types/analytics";
import { AnalyticsQueryPanel } from "./AnalyticsQueryPanel";
import {
  applyDatasetLoaded,
  applyDatasetLoadFailed,
  applyPreviewLoaded,
  applyUploadedDatasetSelection,
  beginDatasetSelection,
  clearDeletedDatasetSelection,
  initialDatasetSelection,
  type DatasetSelectionState,
} from "./analyticsUtils";
import { DatasetManagerPanel } from "./DatasetManagerPanel";
import { DatasetProfilePanel } from "./DatasetProfilePanel";
import { DatasetUploadCard } from "./DatasetUploadCard";
import { QueryHistoryPanel } from "./QueryHistoryPanel";
import { RequestActivityCard } from "./RequestActivityCard";

interface AnalyticsWorkspaceProps {
  client: AnalyticsApiClient;
  isActive?: boolean;
  onUnauthorized: () => void;
}

type AnalyticsMenuTab = "overview" | "datasets" | "ask" | "history";

export function AnalyticsWorkspace({
  client,
  isActive = true,
  onUnauthorized,
}: AnalyticsWorkspaceProps) {
  const [principal, setPrincipal] = useState<AnalyticsPrincipalInfo | null>(null);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [listLoading, setListLoading] = useState(false);
  const [globalError, setGlobalError] = useState<string | null>(null);

  const [selection, setSelection] = useState<DatasetSelectionState>(initialDatasetSelection);
  const [previewLoading, setPreviewLoading] = useState(false);
  const selectionSeqRef = useRef(0);

  const [activeView, setActiveView] = useState<AnalyticsMenuTab>("overview");
  const [queryRunning, setQueryRunning] = useState(false);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [latestResult, setLatestResult] = useState<AnalyticsQueryResponse | null>(null);

  const [history, setHistory] = useState<QueryHistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  const [opsMetrics, setOpsMetrics] = useState<OperationsMetricsResponse | null>(null);
  const [opsLoading, setOpsLoading] = useState(false);
  const [opsError, setOpsError] = useState<string | null>(null);

  const { selectedId, selectedDetail, activeSheet, activeProfile, preview } = selection;

  const handleApiError = useCallback(
    (err: unknown, fallback: string) => {
      if (err instanceof AnalyticsApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setGlobalError(err instanceof Error ? err.message : fallback);
    },
    [onUnauthorized]
  );

  const refreshHistory = useCallback(
    async (datasetId: string) => {
      setHistoryLoading(true);
      try {
        const res = await client.listQueries(datasetId, { limit: 50 });
        setHistory(res.items);
      } catch (err) {
        handleApiError(err, "Failed to load query history.");
      } finally {
        setHistoryLoading(false);
      }
    },
    [client, handleApiError]
  );

  const selectDataset = useCallback(
    async (datasetId: string, sheetOverride?: string) => {
      const requestSeq = selectionSeqRef.current + 1;
      selectionSeqRef.current = requestSeq;

      setSelection((prev) => beginDatasetSelection(prev, datasetId, sheetOverride));
      setQueryError(null);
      setLatestResult(null);
      setPreviewLoading(true);
      try {
        const detail = await client.getDataset(datasetId, sheetOverride);
        if (selectionSeqRef.current !== requestSeq) {
          return;
        }
        setSelection((prev) => applyDatasetLoaded(prev, detail));
        await refreshHistory(datasetId);
      } catch (err) {
        if (selectionSeqRef.current !== requestSeq) {
          return;
        }
        setSelection((prev) => applyDatasetLoadFailed(prev, datasetId, sheetOverride));
        handleApiError(err, "Failed to load dataset details.");
      } finally {
        if (selectionSeqRef.current === requestSeq) {
          setPreviewLoading(false);
        }
      }
    },
    [client, handleApiError, refreshHistory]
  );

  const loadDatasets = useCallback(async () => {
    setListLoading(true);
    setGlobalError(null);
    try {
      const [me, listRes] = await Promise.all([
        client.getPrincipal(),
        client.listDatasets({ limit: 50 }),
      ]);
      setPrincipal(me);
      setDatasets(listRes.items);
      if (listRes.items.length > 0 && !selectedId) {
        void selectDataset(listRes.items[0].id);
      }
    } catch (err) {
      handleApiError(err, "Failed to load analytics workspace.");
    } finally {
      setListLoading(false);
    }
  }, [client, handleApiError, selectDataset, selectedId]);

  const refreshOpsMetrics = useCallback(async () => {
    setOpsLoading(true);
    setOpsError(null);
    try {
      const data = await client.getOperationsMetrics();
      setOpsMetrics(data);
    } catch (err) {
      if (err instanceof AnalyticsApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setOpsError(err instanceof Error ? err.message : "Failed to load request metrics.");
    } finally {
      setOpsLoading(false);
    }
  }, [client, onUnauthorized]);

  useEffect(() => {
    if (isActive) {
      void refreshOpsMetrics();
    }
  }, [isActive, refreshOpsMetrics]);

  useEffect(() => {
    void loadDatasets();
    // Initial workspace load runs once per mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleUploaded(created: DatasetDetail) {
    selectionSeqRef.current += 1;
    setDatasets((prev) => [created, ...prev.filter((d) => d.id !== created.id)]);
    setSelection(applyUploadedDatasetSelection(created));
    setLatestResult(null);
    setHistory([]);
    setActiveView("datasets");
  }

  async function handleDelete(datasetId: string) {
    try {
      await client.deleteDataset(datasetId);
      setDatasets((prev) => prev.filter((d) => d.id !== datasetId));
      if (selectedId === datasetId) {
        selectionSeqRef.current += 1;
        setSelection((prev) => clearDeletedDatasetSelection(prev, datasetId));
        setLatestResult(null);
        setHistory([]);
      }
    } catch (err) {
      handleApiError(err, "Failed to delete dataset.");
    }
  }

  async function handlePreviewPage(offset: number) {
    if (!selectedId) return;
    const targetDatasetId = selectedId;
    const targetSheet = activeSheet;
    const requestSeq = selectionSeqRef.current;
    setPreviewLoading(true);
    try {
      const res = await client.getPreview(targetDatasetId, {
        offset,
        limit: preview?.limit ?? 25,
        sheetName: targetSheet ?? undefined,
      });
      if (selectionSeqRef.current !== requestSeq) {
        return;
      }
      setSelection((prev) => applyPreviewLoaded(prev, targetDatasetId, res));
    } catch (err) {
      handleApiError(err, "Failed to paginate preview.");
    } finally {
      if (selectionSeqRef.current === requestSeq) {
        setPreviewLoading(false);
      }
    }
  }

  async function handleRunQuery(question: string) {
    if (!selectedId) return;
    setQueryRunning(true);
    setQueryError(null);
    try {
      const res = await client.runQuery(selectedId, {
        question,
        sheet_name: activeSheet ?? undefined,
      });
      setLatestResult(res);
      void refreshHistory(selectedId);
      void refreshOpsMetrics();
    } catch (err) {
      if (err instanceof AnalyticsApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setQueryError(err instanceof Error ? err.message : "Query execution failed.");
    } finally {
      setQueryRunning(false);
    }
  }

  async function handleSelectHistoryQuery(queryId: string) {
    if (!selectedId) return;
    try {
      const detail = await client.getQueryDetail(selectedId, queryId);
      if (detail.result) {
        setLatestResult(detail.result);
        setActiveView("ask");
      }
    } catch (err) {
      handleApiError(err, "Failed to load saved query result.");
    }
  }

  async function handleExportCsv(queryId: string) {
    if (!selectedId) return;
    const { filename, blob } = await client.exportQueryCsv(selectedId, queryId);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    URL.revokeObjectURL(url);
  }

  const menuItems: Array<WorkspaceMenuItem<AnalyticsMenuTab>> = [
    {
      id: "overview",
      label: "Overview",
      icon: (
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <rect x="3" y="3" width="7" height="7" rx="1" />
          <rect x="14" y="3" width="7" height="7" rx="1" />
          <rect x="3" y="14" width="7" height="7" rx="1" />
          <rect x="14" y="14" width="7" height="7" rx="1" />
        </svg>
      ),
    },
    {
      id: "datasets",
      label: "Upload & Dataset Overview",
      badge: datasets.length,
      badgeTone: datasets.length > 0 ? "accent" : "neutral",
      icon: (
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
          <polyline points="17 8 12 3 7 8" />
          <line x1="12" y1="3" x2="12" y2="15" />
        </svg>
      ),
    },
    {
      id: "ask",
      label: "Ask Your Dataset",
      icon: (
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
        </svg>
      ),
    },
    {
      id: "history",
      label: "Query History",
      badge: history.length,
      badgeTone: history.length > 0 ? "ok" : "neutral",
      icon: (
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <circle cx="12" cy="12" r="9" />
          <polyline points="12 7 12 12 15 15" />
        </svg>
      ),
    },
  ];

  function renderDatasetContextBar() {
    return (
      <section className="card workspace-context-bar" aria-label="Active dataset context">
        <div className="workspace-context-bar__fields">
          <div className="workspace-context-bar__field">
            <label htmlFor="analytics-active-dataset">Active dataset</label>
            <select
              id="analytics-active-dataset"
              value={selectedId ?? ""}
              disabled={datasets.length === 0}
              onChange={(event) => {
                if (event.target.value) void selectDataset(event.target.value);
              }}
            >
              {datasets.length === 0 ? (
                <option value="">No datasets uploaded yet</option>
              ) : (
                datasets.map((ds) => (
                  <option key={ds.id} value={ds.id}>
                    {ds.original_filename} ({ds.row_count} rows · {ds.column_count} cols)
                  </option>
                ))
              )}
            </select>
          </div>
          {selectedDetail && selectedDetail.available_sheets.length > 1 && (
            <div className="workspace-context-bar__field" style={{ maxWidth: "240px" }}>
              <label htmlFor="analytics-active-sheet">Worksheet</label>
              <select
                id="analytics-active-sheet"
                value={activeSheet ?? ""}
                onChange={(event) => selectedId && void selectDataset(selectedId, event.target.value)}
              >
                {selectedDetail.available_sheets.map((sheet) => (
                  <option key={sheet} value={sheet}>
                    {sheet}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
        <div className="row" style={{ gap: "0.5rem" }}>
          {selectedDetail && activeProfile && (
            <span className="muted mono" style={{ fontSize: "0.78rem" }}>
              {activeProfile.row_count.toLocaleString()} rows · {activeProfile.column_count} cols
            </span>
          )}
          <button
            type="button"
            className="btn-outline btn-sm"
            onClick={() => setActiveView("datasets")}
          >
            Upload / manage datasets
          </button>
        </div>
      </section>
    );
  }

  return (
    <div className="analytics-workspace">
      <WorkspaceMenubar
        items={menuItems}
        activeId={activeView}
        onChange={setActiveView}
        ariaLabel="Analytics Agent sections"
        trailing={
          selectedDetail ? (
            <span className="badge badge-info" title={selectedDetail.original_filename}>
              Active: {selectedDetail.original_filename.length > 26
                ? `${selectedDetail.original_filename.slice(0, 24)}…`
                : selectedDetail.original_filename}
            </span>
          ) : undefined
        }
      />

      {globalError && (
        <div role="alert" className="banner banner-error">
          {globalError}
        </div>
      )}

      {activeView === "overview" && (
        <div className="stack">
          <RequestActivityCard
            metrics={opsMetrics}
            loading={opsLoading}
            error={opsError}
            onRefresh={() => void refreshOpsMetrics()}
          />

          <section className="card stack">
            <div className="row space-between">
              <div>
                <h3 style={{ margin: 0 }}>Quick Workspace Navigation</h3>
                <p className="muted" style={{ margin: "0.15rem 0 0", fontSize: "0.86rem" }}>
                  Jump directly to dataset uploads, profiling, natural-language queries, or saved history.
                </p>
              </div>
            </div>
            <MagicBento
              columns={3}
              minCellWidth={220}
              rowHeight="auto"
              gap={12}
              radius={14}
              theme="light"
              glowColor="#0f766e"
              enableBorderGlow
              enableSpotlight
              spotlightRadius={240}
              enableTilt
              clickEffect
              intro={false}
              ariaLabel="Analytics quick navigation"
              items={[
                {
                  id: "quick-datasets",
                  label: "Upload & Overview",
                  title: `${datasets.length} Workspace Dataset${datasets.length === 1 ? "" : "s"}`,
                  description: selectedDetail
                    ? `Active: ${selectedDetail.original_filename}. Upload CSV/XLSX, preview rows, and review profiles.`
                    : "Upload CSV or Excel files to inspect types, missing cells, duplicates, and worksheets.",
                  glowColor: "#0f766e",
                  onClick: () => setActiveView("datasets"),
                },
                {
                  id: "quick-ask",
                  label: "Natural-Language SQL/Pandas",
                  title: "Ask Your Dataset",
                  description:
                    "Run safe, sandboxed KPI, trend, ranking, and chart queries with full column provenance.",
                  glowColor: "#0e7490",
                  onClick: () => setActiveView("ask"),
                },
                {
                  id: "quick-history",
                  label: "Saved Results",
                  title: `${history.length} Query History Item${history.length === 1 ? "" : "s"}`,
                  description:
                    "Re-open previous calculations, inspect validated JSON plans, or export safe CSVs.",
                  glowColor: "#1d4ed8",
                  onClick: () => setActiveView("history"),
                },
              ]}
            />
          </section>
        </div>
      )}

      {activeView === "datasets" && (
        <div className="analytics-grid">
          <div className="analytics-sidebar">
            <DatasetUploadCard
              client={client}
              canUpload={principal?.can_upload_datasets ?? false}
              onUploaded={handleUploaded}
              onUnauthorized={onUnauthorized}
            />
            <DatasetManagerPanel
              datasets={datasets}
              selectedId={selectedId}
              selectedDetail={selectedDetail}
              preview={preview}
              previewLoading={previewLoading}
              loading={listLoading}
              canDelete={principal?.can_delete_datasets ?? false}
              activeSheet={activeSheet}
              onSelect={(id) => void selectDataset(id)}
              onDelete={handleDelete}
              onRefresh={() => void loadDatasets()}
              onChangeSheet={(sheet) => selectedId && void selectDataset(selectedId, sheet)}
              onPreviewPage={(offset) => void handlePreviewPage(offset)}
            />
          </div>

          <div className="analytics-main">
            {!selectedDetail || !activeProfile ? (
              <section className="card stack">
                <div>
                  <h2 style={{ marginBlockEnd: "0.25rem" }}>Dataset Overview</h2>
                  <p className="muted" style={{ margin: 0 }}>
                    Select an uploaded dataset on the left (or upload a CSV/XLSX file) to inspect
                    its schema profile, missing values, duplicates, and column statistics.
                  </p>
                </div>
                <MagicBento
                  columns={2}
                  rowHeight="auto"
                  gap={12}
                  radius={14}
                  theme="light"
                  glowColor="#0f766e"
                  enableBorderGlow
                  enableSpotlight
                  spotlightRadius={260}
                  enableStars
                  particleCount={14}
                  enableTilt
                  enableMagnetism
                  clickEffect
                  intro={false}
                  ariaLabel="Analytics Agent capabilities"
                  items={[
                    {
                      id: "cap-profile",
                      label: "Ingestion",
                      title: "CSV & Excel Profiling",
                      description:
                        "Automatic schema detection, worksheet switching, missing-value and duplicate checks.",
                      glowColor: "#0f766e",
                    },
                    {
                      id: "cap-sandbox",
                      label: "Security",
                      title: "Sandboxed Execution",
                      description:
                        "Validated JSON analysis plans run via allowlisted pandas ops — arbitrary code is never executed.",
                      glowColor: "#047857",
                    },
                    {
                      id: "cap-nl",
                      label: "Planning",
                      title: "Natural-Language Queries",
                      description:
                        "Ask KPI, comparison, correlation, anomaly, or trend questions in plain English with full provenance.",
                      glowColor: "#0e7490",
                    },
                    {
                      id: "cap-export",
                      label: "Visuals",
                      title: "Interactive Charts & Safe CSV",
                      description:
                        "Bar, line, scatter, histogram, and pie visualizations backed directly by calculated rows.",
                      glowColor: "#1d4ed8",
                    },
                  ]}
                />
              </section>
            ) : (
              <div className="stack">
                <div className="row space-between">
                  <span className="muted" style={{ fontSize: "0.86rem" }}>
                    Viewing profile for <strong>{selectedDetail.original_filename}</strong>
                  </span>
                  <div className="row" style={{ gap: "0.5rem" }}>
                    <button
                      type="button"
                      className="btn-outline btn-sm"
                      onClick={() => setActiveView("history")}
                    >
                      Query History ({history.length})
                    </button>
                    <button
                      type="button"
                      className="btn-primary btn-sm"
                      onClick={() => setActiveView("ask")}
                    >
                      Ask this dataset →
                    </button>
                  </div>
                </div>
                <DatasetProfilePanel
                  profile={activeProfile}
                  filename={selectedDetail.original_filename}
                />
              </div>
            )}
          </div>
        </div>
      )}

      {activeView === "ask" && (
        <div className="stack">
          {renderDatasetContextBar()}
          {!selectedDetail || !activeProfile ? (
            <section className="card stack">
              <h2 style={{ margin: 0 }}>Ask Your Dataset</h2>
              <p className="muted" style={{ margin: 0 }}>
                Upload or select a CSV/XLSX dataset first to start asking natural-language
                analytics questions and generating interactive charts.
              </p>
              <div>
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => setActiveView("datasets")}
                >
                  Go to Upload &amp; Dataset Overview
                </button>
              </div>
            </section>
          ) : (
            <AnalyticsQueryPanel
              profile={activeProfile}
              canQuery={principal?.can_query_datasets ?? false}
              running={queryRunning}
              error={queryError}
              result={latestResult}
              onRunQuery={handleRunQuery}
              onExportCsv={handleExportCsv}
            />
          )}
        </div>
      )}

      {activeView === "history" && (
        <div className="stack">
          {renderDatasetContextBar()}
          {!selectedDetail ? (
            <section className="card stack">
              <h2 style={{ margin: 0 }}>Query History</h2>
              <p className="muted" style={{ margin: 0 }}>
                Select an uploaded dataset to browse its saved queries, validated JSON plans, and
                CSV exports.
              </p>
              <div>
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => setActiveView("datasets")}
                >
                  Go to Upload &amp; Dataset Overview
                </button>
              </div>
            </section>
          ) : (
            <QueryHistoryPanel
              items={history}
              loading={historyLoading}
              onSelectQuery={(qid) => void handleSelectHistoryQuery(qid)}
              onRefresh={() => selectedId && void refreshHistory(selectedId)}
            />
          )}
        </div>
      )}
    </div>
  );
}
