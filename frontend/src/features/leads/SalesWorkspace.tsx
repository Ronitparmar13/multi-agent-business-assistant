import { useCallback, useEffect, useState, type FormEvent } from "react";

import { SalesApiError, type SalesApiClient } from "../../services/salesApi";
import type { LeadRecord, LeadStatus, PrincipalInfo } from "../../types/sales";
import { LeadDetailPanel } from "./LeadDetailPanel";

const PAGE_SIZE = 20;

interface SalesWorkspaceProps {
  client: SalesApiClient;
  principal: PrincipalInfo;
  onUnauthorized: () => void;
}

export function SalesWorkspace({
  client,
  principal,
  onUnauthorized,
}: SalesWorkspaceProps) {
  const [leads, setLeads] = useState<LeadRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [searchDraft, setSearchDraft] = useState("");
  const [searchApplied, setSearchApplied] = useState("");
  const [statusFilter, setStatusFilter] = useState<LeadStatus | "">("");
  const [selectedLead, setSelectedLead] = useState<LeadRecord | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [newQuery, setNewQuery] = useState("");
  const [newSource, setNewSource] = useState("web_chat");
  const [creating, setCreating] = useState(false);
  const [createMessage, setCreateMessage] = useState<string | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);

  const loadLeads = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await client.listLeads({
        search: searchApplied,
        status: statusFilter,
        limit: PAGE_SIZE,
        offset,
      });
      setLeads(response.items);
      setTotal(response.total);
      setSelectedLead((current) => {
        if (!current) return response.items[0] ?? null;
        return response.items.find((item) => item.id === current.id) ?? current;
      });
    } catch (err) {
      if (err instanceof SalesApiError) {
        if (err.status === 401) {
          onUnauthorized();
          return;
        }
        setError(err.message);
      } else {
        setError("Failed to load leads.");
      }
    } finally {
      setLoading(false);
    }
  }, [client, searchApplied, statusFilter, offset, onUnauthorized]);

  useEffect(() => {
    void loadLeads();
  }, [loadLeads]);

  function handleSearchSubmit(event: FormEvent) {
    event.preventDefault();
    setOffset(0);
    setSearchApplied(searchDraft.trim());
  }

  async function handleCreateLead(event: FormEvent) {
    event.preventDefault();
    setCreating(true);
    setCreateMessage(null);
    setCreateError(null);
    try {
      const res = await client.createLead({
        query: newQuery.trim(),
        source: newSource.trim() || undefined,
      });
      if (res.outcome === "rejected") {
        setCreateError(
          `Lead rejected (${res.reason ?? res.extraction_status}). No database record was created.`
        );
        return;
      }
      setNewQuery("");
      setCreateMessage(
        res.outcome === "duplicate"
          ? "Duplicate request matched an existing lead."
          : "Lead extracted, scored, and persisted with status 'new'."
      );
      if (res.lead) {
        setSelectedLead(res.lead);
      }
      setOffset(0);
      await loadLeads();
    } catch (err) {
      if (err instanceof SalesApiError) {
        if (err.status === 401) {
          onUnauthorized();
          return;
        }
        setCreateError(err.message);
      } else {
        setCreateError("Failed to process lead.");
      }
    } finally {
      setCreating(false);
    }
  }

  function handleLeadUpdated(updated: LeadRecord) {
    setSelectedLead(updated);
    setLeads((items) => items.map((item) => (item.id === updated.id ? updated : item)));
  }

  return (
    <div className="stack">
      {principal.can_generate_drafts && (
        <section className="card" aria-labelledby="create-lead-heading">
          <h2 id="create-lead-heading">Process Customer Conversation</h2>
          {createMessage && (
            <div role="status" className="banner banner-success" style={{ marginBlockEnd: "0.75rem" }}>
              {createMessage}
            </div>
          )}
          {createError && (
            <div role="alert" className="banner banner-error" style={{ marginBlockEnd: "0.75rem" }}>
              {createError}
            </div>
          )}
          <form onSubmit={handleCreateLead}>
            <div className="field">
              <label htmlFor="lead-query-input">
                Customer inquiry text <span aria-hidden="true">*</span>
              </label>
              <textarea
                id="lead-query-input"
                name="query"
                required
                maxLength={8000}
                value={newQuery}
                onChange={(event) => setNewQuery(event.target.value)}
                aria-describedby="lead-query-help"
              />
              <span id="lead-query-help" className="muted">
                Extracted values are validated deterministically. Missing fields never receive positive qualification credit.
              </span>
            </div>
            <div className="row space-between">
              <div style={{ minWidth: "200px" }}>
                <label htmlFor="lead-source-input">Source</label>
                <input
                  id="lead-source-input"
                  name="source"
                  type="text"
                  maxLength={64}
                  value={newSource}
                  onChange={(event) => setNewSource(event.target.value)}
                />
              </div>
              <button type="submit" className="btn-primary" disabled={creating}>
                {creating ? "Processing..." : "Extract & save lead"}
              </button>
            </div>
          </form>
        </section>
      )}

      <div className="workspace-grid">
        <section className="card stack" aria-labelledby="leads-heading">
          <div className="row space-between">
            <h2 id="leads-heading" style={{ margin: 0 }}>
              Leads ({total})
            </h2>
            <button
              type="button"
              className="btn-outline"
              onClick={() => void loadLeads()}
              disabled={loading}
            >
              Refresh
            </button>
          </div>

          <search>
            <form onSubmit={handleSearchSubmit} className="filter-grid">
              <div>
                <label htmlFor="lead-search">Search leads</label>
                <input
                  id="lead-search"
                  type="search"
                  value={searchDraft}
                  onChange={(event) => setSearchDraft(event.target.value)}
                  placeholder="Name, email, company, or interest"
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                />
              </div>
              <div>
                <label htmlFor="lead-status-filter">Status</label>
                <select
                  id="lead-status-filter"
                  value={statusFilter}
                  onChange={(event) => {
                    setOffset(0);
                    setStatusFilter(event.target.value as LeadStatus | "");
                  }}
                >
                  <option value="">All statuses</option>
                  <option value="new">new</option>
                  <option value="qualified">qualified</option>
                  <option value="contacted">contacted</option>
                  <option value="converted">converted</option>
                  <option value="lost">lost</option>
                  <option value="disqualified">disqualified</option>
                </select>
              </div>
              <button type="submit" className="btn-primary">
                Apply
              </button>
            </form>
          </search>

          {error && (
            <div role="alert" className="banner banner-error">
              {error}
            </div>
          )}

          {loading ? (
            <p className="muted" role="status">
              Loading leads...
            </p>
          ) : leads.length === 0 ? (
            <p className="muted">No leads matched your current filters.</p>
          ) : (
            <div
              tabIndex={0}
              role="region"
              aria-labelledby="leads-table-caption"
              className="table-wrapper"
            >
              <table>
                <caption id="leads-table-caption">
                  Workspace sales leads with separate completeness and qualification scores
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Lead</th>
                    <th scope="col">Status</th>
                    <th scope="col">Completeness</th>
                    <th scope="col">Qualification</th>
                  </tr>
                </thead>
                <tbody>
                  {leads.map((lead) => (
                    <tr
                      key={lead.id}
                      className={selectedLead?.id === lead.id ? "selected" : undefined}
                    >
                      <th scope="row">
                        <button
                          type="button"
                          className="link-btn"
                          onClick={() => setSelectedLead(lead)}
                        >
                          {lead.contact_name ?? lead.company ?? "Unnamed Lead"}
                        </button>
                        <div className="muted">{lead.company ?? lead.contact_email ?? "—"}</div>
                      </th>
                      <td data-label="Status">
                        <span className={`badge badge-${lead.status}`}>{lead.status}</span>
                      </td>
                      <td data-label="Completeness">
                        {lead.completeness_score !== null ? lead.completeness_score : "—"}
                      </td>
                      <td data-label="Qualification">
                        {lead.qualification_score !== null ? lead.qualification_score : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="row space-between">
            <button
              type="button"
              className="btn-outline"
              disabled={offset === 0 || loading}
              onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
            >
              Previous
            </button>
            <span className="muted">
              Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of{" "}
              {total}
            </span>
            <button
              type="button"
              className="btn-outline"
              disabled={offset + PAGE_SIZE >= total || loading}
              onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
            >
              Next
            </button>
          </div>
        </section>

        <div>
          {selectedLead ? (
            <LeadDetailPanel
              client={client}
              lead={selectedLead}
              principal={principal}
              onLeadUpdated={handleLeadUpdated}
              onUnauthorized={onUnauthorized}
            />
          ) : (
            <div className="card">
              <p className="muted">Select a lead from the list to inspect scores and manage follow-up drafts.</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
