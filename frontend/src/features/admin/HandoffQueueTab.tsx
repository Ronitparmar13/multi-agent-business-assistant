import { useCallback, useEffect, useState } from "react";

import type { HandoffTicket, PlatformApiClient } from "../../services/platformApi";

interface HandoffQueueTabProps {
  platformClient: PlatformApiClient;
}

export function HandoffQueueTab({ platformClient }: HandoffQueueTabProps) {
  const [items, setItems] = useState<HandoffTicket[]>([]);
  const [openCount, setOpenCount] = useState(0);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await platformClient.listHandoffs(statusFilter || undefined);
      setItems(res.items);
      setOpenCount(res.open_count);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load hand-off queue.");
    } finally {
      setLoading(false);
    }
  }, [platformClient, statusFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  async function transition(ticketId: string, nextStatus: HandoffTicket["status"]) {
    setError(null);
    try {
      await platformClient.updateHandoff(ticketId, {
        status: nextStatus,
        resolution_note: notes[ticketId]?.trim() || undefined,
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update hand-off ticket.");
    }
  }

  return (
    <section className="card stack">
      <div className="row space-between">
        <div>
          <h3 style={{ marginBlockEnd: "0.15rem" }}>
            Human Hand-off Queue <span className="badge badge-warn">{openCount} open</span>
          </h3>
          <p className="muted" style={{ margin: 0 }}>
            Escalations created automatically when Router confidence is low or when users ask
            for a human agent. Scoped strictly to your current workspace.
          </p>
        </div>
        <div className="row">
          <select
            aria-label="Filter hand-offs by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            style={{ width: "auto", minWidth: "150px" }}
          >
            <option value="">All statuses</option>
            <option value="open">Open</option>
            <option value="in_review">In review</option>
            <option value="resolved">Resolved</option>
            <option value="dismissed">Dismissed</option>
          </select>
          <button type="button" className="btn-outline btn-sm" onClick={() => void load()} disabled={loading}>
            {loading ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </div>

      {error && <div role="alert" className="banner banner-error">{error}</div>}

      {items.length === 0 ? (
        <div className="empty-state">No hand-off tickets match the current filter.</div>
      ) : (
        <div className="stack">
          {items.map((ticket) => (
            <article key={ticket.id} className="draft-item stack" style={{ gap: "0.45rem" }}>
              <div className="row space-between">
                <div className="row">
                  <span className={`badge agent-badge-${ticket.selected_agent}`}>
                    {ticket.selected_agent}
                  </span>
                  <span className={`badge badge-${ticket.status === "resolved" ? "approved" : ticket.status === "open" ? "new" : "pending_approval"}`}>
                    {ticket.status}
                  </span>
                  <span className="muted mono">{ticket.user_id}</span>
                  {ticket.assigned_to && (
                    <span className="muted">Assigned: {ticket.assigned_to}</span>
                  )}
                </div>
                <span className="muted mono" style={{ fontSize: "0.78rem" }}>
                  {ticket.created_at ?? ""}
                </span>
              </div>
              <p style={{ margin: 0 }}><strong>Summary:</strong> {ticket.summary}</p>
              <div className="field" style={{ marginBlockEnd: 0 }}>
                <label htmlFor={`ho-note-${ticket.id}`} className="sr-only">Resolution note</label>
                <input
                  id={`ho-note-${ticket.id}`}
                  placeholder="Optional resolution or review note..."
                  value={notes[ticket.id] ?? ticket.resolution_note ?? ""}
                  onChange={(e) => setNotes((prev) => ({ ...prev, [ticket.id]: e.target.value }))}
                />
              </div>
              <div className="row">
                {ticket.status === "open" && (
                  <button
                    type="button"
                    className="btn-outline btn-sm"
                    onClick={() => void transition(ticket.id, "in_review")}
                  >
                    Claim / In review
                  </button>
                )}
                {(ticket.status === "open" || ticket.status === "in_review") && (
                  <>
                    <button
                      type="button"
                      className="btn-primary btn-sm"
                      onClick={() => void transition(ticket.id, "resolved")}
                    >
                      Mark resolved
                    </button>
                    <button
                      type="button"
                      className="btn-danger btn-sm"
                      onClick={() => void transition(ticket.id, "dismissed")}
                    >
                      Dismiss
                    </button>
                  </>
                )}
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
