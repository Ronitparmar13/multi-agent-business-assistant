import { useState, type FormEvent } from "react";

import type { AnalyticsQueryResponse, DatasetProfile } from "../../types/analytics";
import { AnalyticsResultsPanel } from "./AnalyticsResultsPanel";
import { buildSuggestedQuestions } from "./analyticsUtils";

interface AnalyticsQueryPanelProps {
  profile: DatasetProfile;
  canQuery: boolean;
  running: boolean;
  error: string | null;
  result: AnalyticsQueryResponse | null;
  onRunQuery: (question: string) => Promise<void>;
  onExportCsv: (queryId: string) => Promise<void>;
}

export function AnalyticsQueryPanel({
  profile,
  canQuery,
  running,
  error,
  result,
  onRunQuery,
  onExportCsv,
}: AnalyticsQueryPanelProps) {
  const [question, setQuestion] = useState("");
  const suggestions = buildSuggestedQuestions(profile);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const cleaned = question.trim();
    if (!cleaned || !canQuery || running) return;
    await onRunQuery(cleaned);
  }

  return (
    <div className="query-panel-stack">
      <section className="card" aria-labelledby="ask-analytics-heading">
        <h2 id="ask-analytics-heading">Ask Your Dataset</h2>
        <p className="muted" style={{ marginBlockStart: 0 }}>
          Questions are converted into a validated JSON analysis plan and executed deterministically
          inside an isolated sandbox — arbitrary code is never executed.
        </p>

        {!canQuery && (
          <div className="banner banner-info" style={{ marginBlockEnd: "0.75rem" }}>
            Querying requires <code>analyst</code>, <code>business_owner</code>,{" "}
            <code>owner</code>, <code>admin</code>, or <code>system</code> role.
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div className="field">
            <label htmlFor="analytics-question-input">Analytics question</label>
            <textarea
              id="analytics-question-input"
              rows={3}
              placeholder="e.g., Compare revenue across regions and show a bar chart"
              value={question}
              disabled={!canQuery || running}
              onChange={(e) => setQuestion(e.target.value)}
            />
          </div>

          <div className="suggestion-chips" aria-label="Suggested questions">
            {suggestions.map((item) => (
              <button
                key={item}
                type="button"
                className="chip-btn"
                disabled={!canQuery || running}
                onClick={() => setQuestion(item)}
              >
                {item}
              </button>
            ))}
          </div>

          <div style={{ marginBlockStart: "0.75rem", display: "flex", gap: "0.5rem" }}>
            <button
              type="submit"
              className="btn-primary"
              disabled={!canQuery || running || !question.trim()}
            >
              {running ? "Analyzing safely…" : "Run analysis"}
            </button>
            {question && !running && (
              <button type="button" className="btn-outline" onClick={() => setQuestion("")}>
                Clear
              </button>
            )}
          </div>
        </form>

        {error && (
          <div role="alert" className="banner banner-error" style={{ marginBlockStart: "0.75rem" }}>
            {error}
          </div>
        )}
      </section>

      {result && <AnalyticsResultsPanel result={result} onExportCsv={onExportCsv} />}
    </div>
  );
}
