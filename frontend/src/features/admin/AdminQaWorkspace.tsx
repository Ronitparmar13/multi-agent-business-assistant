import { useCallback, useEffect, useState } from "react";

import { MagicBento } from "../../components/MagicBento";
import { AdminQaApiError, type AdminQaApiClient } from "../../services/adminQaApi";
import type { AnalyticsApiClient } from "../../services/analyticsApi";
import type { ChatApiClient } from "../../services/chatApi";
import type { PlatformApiClient } from "../../services/platformApi";
import type { SalesApiClient } from "../../services/salesApi";
import type {
  AdminQAStatusResponse,
  ComponentStatus,
  QACheckResult,
  QARunRecord,
} from "../../types/adminQa";
import type { DatasetSummary } from "../../types/analytics";
import { AnalyticsQaTab, SalesQaTab, SupportQaTab } from "./AgentQaTabs";
import { HandoffQueueTab } from "./HandoffQueueTab";
import { KnowledgeBaseTab } from "./KnowledgeBaseTab";
import {
  buildQaReportCsv,
  buildQaReportJson,
  summarizeResults,
  triggerTextDownload,
} from "./qaReport";
import { RouterPlaygroundTab } from "./RouterPlaygroundTab";

interface AdminQaWorkspaceProps {
  adminClient: AdminQaApiClient;
  chatClient: ChatApiClient;
  salesClient: SalesApiClient;
  analyticsClient: AnalyticsApiClient;
  platformClient: PlatformApiClient;
  onUnauthorized: () => void;
}

type QaTab =
  | "overview"
  | "handoffs"
  | "kb"
  | "router"
  | "support"
  | "sales"
  | "analytics"
  | "security"
  | "e2e"
  | "history";

const STATUS_LABELS: Record<ComponentStatus, string> = {
  operational: "Operational",
  warning: "Warning",
  unavailable: "Unavailable",
  not_tested: "Not tested",
};

