import type { QueryHistoryItem } from "../../types/analytics";

interface QueryHistoryPanelProps {
  items: QueryHistoryItem[];
  loading: boolean;
  onSelectQuery: (queryId: string) => void;
  onRefresh: () => void;
}

export function QueryHistoryPanel({
  items,
  loading,
  onSelectQuery,
  onRefresh,
}: QueryHistoryPanelProps) {
  return (
    <section className="card" aria-labelledby="query-history-heading">
      <div className="panel-header-row">
        <h2 id="query-history-heading" style={{ margin: 0 }}>
          Query History ({items.length})
        </h2>
        <button type="button" className="btn-outline btn-sm" disabled={loading} onClick={onRefresh}>
          {loading ? "Loading…" : "Refresh"}
        </button>
      </div>

      {loading && items.length === 0 ? (
        <p className="muted">Loading history…</p>
      ) : items.length === 0 ? (
        <div className="empty-state">No queries have been run on this dataset yet.</div>
      ) : (
        <div className="history-list">
          {items.map((item) => (
            <button
              key={item.id}
              type="button"
              className="history-item"
              onClick={() => onSelectQuery(item.id)}
            >
              <div className="history-item-top">
                <span className={`badge status-${item.status}`}>
                  {item.status.replaceAll("_", " ")}
                </span>
                {item.operation && <span className="badge badge-neutral mono">{item.operation}</span>}
                {item.cache_hit && <span className="badge badge-info">cached</span>}
                <span className="muted" style={{ fontSize: "0.76rem", marginInlineStart: "auto" }}>
                  {item.latency_ms ?? 0} ms
                </span>
              </div>
              <div className="history-question">{item.question}</div>
              {item.summary && <div className="muted history-summary">{item.summary}</div>}
              {item.created_at && (
                <div className="muted" style={{ fontSize: "0.74rem" }}>
                  {new Date(item.created_at).toLocaleString()} · by {item.actor_id}
                </div>
              )}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
