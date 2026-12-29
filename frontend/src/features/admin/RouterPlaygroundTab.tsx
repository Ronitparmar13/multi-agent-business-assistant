import { useState, type FormEvent } from "react";

import { type AdminQaApiClient } from "../../services/adminQaApi";
import { ChatApiError, type ChatApiClient } from "../../services/chatApi";
import type { DatasetSummary } from "../../types/analytics";
import type { QACheckResult } from "../../types/adminQa";
import type { AgentResult, RoutingMetadata } from "../../types/chat";
import { ROUTER_SCENARIOS, type RouterScenario } from "./qaScenarios";

interface RouterPlaygroundTabProps {
  chatClient: ChatApiClient;
  adminClient: AdminQaApiClient;
  datasets: DatasetSummary[];
  onUnauthorized: () => void;
  onRecordRun: (suite: string, results: QACheckResult[]) => void;
}

function getRouting(result: AgentResult): RoutingMetadata | null {
  const raw = result.metadata?.routing;
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  if (typeof obj.selected_agent !== "string") return null;
  return {
    selected_agent: obj.selected_agent as RoutingMetadata["selected_agent"],
    confidence: typeof obj.confidence === "number" ? obj.confidence : 0,
    handoff_required: Boolean(obj.handoff_required),
    reason: typeof obj.reason === "string" ? obj.reason : null,
  };
}

