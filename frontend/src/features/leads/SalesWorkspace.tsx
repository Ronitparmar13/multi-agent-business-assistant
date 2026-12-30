import { useCallback, useEffect, useState, type FormEvent } from "react";

import { BentoProgressVisual, MagicBento } from "../../components/MagicBento";
import { WorkspaceMenubar, type WorkspaceMenuItem } from "../../components/WorkspaceMenubar";
import { SalesApiError, type SalesApiClient } from "../../services/salesApi";
import type { LeadRecord, LeadStatus, PrincipalInfo } from "../../types/sales";
import { LeadDetailPanel } from "./LeadDetailPanel";

const PAGE_SIZE = 20;

interface SalesWorkspaceProps {
  client: SalesApiClient;
  principal: PrincipalInfo;
  isActive?: boolean;
  onUnauthorized: () => void;
}

type SalesMenuTab = "overview" | "intake" | "leads" | "callbacks";

export function SalesWorkspace({
  client,
  principal,
  isActive = true,
  onUnauthorized,
}: SalesWorkspaceProps) {
  const [activeView, setActiveView] = useState<SalesMenuTab>("overview");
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
    if (isActive) {
      void loadLeads();
    }
  }, [isActive, loadLeads]);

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

  function isCallbackLead(lead: LeadRecord): boolean {
    return (
      lead.status === "new" &&
      (lead.source === "chat_callback" || lead.source === "chat_order")
    );
  }

  const callbackLeads = leads.filter(isCallbackLead);
  const callbackCount = callbackLeads.length;
  const orderRequestCount = leads.filter((l) => l.source === "chat_order").length;
  const completedCount = leads.filter((l) => l.status !== "new").length;
  const statusCounts = {
    new: leads.filter((l) => l.status === "new").length,
    qualified: leads.filter((l) => l.status === "qualified").length,
    contacted: leads.filter((l) => l.status === "contacted").length,
    converted: leads.filter((l) => l.status === "converted").length,
  };

  const menuItems: Array<WorkspaceMenuItem<SalesMenuTab>> = [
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
    ...(principal.can_generate_drafts
      ? [
          {
            id: "intake" as const,
            label: "Process Inquiry",
            icon: (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M12 5v14M5 12h14" />
              </svg>
            ),
          },
        ]
      : []),
    {
      id: "leads",
      label: "Leads & Pipeline",
      badge: total,
      badgeTone: total > 0 ? "accent" : "neutral",
      icon: (
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
          <circle cx="9" cy="7" r="4" />
          <path d="M23 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75" />
        </svg>
      ),
    },
    {
      id: "callbacks",
      label: "Follow-Ups & Callbacks",
      badge: callbackCount,
      badgeTone: callbackCount > 0 ? "warn" : "ok",
      icon: (
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.127.96.361 1.903.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.907.339 1.85.573 2.81.7A2 2 0 0 1 22 16.92z" />
        </svg>
      ),
    },
  ];

  function renderLeadListAndDetail(mode: "all" | "callbacks") {
    const visibleLeads = mode === "callbacks" ? callbackLeads : leads;
    const activeDetailLead =
      mode === "callbacks"
        ? (selectedLead && isCallbackLead(selectedLead) ? selectedLead : callbackLeads[0] ?? null)
        : selectedLead;

    return (
      <div className="workspace-grid">
        <section className="card stack" aria-labelledby={`leads-heading-${mode}`}>
          <div className="row space-between">
            <h2 id={`leads-heading-${mode}`} style={{ margin: 0 }}>
              {mode === "callbacks"
                ? `Needs Call / Email (${callbackCount})`
                : `Leads (${total})`}
            </h2>
            <button
              type="button"
              className="btn-outline btn-sm"
              onClick={() => void loadLeads()}
              disabled={loading}
            >
              Refresh
            </button>
          </div>

          {mode === "all" && (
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
          )}

          {mode === "callbacks" && (
            <p className="muted" style={{ margin: 0, fontSize: "0.86rem" }}>
              Open chat order enquiries and consultant callback requests awaiting a phone call or
              follow-up email. Mark them completed or converted on the right panel.
            </p>
          )}

          {error && (
            <div role="alert" className="banner banner-error">
              {error}
            </div>
          )}

          {loading ? (
            <p className="muted" role="status">
              Loading leads...
            </p>
          ) : visibleLeads.length === 0 ? (
            <div className="empty-state stack" style={{ alignItems: "flex-start" }}>
              <span>
                {mode === "callbacks"
                  ? "No pending chat callback or order requests on this page."
                  : "No leads matched your current filters."}
              </span>
              {mode === "callbacks" && (
                <button
                  type="button"
                  className="btn-outline btn-sm"
                  onClick={() => setActiveView("leads")}
                >
                  View all leads
                </button>
              )}
            </div>
          ) : (
            <div
              tabIndex={0}
              role="region"
              aria-labelledby={`leads-table-caption-${mode}`}
              className="table-wrapper"
            >
              <table>
                <caption id={`leads-table-caption-${mode}`}>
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
                  {visibleLeads.map((lead) => (
                    <tr
                      key={lead.id}
                      className={activeDetailLead?.id === lead.id ? "selected" : undefined}
                    >
                      <th scope="row">
                        <button
                          type="button"
                          className="link-btn"
                          onClick={() => setSelectedLead(lead)}
                        >
                          {lead.contact_name ?? lead.company ?? "Unnamed Lead"}
                        </button>
                        <div className="muted">
                          {lead.company ?? lead.contact_email ?? lead.contact_phone ?? "—"}
                        </div>
                        {(lead.callback_topic || lead.interest) && (
                          <div className="muted" style={{ fontSize: "0.78rem", marginTop: "0.15rem" }}>
                            Topic: {lead.callback_topic || lead.interest}
                          </div>
                        )}
                        {isCallbackLead(lead) && (
                          <span className="badge badge-warn" style={{ marginTop: "0.25rem" }}>
                            {lead.source === "chat_order"
                              ? "Order · Call / Email"
                              : "Consultant Call / Email"}
                          </span>
                        )}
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
              className="btn-outline btn-sm"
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
              className="btn-outline btn-sm"
              disabled={offset + PAGE_SIZE >= total || loading}
              onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
            >
              Next
            </button>
          </div>
        </section>

        <div>
          {activeDetailLead ? (
            <LeadDetailPanel
              client={client}
              lead={activeDetailLead}
              principal={principal}
              onLeadUpdated={handleLeadUpdated}
              onUnauthorized={onUnauthorized}
            />
          ) : (
            <div className="card">
              <p className="muted">
                {mode === "callbacks"
                  ? "Select a pending callback request to inspect contact details, draft a follow-up email, or close the request."
                  : "Select a lead from the list to inspect scores and manage follow-up drafts."}
              </p>
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="stack">
      <WorkspaceMenubar
        items={menuItems}
        activeId={activeView}
        onChange={setActiveView}
        ariaLabel="Sales Agent sections"
        trailing={
          <button
            type="button"
            className="btn-outline btn-sm"
            onClick={() => void loadLeads()}
            disabled={loading}
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
        }
      />

      {activeView === "overview" && (
        <div className="stack">
          <MagicBento
            columns={4}
            rowHeight={122}
            gap={12}
            radius={14}
            theme="light"
            glowColor="#0f766e"
            enableBorderGlow
            enableSpotlight
            spotlightRadius={230}
            enableStars
            particleCount={12}
            enableTilt
            clickEffect
            ariaLabel="Sales callback summary"
            items={[
              {
                id: "sales-total",
                label: "Total Leads",
                glowColor: "#0f766e",
                onClick: () => setActiveView("leads"),
                ariaLabel: "Open Leads & Pipeline",
                visual: (
                  <BentoProgressVisual
                    displayValue={String(total)}
                    note="Open pipeline"
                    percent={total > 0 ? 100 : 0}
                    accentColor="#0f766e"
                  />
                ),
              },
              {
                id: "sales-callbacks",
                label: "Needs Call / Email",
                glowColor: callbackCount > 0 ? "#d97706" : "#0e7490",
                onClick: () => setActiveView("callbacks"),
                ariaLabel: "Open Follow-Ups & Callbacks queue",
                visual: (
                  <BentoProgressVisual
                    displayValue={String(callbackCount)}
                    note={
                      leads.length > 0
                        ? `${Math.round((callbackCount / leads.length) * 100)}% of page`
                        : "0 pending"
                    }
                    percent={leads.length > 0 ? (callbackCount / leads.length) * 100 : 0}
                    valueColor={callbackCount > 0 ? "var(--warn)" : undefined}
                    accentColor={callbackCount > 0 ? "#d97706" : "#0e7490"}
                  />
                ),
              },
              {
                id: "sales-completed",
                label: "Completed / Closed",
                glowColor: "#059669",
                onClick: () => setActiveView("leads"),
                ariaLabel: "View closed leads",
                visual: (
                  <BentoProgressVisual
                    displayValue={String(completedCount)}
                    note={
                      leads.length > 0
                        ? `${Math.round((completedCount / leads.length) * 100)}% closed`
                        : "0 closed"
                    }
                    percent={leads.length > 0 ? (completedCount / leads.length) * 100 : 0}
                    valueColor={completedCount > 0 ? "var(--ok)" : undefined}
                    accentColor="#059669"
                  />
                ),
              },
              {
                id: "sales-orders",
                label: "Chat Order Enquiries",
                glowColor: "#1d4ed8",
                onClick: () => setActiveView("callbacks"),
                ariaLabel: "View chat order enquiries",
                visual: (
                  <BentoProgressVisual
                    displayValue={String(orderRequestCount)}
                    note={
                      leads.length > 0
                        ? `${Math.round((orderRequestCount / leads.length) * 100)}% from chat`
                        : "0 from chat"
                    }
                    percent={leads.length > 0 ? (orderRequestCount / leads.length) * 100 : 0}
                    valueColor={orderRequestCount > 0 ? "var(--accent)" : undefined}
                    accentColor="#1d4ed8"
                  />
                ),
              },
            ]}
          />

          <section className="card stack">
            <div className="row space-between">
              <div>
                <h3 style={{ margin: 0 }}>Pipeline Status Breakdown</h3>
                <p className="muted" style={{ margin: "0.15rem 0 0", fontSize: "0.86rem" }}>
                  Current page distribution across lead lifecycle stages.
                </p>
              </div>
              <div className="row" style={{ gap: "0.5rem" }}>
                {principal.can_generate_drafts && (
                  <button
                    type="button"
                    className="btn-outline btn-sm"
                    onClick={() => setActiveView("intake")}
                  >
                    + Process Inquiry
                  </button>
                )}
                <button
                  type="button"
                  className="btn-primary btn-sm"
                  onClick={() => setActiveView(callbackCount > 0 ? "callbacks" : "leads")}
                >
                  {callbackCount > 0 ? `Open ${callbackCount} callback(s) →` : "Open Leads →"}
                </button>
              </div>
            </div>

            <MagicBento
              columns={4}
              rowHeight="auto"
              gap={12}
              radius={14}
              theme="light"
              glowColor="#0f766e"
              enableBorderGlow
              enableSpotlight
              spotlightRadius={210}
              clickEffect
              intro={false}
              ariaLabel="Lead lifecycle counts"
              items={[
                {
                  id: "stage-new",
                  label: "New",
                  glowColor: "#d97706",
                  visual: (
                    <BentoProgressVisual
                      displayValue={String(statusCounts.new)}
                      note="Awaiting review"
                      percent={leads.length > 0 ? (statusCounts.new / leads.length) * 100 : 0}
                      accentColor="#d97706"
                    />
                  ),
                },
                {
                  id: "stage-qualified",
                  label: "Qualified",
                  glowColor: "#0e7490",
                  visual: (
                    <BentoProgressVisual
                      displayValue={String(statusCounts.qualified)}
                      note="Verified interest"
                      percent={leads.length > 0 ? (statusCounts.qualified / leads.length) * 100 : 0}
                      accentColor="#0e7490"
                    />
                  ),
                },
                {
                  id: "stage-contacted",
                  label: "Contacted",
                  glowColor: "#0f766e",
                  visual: (
                    <BentoProgressVisual
                      displayValue={String(statusCounts.contacted)}
                      note="Call / email done"
                      percent={leads.length > 0 ? (statusCounts.contacted / leads.length) * 100 : 0}
                      accentColor="#0f766e"
                    />
                  ),
                },
                {
                  id: "stage-converted",
                  label: "Converted",
                  glowColor: "#059669",
                  visual: (
                    <BentoProgressVisual
                      displayValue={String(statusCounts.converted)}
                      note="Closed won"
                      percent={leads.length > 0 ? (statusCounts.converted / leads.length) * 100 : 0}
                      accentColor="#059669"
                    />
                  ),
                },
              ]}
            />
          </section>
        </div>
      )}

      {activeView === "intake" && principal.can_generate_drafts && (
        <section className="card stack" aria-labelledby="create-lead-heading">
          <div>
            <h2 id="create-lead-heading" style={{ marginBlockEnd: "0.2rem" }}>
              Process Customer Conversation
            </h2>
            <p className="muted" style={{ margin: 0 }}>
              Paste a customer inquiry to extract validated contact fields, compute separate
              completeness and qualification scores, and persist the lead securely.
            </p>
          </div>
          {createMessage && (
            <div role="status" className="banner banner-success row space-between">
              <span>{createMessage}</span>
              <button
                type="button"
                className="btn-outline btn-sm"
                onClick={() => setActiveView("leads")}
              >
                Inspect in Leads →
              </button>
            </div>
          )}
          {createError && (
            <div role="alert" className="banner banner-error">
              {createError}
            </div>
          )}
          <form onSubmit={handleCreateLead} className="stack">
            <div className="field">
              <label htmlFor="lead-query-input">
                Customer inquiry text <span aria-hidden="true">*</span>
              </label>
              <textarea
                id="lead-query-input"
                name="query"
                rows={7}
                required
                maxLength={8000}
                value={newQuery}
                onChange={(event) => setNewQuery(event.target.value)}
                placeholder="Paste customer chat, email, or call notes..."
                aria-describedby="lead-query-help"
              />
              <span id="lead-query-help" className="muted">
                Extracted values are validated deterministically. Missing fields never receive
                positive qualification credit.
              </span>
            </div>
            <div className="row space-between">
              <div style={{ minWidth: "220px" }}>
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

      {activeView === "leads" && renderLeadListAndDetail("all")}
      {activeView === "callbacks" && renderLeadListAndDetail("callbacks")}
    </div>
  );
}