export function AdminQaWorkspace({
  adminClient,
  chatClient,
  salesClient,
  analyticsClient,
  platformClient,
  onUnauthorized,
}: AdminQaWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<QaTab>("overview");
  const [statusData, setStatusData] = useState<AdminQAStatusResponse | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [runs, setRuns] = useState<QARunRecord[]>([]);
  const [securityChecks, setSecurityChecks] = useState<QACheckResult[]>([]);
  const [suiteBusy, setSuiteBusy] = useState(false);
  const [copyMessage, setCopyMessage] = useState<string | null>(null);

  const loadStatus = useCallback(
    async (probeLlm = false) => {
      setStatusLoading(true);
      setStatusError(null);
      try {
        const res = await adminClient.getStatus(probeLlm);
        setStatusData(res);
      } catch (err) {
        if (err instanceof AdminQaApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setStatusError(err instanceof Error ? err.message : "Failed to load diagnostics.");
      } finally {
        setStatusLoading(false);
      }
    },
    [adminClient, onUnauthorized]
  );

  const loadDatasets = useCallback(async () => {
    try {
      const res = await analyticsClient.listDatasets({ limit: 50 });
      setDatasets(res.items);
    } catch {
      // Non-blocking
    }
  }, [analyticsClient]);

  useEffect(() => {
    void loadStatus(false);
    void loadDatasets();
  }, [loadStatus, loadDatasets]);

  const recordRun = useCallback((suite: string, results: QACheckResult[]) => {
    const counts = summarizeResults(results);
    setRuns((prev) => [
      {
        id: `run-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
        startedAt: new Date().toISOString(),
        suite,
        ...counts,
        results,
      },
      ...prev,
    ]);
  }, []);

  async function runSecuritySuite() {
    if (suiteBusy) return;
    setSuiteBusy(true);
    setStatusError(null);
    const collected: QACheckResult[] = [];
    try {
      const unauth = await adminClient.probeUnauthenticatedChat();
      collected.push({
        id: "sec-live-unauth",
        category: "security",
        name: "Live unauthenticated POST /api/v1/chat/messages returns 401",
        status: unauth.status === 401 ? "pass" : "fail",
        duration_ms: 0,
        expected: "HTTP 401",
        actual: `HTTP ${unauth.status}`,
        detail: "Verified directly from browser without Authorization header.",
        request_id: unauth.requestId,
      });

      const invalid = await adminClient.probeInvalidJwtChat();
      collected.push({
        id: "sec-live-invalid-jwt",
        category: "security",
        name: "Live invalid JWT on POST /api/v1/chat/messages returns 401",
        status: invalid.status === 401 ? "pass" : "fail",
        duration_ms: 0,
        expected: "HTTP 401",
        actual: `HTTP ${invalid.status}`,
        detail: "Malformed bearer token rejected server-side.",
        request_id: invalid.requestId,
      });

      const serverSec = await adminClient.runSecurityChecks();
      collected.push(...serverSec.checks);
      setSecurityChecks(collected);
      recordRun("Security Regression Suite", collected);
    } catch (err) {
      if (err instanceof AdminQaApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setStatusError(err instanceof Error ? err.message : "Security checks failed.");
    } finally {
      setSuiteBusy(false);
    }
  }

  async function runAllSafeSmokeTests() {
    if (suiteBusy) return;
    setSuiteBusy(true);
    setStatusError(null);
    const collected: QACheckResult[] = [];
    try {
      const health = await adminClient.probeHealthReady();
      collected.push({
        id: "e2e-health-ready",
        category: "e2e",
        name: "Backend /health/ready database readiness",
        status: health.status === 200 ? "pass" : "fail",
        duration_ms: 0,
        expected: "HTTP 200",
        actual: `HTTP ${health.status}`,
        detail: JSON.stringify(health.body ?? {}),
      });

      const unauth = await adminClient.probeUnauthenticatedChat();
      collected.push({
        id: "e2e-unauth-chat",
        category: "security",
        name: "Unauthenticated Chat rejected (401)",
        status: unauth.status === 401 ? "pass" : "fail",
        duration_ms: 0,
        expected: "HTTP 401",
        actual: `HTTP ${unauth.status}`,
        detail: "",
        request_id: unauth.requestId,
      });

      const sec = await adminClient.runSecurityChecks();
      collected.push(...sec.checks);
      setSecurityChecks(sec.checks);

      const greeting = await chatClient.sendMessage({ query: "Hello!" });
      collected.push({
        id: "e2e-router-greeting",
        category: "router",
        name: "Router greeting -> unknown + handoff",
        status:
          greeting.result.selected_agent === "unknown" && greeting.result.handoff_required
            ? "pass"
            : "fail",
        duration_ms: greeting.durationMs,
        expected: "unknown, handoff=true",
        actual: `${greeting.result.selected_agent}, handoff=${greeting.result.handoff_required}`,
        detail: greeting.result.handoff_reason ?? "",
        request_id: greeting.requestId,
      });

      const support = await chatClient.sendMessage({
        query: "What is NovaTech Electronics' return policy?",
      });
      collected.push({
        id: "e2e-support-rag",
        category: "support",
        name: "Router -> Support RAG return policy",
        status: support.result.selected_agent === "support" ? "pass" : "fail",
        duration_ms: support.durationMs,
        expected: "selected_agent=support with citations",
        actual: `agent=${support.result.selected_agent}, citations=${support.result.citations.length}`,
        detail: support.result.answer.slice(0, 140),
        request_id: support.requestId,
      });

      const sales = await adminClient.previewSalesExtraction(
        "My name is Priya Shah. I work at Acme Retail. Email priya.shah@acmeretail.example. Looking to buy 25 laptops."
      );
      collected.push({
        id: "e2e-sales-preview",
        category: "sales",
        name: "Sales extraction preview (non-destructive)",
        status: sales.extraction_status === "success" ? "pass" : "fail",
        duration_ms: sales.duration_ms,
        expected: "status=success, persisted=false",
        actual: `status=${sales.extraction_status}, completeness=${sales.completeness_score}, qualification=${sales.qualification_score}`,
        detail: sales.note,
      });

      recordRun("All Safe Live Smoke Tests", collected);
      setActiveTab("e2e");
    } catch (err) {
      if (err instanceof AdminQaApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setStatusError(err instanceof Error ? err.message : "Safe smoke suite failed.");
    } finally {
      setSuiteBusy(false);
    }
  }

  const latestRun = runs[0] ?? null;

  async function handleCopyReport() {
    const text = buildQaReportJson(runs);
    try {
      await navigator.clipboard.writeText(text);
      setCopyMessage("Copied redacted JSON report to clipboard.");
    } catch {
      setCopyMessage("Clipboard unavailable — use Download JSON instead.");
    }
  }

  const tabs: Array<{ id: QaTab; label: string }> = [
    { id: "overview", label: "Overview" },
    { id: "handoffs", label: "Hand-off Queue" },
    { id: "kb", label: "Knowledge Base" },
    { id: "router", label: "Router" },
    { id: "support", label: "Support" },
    { id: "sales", label: "Sales" },
    { id: "analytics", label: "Analytics" },
    { id: "security", label: "Security" },
    { id: "e2e", label: "E2E Tests" },
    { id: "history", label: `Execution History (${runs.length})` },
  ];

  return (
    <div className="stack">
      <section className="card">
        <div className="row space-between">
          <div>
            <h2 style={{ marginBlockEnd: "0.15rem" }}>Testing &amp; QA Operations Console</h2>
            <p className="muted" style={{ margin: 0 }}>
              Admin-only live diagnostics across Router, Support RAG, Sales, Analytics, and Security.
              All checks reflect real backend calls — skipped tests are never counted as passed.
            </p>
          </div>
          <div className="row">
            <button type="button" className="btn-primary btn-sm" disabled={suiteBusy} onClick={() => void runAllSafeSmokeTests()}>
              {suiteBusy ? "Running suite..." : "Run all safe tests"}
            </button>
            <button type="button" className="btn-outline btn-sm" disabled={statusLoading} onClick={() => void loadStatus(false)}>
              Refresh health
            </button>
            <button type="button" className="btn-outline btn-sm" disabled={statusLoading} onClick={() => void loadStatus(true)}>
              Probe live LLM
            </button>
          </div>
        </div>

        <div className="qa-tabs" role="tablist" aria-label="Testing and QA sections">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={activeTab === tab.id}
              className={`qa-tab ${activeTab === tab.id ? "qa-tab-active" : ""}`}
              onClick={() => setActiveTab(tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {statusError && (
          <div role="alert" className="banner banner-error" style={{ marginBlockStart: "0.85rem" }}>
            {statusError}
          </div>
        )}
      </section>

      {activeTab === "overview" && (
        <div className="stack">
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
            enableStars
            particleCount={12}
            enableTilt
            clickEffect
            ariaLabel="QA overview summary"
            items={[
              {
                id: "qa-health",
                glowColor:
                  statusData?.overall_status === "operational"
                    ? "#047857"
                    : statusData?.overall_status === "warning"
                      ? "#b45309"
                      : statusData?.overall_status === "unavailable"
                        ? "#be123c"
                        : "#0f766e",
                content: (
                  <div className="magic-bento__kpi-inner">
                    <span className="kpi-label">Overall System Health</span>
                    <strong className="kpi-value" style={{ fontSize: "1.2rem" }}>
                      {statusData ? STATUS_LABELS[statusData.overall_status] : "Loading..."}
                    </strong>
                  </div>
                ),
              },
              {
                id: "qa-passed",
                glowColor: "#059669",
                content: (
                  <div className="magic-bento__kpi-inner">
                    <span className="kpi-label">Latest Run — Passed</span>
                    <strong className="kpi-value" style={{ color: "var(--accent)" }}>
                      {latestRun ? latestRun.passed : "—"}
                    </strong>
                  </div>
                ),
              },
              {
                id: "qa-failed",
                glowColor: latestRun && latestRun.failed + latestRun.errors > 0 ? "#be123c" : "#0e7490",
                content: (
                  <div className="magic-bento__kpi-inner">
                    <span className="kpi-label">Latest Run — Failed / Errors</span>
                    <strong
                      className="kpi-value"
                      style={{
                        color:
                          latestRun && latestRun.failed + latestRun.errors > 0
                            ? "var(--danger)"
                            : undefined,
                      }}
                    >
                      {latestRun ? `${latestRun.failed} / ${latestRun.errors}` : "—"}
                    </strong>
                  </div>
                ),
              },
              {
                id: "qa-skipped",
                glowColor: "#64748b",
                content: (
                  <div className="magic-bento__kpi-inner">
                    <span className="kpi-label">Latest Run — Skipped</span>
                    <strong className="kpi-value">{latestRun ? latestRun.skipped : "—"}</strong>
                  </div>
                ),
              },
            ]}
          />

          <section className="card">
            <h3>Live Component Status</h3>
            {statusData ? (
              <MagicBento
                columns={3}
                minCellWidth={250}
                rowHeight="auto"
                gap={12}
                radius={14}
                theme="light"
                glowColor="#0f766e"
                enableBorderGlow
                enableSpotlight
                spotlightRadius={260}
                clickEffect
                ariaLabel="Live component health diagnostics"
                items={statusData.components.map((comp) => ({
                  id: `comp-${comp.key}`,
                  glowColor:
                    comp.status === "operational"
                      ? "#047857"
                      : comp.status === "warning"
                        ? "#b45309"
                        : comp.status === "unavailable"
                          ? "#be123c"
                          : "#64748b",
                  content: (
                    <article>
                      <div className="row space-between">
                        <strong>{comp.label}</strong>
                        <span className={`badge comp-${comp.status}`}>
                          {STATUS_LABELS[comp.status]}
                        </span>
                      </div>
                      <p className="muted" style={{ fontSize: "0.84rem", margin: "0.45rem 0" }}>
                        {comp.summary}
                      </p>
                      <details className="provenance-details">
                        <summary>Safe diagnostics</summary>
                        <pre className="plan-json">{JSON.stringify(comp.details, null, 2)}</pre>
                      </details>
                    </article>
                  ),
                }))}
              />
            ) : (
              <div className="empty-state">Loading live diagnostics from /api/v1/admin/qa/status…</div>
            )}
          </section>
        </div>
      )}

      {activeTab === "handoffs" && <HandoffQueueTab platformClient={platformClient} />}

      {activeTab === "kb" && <KnowledgeBaseTab platformClient={platformClient} />}

      {activeTab === "router" && (
        <RouterPlaygroundTab
          chatClient={chatClient}
          adminClient={adminClient}
          datasets={datasets}
          onUnauthorized={onUnauthorized}
          onRecordRun={recordRun}
        />
      )}

      {activeTab === "support" && (
        <SupportQaTab
          chatClient={chatClient}
          onUnauthorized={onUnauthorized}
          onRecordRun={recordRun}
        />
      )}

      {activeTab === "sales" && (
        <SalesQaTab
          adminClient={adminClient}
          salesClient={salesClient}
          smtpIsLocalSandbox={statusData?.smtp_is_local_sandbox ?? false}
          onUnauthorized={onUnauthorized}
          onRecordRun={recordRun}
        />
      )}

      {activeTab === "analytics" && (
        <AnalyticsQaTab
          adminClient={adminClient}
          analyticsClient={analyticsClient}
          onUnauthorized={onUnauthorized}
          onDatasetsChanged={() => void loadDatasets()}
          onRecordRun={recordRun}
        />
      )}

      {activeTab === "security" && (
        <div className="stack">
          {statusData && (
            <section className="card">
              <h3>Verified Principal &amp; Capabilities</h3>
              <div className="provenance-grid">
                <div><strong>Actor ID:</strong> <span className="mono">{statusData.principal.actor_id}</span></div>
                <div><strong>Workspace:</strong> <span className="mono">{statusData.principal.workspace_id}</span></div>
                <div><strong>Roles:</strong> {statusData.principal.roles.join(", ")}</div>
                <div><strong>Issuer:</strong> <span className="mono">{statusData.principal.issuer}</span></div>
                <div><strong>Expires:</strong> <span className="mono">{statusData.principal.expires_at}</span></div>
                <div>
                  <strong>Capabilities:</strong>{" "}
                  {Object.entries(statusData.principal.capabilities)
                    .filter(([, allowed]) => allowed)
                    .map(([cap]) => cap)
                    .join(", ")}
                </div>
              </div>
            </section>
          )}
          <section className="card">
            <div className="row space-between">
              <h3 style={{ margin: 0 }}>Non-Destructive Security Regression Checks</h3>
              <button type="button" className="btn-primary btn-sm" disabled={suiteBusy} onClick={() => void runSecuritySuite()}>
                {suiteBusy ? "Running..." : "Run security checks"}
              </button>
            </div>
            {securityChecks.length === 0 ? (
              <div className="empty-state" style={{ marginBlockStart: "0.75rem" }}>
                Click &quot;Run security checks&quot; to test JWT rejection, identity spoofing defense,
                workspace isolation, RBAC denials, and Router handoff enforcement.
              </div>
            ) : (
              <div className="table-wrapper" style={{ marginBlockStart: "0.75rem" }} tabIndex={0}>
                <table>
                  <caption>Security check results</caption>
                  <thead>
                    <tr>
                      <th>Check</th>
                      <th>Expected</th>
                      <th>Actual</th>
                      <th>Status</th>
                      <th>Duration</th>
                    </tr>
                  </thead>
                  <tbody>
                    {securityChecks.map((chk) => (
                      <tr key={chk.id}>
                        <td>
                          <strong>{chk.name}</strong>
                          <div className="muted" style={{ fontSize: "0.8rem" }}>{chk.detail}</div>
                        </td>
                        <td className="mono">{chk.expected}</td>
                        <td className="mono">{chk.actual}</td>
                        <td><span className={`badge qa-status-${chk.status}`}>{chk.status}</span></td>
                        <td className="mono">{chk.duration_ms} ms</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {activeTab === "e2e" && (
        <section className="card stack">
          <div className="row space-between">
            <div>
              <h3 style={{ marginBlockEnd: "0.15rem" }}>Cross-Agent Safe E2E Smoke Suite</h3>
              <p className="muted" style={{ margin: 0 }}>
                Exercises Health → Auth → Security Regression → Router → Support RAG → Sales Preview
                without mutating workspace records or sending real email.
              </p>
            </div>
            <button type="button" className="btn-primary btn-sm" disabled={suiteBusy} onClick={() => void runAllSafeSmokeTests()}>
              {suiteBusy ? "Running..." : "Run safe E2E suite"}
            </button>
          </div>
          {latestRun && (
            <div className="table-wrapper" tabIndex={0}>
              <table>
                <caption>Latest E2E run results</caption>
                <thead>
                  <tr>
                    <th>Test</th>
                    <th>Category</th>
                    <th>Status</th>
                    <th>Actual</th>
                    <th>Duration</th>
                  </tr>
                </thead>
                <tbody>
                  {latestRun.results.map((r) => (
                    <tr key={r.id}>
                      <td><strong>{r.name}</strong></td>
                      <td className="mono">{r.category}</td>
                      <td><span className={`badge qa-status-${r.status}`}>{r.status}</span></td>
                      <td className="mono">{r.actual}</td>
                      <td className="mono">{r.duration_ms} ms</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="banner banner-info">
            Automated full backend E2E (including SQLite Alembic, Mailpit SMTP sandbox, and Analytics
            isolation) runs via <span className="mono">cd backend &amp;&amp; .venv/bin/python -m pytest -q</span>.
          </div>
        </section>
      )}

      {activeTab === "history" && (
        <section className="card stack">
          <div className="row space-between">
            <h3 style={{ margin: 0 }}>Session Execution History</h3>
            <div className="row">
              <button type="button" className="btn-outline btn-sm" disabled={runs.length === 0} onClick={() => void handleCopyReport()}>
                Copy JSON report
              </button>
              <button
                type="button"
                className="btn-outline btn-sm"
                disabled={runs.length === 0}
                onClick={() =>
                  triggerTextDownload(
                    `qa-report-${Date.now()}.json`,
                    buildQaReportJson(runs),
                    "application/json"
                  )
                }
              >
                Download JSON
              </button>
              <button
                type="button"
                className="btn-outline btn-sm"
                disabled={runs.length === 0}
                onClick={() =>
                  triggerTextDownload(
                    `qa-report-${Date.now()}.csv`,
                    buildQaReportCsv(runs.flatMap((r) => r.results)),
                    "text/csv;charset=utf-8"
                  )
                }
              >
                Download CSV
              </button>
            </div>
          </div>
          {copyMessage && <div className="banner banner-info">{copyMessage}</div>}
          {runs.length === 0 ? (
            <div className="empty-state">No QA runs executed in this session yet.</div>
          ) : (
            runs.map((run) => (
              <details key={run.id} className="draft-item">
                <summary style={{ cursor: "pointer", fontWeight: 600 }}>
                  {run.suite} · {run.passed} pass / {run.failed} fail / {run.skipped} skipped / {run.errors} err ·{" "}
                  <span className="muted mono">{run.startedAt}</span>
                </summary>
                <pre className="plan-json">{JSON.stringify(run.results, null, 2)}</pre>
              </details>
            ))
          )}
        </section>
      )}
    </div>
  );
}