export function RouterPlaygroundTab({
  chatClient,
  adminClient,
  datasets,
  onUnauthorized,
  onRecordRun,
}: RouterPlaygroundTabProps) {
  const [selectedDatasetId, setSelectedDatasetId] = useState("");
  const [customQuery, setCustomQuery] = useState("");
  const [customBusy, setCustomBusy] = useState(false);
  const [customResult, setCustomResult] = useState<{
    result: AgentResult;
    requestId: string | null;
    durationMs: number;
  } | null>(null);
  const [customError, setCustomError] = useState<string | null>(null);

  const [running, setRunning] = useState(false);
  const [currentLabel, setCurrentLabel] = useState<string | null>(null);
  const [results, setResults] = useState<Record<string, QACheckResult>>({});
  const abortRef = useState<{ ctrl: AbortController | null }>({ ctrl: null })[0];

  async function executeScenario(scenario: RouterScenario, signal?: AbortSignal): Promise<QACheckResult> {
    if (scenario.id === "rt-handoff-enforcement") {
      const started = performance.now();
      try {
        const sec = await adminClient.runSecurityChecks(signal);
        const target = sec.checks.find((c) => c.id === "sec-handoff-enforcement");
        if (target) {
          return {
            ...target,
            id: scenario.id,
            category: "router",
            name: scenario.title,
          };
        }
        return {
          id: scenario.id,
          category: "router",
          name: scenario.title,
          status: "error",
          duration_ms: Math.max(0, Math.round(performance.now() - started)),
          expected: "handoff_required=True blocks specialists",
          actual: "Security check result missing",
          detail: "",
        };
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") throw err;
        return {
          id: scenario.id,
          category: "router",
          name: scenario.title,
          status: "error",
          duration_ms: Math.max(0, Math.round(performance.now() - started)),
          expected: "handoff_required=True blocks specialists",
          actual: err instanceof Error ? err.message : "Failed",
          detail: "",
        };
      }
    }

    if (scenario.requiresDataset && !selectedDatasetId) {
      return {
        id: scenario.id,
        category: "router",
        name: scenario.title,
        status: "skipped",
        duration_ms: 0,
        expected: `agent=${scenario.expectedAgent}, handoff=${scenario.expectedHandoff}`,
        actual: "No Analytics dataset selected",
        detail: "Select or upload a dataset above to execute this scenario.",
      };
    }

    const useDataset = scenario.requiresDataset ? selectedDatasetId : undefined;
    try {
      const call = await chatClient.sendMessage(
        { query: scenario.query, dataset_id: useDataset },
        signal
      );
      const routing = getRouting(call.result);
      const actualAgent = call.result.selected_agent;
      const actualHandoff = call.result.handoff_required;
      const passed =
        actualAgent === scenario.expectedAgent && actualHandoff === scenario.expectedHandoff;
      return {
        id: scenario.id,
        category: "router",
        name: scenario.title,
        status: passed ? "pass" : "fail",
        duration_ms: call.durationMs,
        expected: `agent=${scenario.expectedAgent}, handoff=${scenario.expectedHandoff}`,
        actual: `agent=${actualAgent}, handoff=${actualHandoff}${
          routing ? `, router_conf=${Math.round(routing.confidence * 100)}%` : ""
        }`,
        detail:
          call.result.handoff_reason ||
          routing?.reason ||
          (call.result.answer ? call.result.answer.slice(0, 180) : ""),
        request_id: call.requestId,
        responsePayload: call.result,
      };
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") throw err;
      if (err instanceof ChatApiError && err.status === 401) {
        onUnauthorized();
        throw err;
      }
      return {
        id: scenario.id,
        category: "router",
        name: scenario.title,
        status: "error",
        duration_ms: 0,
        expected: `agent=${scenario.expectedAgent}, handoff=${scenario.expectedHandoff}`,
        actual: err instanceof Error ? err.message : "Request failed",
        detail: "",
        request_id: err instanceof ChatApiError ? err.requestId : null,
      };
    }
  }

  async function runSingle(scenario: RouterScenario) {
    if (running) return;
    setRunning(true);
    setCurrentLabel(scenario.title);
    const ctrl = new AbortController();
    abortRef.ctrl = ctrl;
    try {
      const outcome = await executeScenario(scenario, ctrl.signal);
      setResults((prev) => ({ ...prev, [scenario.id]: outcome }));
      onRecordRun(`Router: ${scenario.title}`, [outcome]);
    } catch {
      // Cancelled or unauthorized
    } finally {
      setRunning(false);
      setCurrentLabel(null);
      abortRef.ctrl = null;
    }
  }

  async function runAll() {
    if (running) return;
    setRunning(true);
    const ctrl = new AbortController();
    abortRef.ctrl = ctrl;
    const batch: QACheckResult[] = [];
    try {
      for (const scenario of ROUTER_SCENARIOS) {
        if (ctrl.signal.aborted) break;
        setCurrentLabel(scenario.title);
        const outcome = await executeScenario(scenario, ctrl.signal);
        batch.push(outcome);
        setResults((prev) => ({ ...prev, [scenario.id]: outcome }));
      }
      if (batch.length > 0) {
        onRecordRun("Router Playground (15 scenarios)", batch);
      }
    } catch {
      // Cancelled or unauthorized
    } finally {
      setRunning(false);
      setCurrentLabel(null);
      abortRef.ctrl = null;
    }
  }

  async function handleCustomSubmit(event: FormEvent) {
    event.preventDefault();
    const q = customQuery.trim();
    if (!q || customBusy) return;
    setCustomBusy(true);
    setCustomError(null);
    try {
      const call = await chatClient.sendMessage({
        query: q,
        dataset_id: selectedDatasetId || undefined,
      });
      setCustomResult(call);
    } catch (err) {
      if (err instanceof ChatApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setCustomError(err instanceof Error ? err.message : "Router request failed.");
    } finally {
      setCustomBusy(false);
    }
  }

  return (
    <div className="stack">
      <section className="card">
        <div className="row space-between">
          <div>
            <h3 style={{ marginBlockEnd: "0.2rem" }}>Router Testing Playground</h3>
            <p className="muted" style={{ margin: 0 }}>
              Executes live requests against <span className="mono">POST /api/v1/chat/messages</span>.
              No frontend classification mocks.
            </p>
          </div>
          <div className="row">
            <button type="button" className="btn-primary btn-sm" onClick={runAll} disabled={running}>
              {running ? "Running..." : "Run all 15 scenarios"}
            </button>
            {running && (
              <button
                type="button"
                className="btn-danger btn-sm"
                onClick={() => abortRef.ctrl?.abort()}
              >
                Cancel
              </button>
            )}
          </div>
        </div>

        <div className="field" style={{ marginBlockStart: "0.9rem", maxWidth: "460px" }}>
          <label htmlFor="qa-router-dataset">Dataset context for dataset-backed scenarios</label>
          <select
            id="qa-router-dataset"
            value={selectedDatasetId}
            onChange={(e) => setSelectedDatasetId(e.target.value)}
            disabled={running}
          >
            <option value="">None (scenario #8 will report SKIPPED)</option>
            {datasets.map((ds) => (
              <option key={ds.id} value={ds.id}>
                {ds.original_filename} ({ds.row_count} rows)
              </option>
            ))}
          </select>
        </div>

        {currentLabel && (
          <p className="banner banner-info" aria-live="polite">
            Running: <strong>{currentLabel}</strong>
          </p>
        )}

        <form onSubmit={handleCustomSubmit} className="stack" style={{ marginBlockStart: "0.75rem" }}>
          <div className="field" style={{ marginBlockEnd: 0 }}>
            <label htmlFor="qa-router-custom">Custom test message</label>
            <textarea
              id="qa-router-custom"
              rows={2}
              placeholder="Enter any natural-language message to inspect live Router output..."
              value={customQuery}
              onChange={(e) => setCustomQuery(e.target.value)}
            />
          </div>
          <div className="row">
            <button type="submit" className="btn-outline btn-sm" disabled={customBusy || !customQuery.trim()}>
              {customBusy ? "Sending..." : "Send to Router"}
            </button>
          </div>
        </form>

        {customError && <div className="banner banner-error" style={{ marginBlockStart: "0.75rem" }}>{customError}</div>}

        {customResult && (
          <div className="qa-result-box" style={{ marginBlockStart: "0.85rem" }}>
            <div className="row">
              <span className={`badge agent-badge-${customResult.result.selected_agent}`}>
                {customResult.result.selected_agent}
              </span>
              {customResult.result.handoff_required && (
                <span className="badge badge-warn">
                  handoff → {customResult.result.handoff_to ?? "main_router"}
                </span>
              )}
              <span className="muted mono">{customResult.durationMs} ms</span>
              {customResult.requestId && (
                <span className="muted mono">request_id: {customResult.requestId}</span>
              )}
            </div>
            <p style={{ margin: "0.5rem 0" }}>
              {customResult.result.answer || customResult.result.handoff_reason || "(empty answer)"}
            </p>
            <details className="provenance-details">
              <summary>Structured AgentResult JSON</summary>
              <pre className="plan-json">{JSON.stringify(customResult.result, null, 2)}</pre>
            </details>
          </div>
        )}
      </section>

      <section className="card">
        <h3>Predefined Router Scenarios (15)</h3>
        <div className="table-wrapper" tabIndex={0}>
          <table>
            <caption>Router scenario results</caption>
            <thead>
              <tr>
                <th>Scenario</th>
                <th>Expected</th>
                <th>Actual</th>
                <th>Status</th>
                <th>Duration</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {ROUTER_SCENARIOS.map((sc) => {
                const res = results[sc.id];
                return (
                  <tr key={sc.id}>
                    <td>
                      <strong>{sc.title}</strong>
                      <div className="muted" style={{ fontSize: "0.82rem" }}>{sc.query}</div>
                      {sc.note && <div className="muted" style={{ fontSize: "0.78rem" }}>{sc.note}</div>}
                      {res?.responsePayload !== undefined && (
                        <details className="provenance-details" style={{ marginBlockStart: "0.35rem" }}>
                          <summary>Inspect response JSON</summary>
                          <pre className="plan-json">{JSON.stringify(res.responsePayload, null, 2)}</pre>
                        </details>
                      )}
                    </td>
                    <td className="mono">
                      {sc.expectedAgent}
                      <br />
                      handoff={String(sc.expectedHandoff)}
                    </td>
                    <td className="mono">
                      {res ? (
                        <>
                          {res.actual}
                          {res.detail && (
                            <div className="muted" style={{ fontFamily: "var(--font-sans)", fontSize: "0.8rem" }}>
                              {res.detail}
                            </div>
                          )}
                          {res.request_id && (
                            <div className="muted" style={{ fontSize: "0.75rem" }}>
                              req:{res.request_id.slice(0, 8)}
                            </div>
                          )}
                        </>
                      ) : (
                        <span className="muted">Not run</span>
                      )}
                    </td>
                    <td>
                      <span className={`badge qa-status-${res?.status ?? "not_tested"}`}>
                        {res?.status ?? "not run"}
                      </span>
                    </td>
                    <td className="mono">{res ? `${res.duration_ms} ms` : "—"}</td>
                    <td>
                      <button
                        type="button"
                        className="btn-outline btn-sm"
                        disabled={running}
                        onClick={() => void runSingle(sc)}
                      >
                        Run
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
