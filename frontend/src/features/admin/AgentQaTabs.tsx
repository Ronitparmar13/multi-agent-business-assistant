import { useRef, useState, type FormEvent } from "react";

import { SafeMarkdown } from "../../components/SafeMarkdown";
import { AnalyticsResultsPanel } from "../analytics/AnalyticsResultsPanel";
import { DatasetProfilePanel } from "../analytics/DatasetProfilePanel";
import type { AdminQaApiClient } from "../../services/adminQaApi";
import type { AnalyticsApiClient } from "../../services/analyticsApi";
import { ChatApiError, type ChatApiClient } from "../../services/chatApi";
import type { SalesApiClient } from "../../services/salesApi";
import type {
  QACheckResult,
  SalesExtractPreviewResponse,
  SyntheticDatasetItem,
} from "../../types/adminQa";
import type { AnalyticsQueryResponse, DatasetProfile } from "../../types/analytics";
import type { AgentResult } from "../../types/chat";
import { triggerTextDownload } from "./qaReport";
import {
  ANALYTICS_QA_QUESTIONS,
  SALES_SAMPLE_CONVERSATIONS,
  SUPPORT_TEST_QUESTIONS,
} from "./qaScenarios";

/* ---------------- Support QA Tab ---------------- */

export function SupportQaTab({
  chatClient,
  onUnauthorized,
  onRecordRun,
}: {
  chatClient: ChatApiClient;
  onUnauthorized: () => void;
  onRecordRun: (suite: string, results: QACheckResult[]) => void;
}) {
  const [question, setQuestion] = useState(SUPPORT_TEST_QUESTIONS[0].query);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [call, setCall] = useState<{
    result: AgentResult;
    requestId: string | null;
    durationMs: number;
  } | null>(null);

  async function runSupportQuery(raw: string, label = "Custom Support question") {
    const q = raw.trim();
    if (!q || loading) return;
    setLoading(true);
    setError(null);
    setQuestion(q);
    try {
      const resp = await chatClient.sendMessage({ query: q });
      setCall(resp);
      const passed = resp.result.selected_agent === "support" && !resp.result.handoff_required;
      onRecordRun(`Support: ${label}`, [
        {
          id: `sup-${Date.now()}`,
          category: "support",
          name: label,
          status: passed ? "pass" : "fail",
          duration_ms: resp.durationMs,
          expected: "selected_agent=support, grounded answer with citations",
          actual: `agent=${resp.result.selected_agent}, citations=${resp.result.citations.length}`,
          detail: resp.result.answer.slice(0, 180),
          request_id: resp.requestId,
          responsePayload: resp.result,
        },
      ]);
    } catch (err) {
      if (err instanceof ChatApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : "Support test failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="stack">
      <section className="card">
        <h3>Support RAG Agent Testing</h3>
        <p className="muted">
          Routes questions through <span className="mono">POST /api/v1/chat/messages</span>,
          verifying Support selection, NovaTech document citations, and honest not-found handling.
        </p>
        <div className="chip-row" style={{ marginBlockEnd: "0.8rem" }}>
          {SUPPORT_TEST_QUESTIONS.map((item) => (
            <button
              key={item.id}
              type="button"
              className="chip-btn"
              disabled={loading}
              onClick={() => void runSupportQuery(item.query, item.label)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <form
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void runSupportQuery(question);
          }}
          className="stack"
        >
          <div className="field" style={{ marginBlockEnd: 0 }}>
            <label htmlFor="qa-support-input">Support test question</label>
            <textarea
              id="qa-support-input"
              rows={2}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
            />
          </div>
          <div className="row">
            <button type="submit" className="btn-primary btn-sm" disabled={loading || !question.trim()}>
              {loading ? "Querying Support RAG..." : "Run via unified Router"}
            </button>
          </div>
        </form>
        {error && <div className="banner banner-error" style={{ marginBlockStart: "0.75rem" }}>{error}</div>}
      </section>

      {call && (
        <section className="card">
          <div className="row space-between">
            <div className="row">
              <span className={`badge agent-badge-${call.result.selected_agent}`}>
                selected: {call.result.selected_agent}
              </span>
              <span className="badge badge-info">
                {call.result.citations.length} citations
              </span>
              <span className="muted mono">{call.durationMs} ms</span>
              {call.requestId && <span className="muted mono">req:{call.requestId.slice(0, 8)}</span>}
            </div>
          </div>
          <div style={{ margin: "0.75rem 0" }}>
            <SafeMarkdown text={call.result.answer || call.result.handoff_reason || ""} />
          </div>
          {call.result.citations.length > 0 ? (
            <div className="table-wrapper" tabIndex={0}>
              <table>
                <caption>Support citations</caption>
                <thead>
                  <tr>
                    <th>Document</th>
                    <th>Page</th>
                    <th>Chunk</th>
                    <th>Excerpt</th>
                  </tr>
                </thead>
                <tbody>
                  {call.result.citations.map((cit, i) => (
                    <tr key={`${cit.source}-${i}`}>
                      <td><strong>{cit.source}</strong></td>
                      <td className="mono">{cit.page ?? "—"}</td>
                      <td className="mono">{cit.chunk_id ?? "—"}</td>
                      <td className="muted" style={{ fontSize: "0.84rem" }}>{cit.quote ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="banner banner-warn">
              No citations returned. Verify whether the question is outside the Support documents.
            </div>
          )}
        </section>
      )}
    </div>
  );
}

/* ---------------- Sales QA Tab ---------------- */

export function SalesQaTab({
  adminClient,
  salesClient,
  smtpIsLocalSandbox,
  onUnauthorized,
  onRecordRun,
}: {
  adminClient: AdminQaApiClient;
  salesClient: SalesApiClient;
  smtpIsLocalSandbox: boolean;
  onUnauthorized: () => void;
  onRecordRun: (suite: string, results: QACheckResult[]) => void;
}) {
  const [query, setQuery] = useState(SALES_SAMPLE_CONVERSATIONS[0].query);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<SalesExtractPreviewResponse | null>(null);
  const [persistMessage, setPersistMessage] = useState<string | null>(null);
  const confirmDialogRef = useRef<HTMLDialogElement | null>(null);

  async function runPreview(raw = query) {
    const q = raw.trim();
    if (!q || loading) return;
    setLoading(true);
    setError(null);
    setPersistMessage(null);
    setQuery(q);
    try {
      const resp = await adminClient.previewSalesExtraction(q);
      setPreview(resp);
      onRecordRun("Sales: Extraction Preview (non-destructive)", [
        {
          id: `sales-prev-${Date.now()}`,
          category: "sales",
          name: "Lead extraction & dual scoring preview",
          status: resp.extraction_status === "success" ? "pass" : "fail",
          duration_ms: resp.duration_ms,
          expected: "Validated lead extraction, completeness & qualification scores, 0 DB writes",
          actual: `status=${resp.extraction_status}, completeness=${resp.completeness_score}, qualification=${resp.qualification_score}`,
          detail: resp.note,
          responsePayload: resp,
        },
      ]);
    } catch (err) {
      if ((err as { status?: number })?.status === 401) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : "Sales preview failed.");
    } finally {
      setLoading(false);
    }
  }

  async function handleConfirmPersistLead() {
    confirmDialogRef.current?.close();
    setLoading(true);
    setError(null);
    setPersistMessage(null);
    try {
      const created = await salesClient.createLead({
        query,
        source: "admin_qa_test",
        idempotency_key: `qa-${Date.now()}`,
      });
      setPersistMessage(
        `Outcome: ${created.outcome}` +
          (created.lead ? ` · Lead ID: ${created.lead.id} (status: ${created.lead.status})` : "")
      );
      onRecordRun("Sales: Persistent Lead API Test", [
        {
          id: `sales-persist-${Date.now()}`,
          category: "sales",
          name: "Persist synthetic QA lead via Sales API",
          status: created.outcome === "persisted" || created.outcome === "duplicate" ? "pass" : "fail",
          duration_ms: 0,
          expected: "Lead validated and persisted with source=admin_qa_test",
          actual: `outcome=${created.outcome}, lead_id=${created.lead?.id ?? "none"}`,
          detail: created.reason ?? "",
        },
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to persist test lead.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="stack">
      <section className="card">
        <h3>Sales Agent Testing (Non-destructive Preview Default)</h3>
        <p className="muted">
          Extracts lead fields and computes separate completeness and evidence-backed qualification
          scores with <strong>zero database writes</strong>. Uses fictional sample data only.
        </p>
        <div className="chip-row" style={{ marginBlockEnd: "0.8rem" }}>
          {SALES_SAMPLE_CONVERSATIONS.map((item) => (
            <button
              key={item.id}
              type="button"
              className="chip-btn"
              disabled={loading}
              onClick={() => void runPreview(item.query)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <form
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void runPreview();
          }}
          className="stack"
        >
          <div className="field" style={{ marginBlockEnd: 0 }}>
            <label htmlFor="qa-sales-input">Customer conversation</label>
            <textarea
              id="qa-sales-input"
              rows={3}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <div className="row">
            <button type="submit" className="btn-primary btn-sm" disabled={loading || !query.trim()}>
              {loading ? "Extracting..." : "Run extraction preview"}
            </button>
            <button
              type="button"
              className="btn-outline btn-sm"
              disabled={loading || !query.trim()}
              onClick={() => confirmDialogRef.current?.showModal()}
            >
              Persist as QA test lead…
            </button>
            <span className={`badge ${smtpIsLocalSandbox ? "badge-ok" : "badge-warn"}`}>
              {smtpIsLocalSandbox ? "SMTP: Local Mailpit Sandbox" : "SMTP: Send tests disabled"}
            </span>
          </div>
        </form>
        {error && <div className="banner banner-error" style={{ marginBlockStart: "0.75rem" }}>{error}</div>}
        {persistMessage && <div className="banner banner-info" style={{ marginBlockStart: "0.75rem" }}>{persistMessage}</div>}
      </section>

      {preview && (
        <section className="card stack">
          <div className="scores-grid">
            <div className="score-tile">
              <span className="kpi-label">Data Completeness ({preview.completeness_rubric_version})</span>
              <div className="score-value">{preview.completeness_score}/100</div>
              <span className="muted">Missing: {preview.missing_fields.join(", ") || "none"}</span>
            </div>
            <div className="score-tile">
              <span className="kpi-label">Qualification ({preview.qualification_rubric_version})</span>
              <div className="score-value">{preview.qualification_score}/100</div>
              <span className="muted">auto_qualified: {String(preview.auto_qualified)}</span>
            </div>
          </div>

          <div className="table-wrapper" tabIndex={0}>
            <table>
              <caption>Extracted lead fields and evidence</caption>
              <thead>
                <tr>
                  <th>Field</th>
                  <th>Extracted value</th>
                  <th>Evidence quote</th>
                  <th>Status / rejection</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(preview.fields).map(([field, val]) => (
                  <tr key={field}>
                    <td className="mono">{field}</td>
                    <td>{val ?? <span className="muted">—</span>}</td>
                    <td className="muted">{preview.evidence[field] ?? "—"}</td>
                    <td>
                      {preview.rejected_fields[field] ? (
                        <span className="badge badge-failed">{preview.rejected_fields[field]}</span>
                      ) : val ? (
                        <span className="badge badge-ok">accepted</span>
                      ) : (
                        <span className="badge badge-neutral">missing</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <dialog ref={confirmDialogRef} className="confirm-dialog" aria-labelledby="persist-lead-title">
        <h3 id="persist-lead-title">Confirm Persistent QA Lead Write</h3>
        <p className="muted">
          This will create a real record in the current workspace&apos;s <span className="mono">leads</span> table
          with <span className="mono">source=&quot;admin_qa_test&quot;</span>. Proceed only if you intend to
          persist this fictional test lead.
        </p>
        <div className="row" style={{ justifyContent: "flex-end", marginBlockStart: "1rem" }}>
          <button type="button" className="btn-outline btn-sm" onClick={() => confirmDialogRef.current?.close()}>
            Cancel
          </button>
          <button type="button" className="btn-primary btn-sm" onClick={() => void handleConfirmPersistLead()}>
            Confirm &amp; persist
          </button>
        </div>
      </dialog>
    </div>
  );
}

/* ---------------- Analytics QA Tab ---------------- */

export function AnalyticsQaTab({
  adminClient,
  analyticsClient,
  onUnauthorized,
  onDatasetsChanged,
  onRecordRun,
}: {
  adminClient: AdminQaApiClient;
  analyticsClient: AnalyticsApiClient;
  onUnauthorized: () => void;
  onDatasetsChanged: () => void;
  onRecordRun: (suite: string, results: QACheckResult[]) => void;
}) {
  const [fixtures, setFixtures] = useState<SyntheticDatasetItem[] | null>(null);
  const [loadingFixtures, setLoadingFixtures] = useState(false);
  const [createdDatasetIds, setCreatedDatasetIds] = useState<string[]>([]);
  const [activeDatasetId, setActiveDatasetId] = useState<string | null>(null);
  const [activeFilename, setActiveFilename] = useState<string>("");
  const [activeProfile, setActiveProfile] = useState<DatasetProfile | null>(null);
  const [queryResult, setQueryResult] = useState<AnalyticsQueryResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pendingUpload, setPendingUpload] = useState<SyntheticDatasetItem | null>(null);
  const uploadDialogRef = useRef<HTMLDialogElement | null>(null);

  async function loadFixtures() {
    setLoadingFixtures(true);
    setError(null);
    try {
      const res = await adminClient.listSyntheticDatasets();
      setFixtures(res.items);
    } catch (err) {
      if ((err as { status?: number })?.status === 401) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load synthetic fixtures.");
    } finally {
      setLoadingFixtures(false);
    }
  }

  async function confirmUploadFixture() {
    const fixture = pendingUpload;
    uploadDialogRef.current?.close();
    setPendingUpload(null);
    if (!fixture) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const file = new File([fixture.csv_content], fixture.filename, { type: "text/csv" });
      const uploaded = await analyticsClient.uploadDataset(file);
      setCreatedDatasetIds((prev) => [...prev, uploaded.id]);
      setActiveDatasetId(uploaded.id);
      setActiveFilename(uploaded.original_filename);
      setQueryResult(null);
      const profileResp = await analyticsClient.getProfile(uploaded.id);
      setActiveProfile(profileResp.profile);
      setNotice(`Uploaded synthetic dataset ${fixture.filename} (ID: ${uploaded.id}).`);
      onDatasetsChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setBusy(false);
    }
  }

  async function runQuestion(label: string, query: string) {
    if (!activeDatasetId || busy) return;
    setBusy(true);
    setError(null);
    const started = performance.now();
    try {
      const res = await analyticsClient.runQuery(activeDatasetId, { question: query });
      setQueryResult(res);
      onRecordRun(`Analytics: ${label}`, [
        {
          id: `an-${Date.now()}`,
          category: "analytics",
          name: label,
          status:
            label === "Invalid column" || label === "Unsupported request" || label === "Unsafe code rejection"
              ? res.status !== "success"
                ? "pass"
                : "fail"
              : res.status === "success"
                ? "pass"
                : "fail",
          duration_ms: Math.max(0, Math.round(performance.now() - started)),
          expected:
            label === "Invalid column" || label === "Unsupported request" || label === "Unsafe code rejection"
              ? "Safely rejected / clarification requested"
              : "status=success with grounded sandbox calculation",
          actual: `status=${res.status}, rows=${res.table?.rows.length ?? 0}`,
          detail: res.summary.slice(0, 180),
        },
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Analytics query failed.");
    } finally {
      setBusy(false);
    }
  }

  async function cleanupSyntheticDatasets() {
    if (createdDatasetIds.length === 0) return;
    setBusy(true);
    setError(null);
    let removed = 0;
    const remaining: string[] = [];
    for (const id of createdDatasetIds) {
      try {
        await analyticsClient.deleteDataset(id);
        removed += 1;
      } catch {
        remaining.push(id);
      }
    }
    setCreatedDatasetIds(remaining);
    if (activeDatasetId && !remaining.includes(activeDatasetId)) {
      setActiveDatasetId(null);
      setActiveProfile(null);
      setQueryResult(null);
      setActiveFilename("");
    }
    setNotice(`Cleaned up ${removed} session-uploaded synthetic dataset(s).`);
    onDatasetsChanged();
    setBusy(false);
  }

  return (
    <div className="stack">
      <section className="card">
        <div className="row space-between">
          <div>
            <h3 style={{ marginBlockEnd: "0.2rem" }}>Analytics Agent Testing</h3>
            <p className="muted" style={{ margin: 0 }}>
              Upload clearly fictional CSV fixtures into the workspace sandbox, verify profiling,
              queries, charts, exports, and safe rejection — then clean up only the datasets
              uploaded during this session.
            </p>
          </div>
          <div className="row">
            <button type="button" className="btn-primary btn-sm" onClick={() => void loadFixtures()} disabled={loadingFixtures}>
              {loadingFixtures ? "Loading..." : fixtures ? "Refresh fixtures" : "Load synthetic fixtures"}
            </button>
            {createdDatasetIds.length > 0 && (
              <button
                type="button"
                className="btn-danger btn-sm"
                disabled={busy}
                onClick={() => void cleanupSyntheticDatasets()}
              >
                Clean up {createdDatasetIds.length} test dataset(s)
              </button>
            )}
          </div>
        </div>
        {error && <div className="banner banner-error" style={{ marginBlockStart: "0.75rem" }}>{error}</div>}
        {notice && <div className="banner banner-success" style={{ marginBlockStart: "0.75rem" }}>{notice}</div>}

        {fixtures && (
          <div className="fixture-grid" style={{ marginBlockStart: "0.9rem" }}>
            {fixtures.map((fx) => (
              <div key={fx.filename} className="draft-item">
                <strong>{fx.title}</strong>
                <div className="muted mono" style={{ fontSize: "0.78rem" }}>
                  {fx.filename} · {fx.row_count} rows
                </div>
                <p className="muted" style={{ fontSize: "0.84rem", margin: "0.35rem 0 0.65rem" }}>
                  {fx.description}
                </p>
                <div className="row">
                  <button
                    type="button"
                    className="btn-primary btn-sm"
                    disabled={busy}
                    onClick={() => {
                      setPendingUpload(fx);
                      uploadDialogRef.current?.showModal();
                    }}
                  >
                    Upload &amp; test…
                  </button>
                  <button
                    type="button"
                    className="btn-outline btn-sm"
                    onClick={() => triggerTextDownload(fx.filename, fx.csv_content, "text/csv;charset=utf-8")}
                  >
                    Download CSV
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {activeDatasetId && activeProfile && (
        <>
          <section className="card">
            <h3>Run Analytics QA Scenarios against {activeFilename}</h3>
            <div className="chip-row">
              {ANALYTICS_QA_QUESTIONS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className="chip-btn"
                  disabled={busy}
                  onClick={() => void runQuestion(item.label, item.query)}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </section>
          <DatasetProfilePanel profile={activeProfile} filename={activeFilename} />
          {queryResult && (
            <AnalyticsResultsPanel
              result={queryResult}
              onExportCsv={async (queryId) => {
                const { blob, filename } = await analyticsClient.exportQueryCsv(activeDatasetId, queryId);
                const url = URL.createObjectURL(blob);
                const a = document.createElement("a");
                a.href = url;
                a.download = filename;
                a.click();
                URL.revokeObjectURL(url);
              }}
            />
          )}
        </>
      )}

      <dialog ref={uploadDialogRef} className="confirm-dialog" aria-labelledby="upload-fixture-title">
        <h3 id="upload-fixture-title">Confirm Synthetic Dataset Upload</h3>
        <p className="muted">
          Upload <strong>{pendingUpload?.filename}</strong> to your current workspace for sandboxed
          QA testing? It will be tracked for one-click cleanup and will never touch existing datasets.
        </p>
        <div className="row" style={{ justifyContent: "flex-end", marginBlockStart: "1rem" }}>
          <button type="button" className="btn-outline btn-sm" onClick={() => uploadDialogRef.current?.close()}>
            Cancel
          </button>
          <button type="button" className="btn-primary btn-sm" onClick={() => void confirmUploadFixture()}>
            Confirm upload
          </button>
        </div>
      </dialog>
    </div>
  );
}
