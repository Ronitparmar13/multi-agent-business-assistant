import { useCallback, useEffect, useRef, useState } from "react";

import { AnalyticsApiError, type AnalyticsApiClient } from "../../services/analyticsApi";
import type {
  AnalyticsPrincipalInfo,
  AnalyticsQueryResponse,
  DatasetDetail,
  DatasetSummary,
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

interface AnalyticsWorkspaceProps {
  client: AnalyticsApiClient;
  onUnauthorized: () => void;
}

type WorkspaceTab = "ask" | "profile" | "history";

export function AnalyticsWorkspace({ client, onUnauthorized }: AnalyticsWorkspaceProps) {
  const [principal, setPrincipal] = useState<AnalyticsPrincipalInfo | null>(null);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [listLoading, setListLoading] = useState(false);
  const [globalError, setGlobalError] = useState<string | null>(null);

  const [selection, setSelection] = useState<DatasetSelectionState>(initialDatasetSelection);
  const [previewLoading, setPreviewLoading] = useState(false);
  const selectionSeqRef = useRef(0);

  const [activeTab, setActiveTab] = useState<WorkspaceTab>("ask");
  const [queryRunning, setQueryRunning] = useState(false);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [latestResult, setLatestResult] = useState<AnalyticsQueryResponse | null>(null);

  const [history, setHistory] = useState<QueryHistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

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
    setActiveTab("ask");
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
        setActiveTab("ask");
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

  return (
    <div className="analytics-workspace">
      {globalError && (
        <div role="alert" className="banner banner-error">
          {globalError}
        </div>
      )}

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
            <section className="card">
              <h2>Analytics Workspace</h2>
              <p className="muted">
                Select an uploaded dataset on the left (or upload a CSV/XLSX file) to inspect its
                profile, ask natural-language questions, generate charts, and review query history.
              </p>
            </section>
          ) : (
            <>
              <nav className="subtab-bar" aria-label="Analytics views">
                <button
                  type="button"
                  className={`subtab-btn ${activeTab === "ask" ? "subtab-active" : ""}`}
                  onClick={() => setActiveTab("ask")}
                >
                  Ask & Results
                </button>
                <button
                  type="button"
                  className={`subtab-btn ${activeTab === "profile" ? "subtab-active" : ""}`}
                  onClick={() => setActiveTab("profile")}
                >
                  Dataset Profile
                </button>
                <button
                  type="button"
                  className={`subtab-btn ${activeTab === "history" ? "subtab-active" : ""}`}
                  onClick={() => setActiveTab("history")}
                >
                  Query History ({history.length})
                </button>
              </nav>

              {activeTab === "ask" && (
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

              {activeTab === "profile" && (
                <DatasetProfilePanel
                  profile={activeProfile}
                  filename={selectedDetail.original_filename}
                />
              )}

              {activeTab === "history" && (
                <QueryHistoryPanel
                  items={history}
                  loading={historyLoading}
                  onSelectQuery={(qid) => void handleSelectHistoryQuery(qid)}
                  onRefresh={() => selectedId && void refreshHistory(selectedId)}
                />
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
