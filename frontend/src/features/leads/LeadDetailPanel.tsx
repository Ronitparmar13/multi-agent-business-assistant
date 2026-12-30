import { useEffect, useState, type FormEvent } from "react";

import { SalesApiError, type SalesApiClient } from "../../services/salesApi";
import type {
  LeadRecord,
  LeadStatus,
  PrincipalInfo,
  SignalContribution,
  SignalProvenance,
  UpdateLeadPayload,
} from "../../types/sales";
import { FollowUpPanel } from "./FollowUpPanel";

const LEAD_STATUSES: LeadStatus[] = [
  "new",
  "qualified",
  "contacted",
  "converted",
  "lost",
  "disqualified",
];

const PROVENANCE_LABELS: Record<SignalProvenance, string> = {
  conversation_extracted: "Conversation extracted",
  manually_verified: "Manually verified",
  rejected: "Rejected",
  missing: "Missing",
};

function resolveProvenance(sig: SignalContribution): SignalProvenance {
  if (sig.provenance) return sig.provenance;
  if (sig.status === "awarded") return "conversation_extracted";
  if (sig.status === "rejected") return "rejected";
  return "missing";
}

function normalizeInput(value: string): string | null {
  const cleaned = value.trim().replace(/\s+/g, " ");
  return cleaned || null;
}

interface LeadDetailPanelProps {
  client: SalesApiClient;
  lead: LeadRecord;
  principal: PrincipalInfo;
  onLeadUpdated: (lead: LeadRecord) => void;
  onUnauthorized: () => void;
}

export function LeadDetailPanel({
  client,
  lead,
  principal,
  onLeadUpdated,
  onUnauthorized,
}: LeadDetailPanelProps) {
  const [status, setStatus] = useState<LeadStatus>(lead.status);
  const [contactName, setContactName] = useState(lead.contact_name ?? "");
  const [contactEmail, setContactEmail] = useState(lead.contact_email ?? "");
  const [contactPhone, setContactPhone] = useState(lead.contact_phone ?? "");
  const [company, setCompany] = useState(lead.company ?? "");
  const [interest, setInterest] = useState(lead.interest ?? "");
  const [budget, setBudget] = useState(lead.budget ?? "");
  const [timeline, setTimeline] = useState(lead.timeline ?? "");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lastLeadId, setLastLeadId] = useState(lead.id);
  const [activeLeadTab, setActiveLeadTab] = useState<"overview" | "email">("overview");

  const isDirty =
    status !== lead.status ||
    normalizeInput(contactName) !== (lead.contact_name ?? null) ||
    normalizeInput(contactEmail) !== (lead.contact_email ?? null) ||
    normalizeInput(contactPhone) !== (lead.contact_phone ?? null) ||
    normalizeInput(company) !== (lead.company ?? null) ||
    normalizeInput(interest) !== (lead.interest ?? null) ||
    normalizeInput(budget) !== (lead.budget ?? null) ||
    normalizeInput(timeline) !== (lead.timeline ?? null);

  useEffect(() => {
    const switchedLead = lead.id !== lastLeadId;
    if (switchedLead || !isDirty) {
      if (switchedLead) {
        setActiveLeadTab("overview");
      }
      setStatus(lead.status);
      setContactName(lead.contact_name ?? "");
      setContactEmail(lead.contact_email ?? "");
      setContactPhone(lead.contact_phone ?? "");
      setCompany(lead.company ?? "");
      setInterest(lead.interest ?? "");
      setBudget(lead.budget ?? "");
      setTimeline(lead.timeline ?? "");
      if (switchedLead) {
        setLastLeadId(lead.id);
        setMessage(null);
        setError(null);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lead.id, lead.version, lead.updated_at]);

  async function handleSaveLead(event: FormEvent) {
    event.preventDefault();
    setMessage(null);
    setError(null);

    const payload: UpdateLeadPayload = {};
    const nextName = normalizeInput(contactName);
    const nextEmail = normalizeInput(contactEmail);
    const nextPhone = normalizeInput(contactPhone);
    const nextCompany = normalizeInput(company);
    const nextInterest = normalizeInput(interest);
    const nextBudget = normalizeInput(budget);
    const nextTimeline = normalizeInput(timeline);

    if (status !== lead.status) payload.status = status;
    if (nextName !== (lead.contact_name ?? null)) payload.contact_name = nextName;
    if (nextEmail !== (lead.contact_email ?? null)) payload.contact_email = nextEmail;
    if (nextPhone !== (lead.contact_phone ?? null)) payload.contact_phone = nextPhone;
    if (nextCompany !== (lead.company ?? null)) payload.company = nextCompany;
    if (nextInterest !== (lead.interest ?? null)) payload.interest = nextInterest;
    if (nextBudget !== (lead.budget ?? null)) payload.budget = nextBudget;
    if (nextTimeline !== (lead.timeline ?? null)) payload.timeline = nextTimeline;

    if (Object.keys(payload).length === 0) {
      setMessage("No changes to save.");
      return;
    }

    setSaving(true);
    try {
      const updated = await client.updateLead(lead.id, {
        expected_version: lead.version,
        ...payload,
      });
      setStatus(updated.status);
      setContactName(updated.contact_name ?? "");
      setContactEmail(updated.contact_email ?? "");
      setContactPhone(updated.contact_phone ?? "");
      setCompany(updated.company ?? "");
      setInterest(updated.interest ?? "");
      setBudget(updated.budget ?? "");
      setTimeline(updated.timeline ?? "");
      onLeadUpdated(updated);
      setMessage("Lead updated and scores recalculated.");
    } catch (err) {
      if (err instanceof SalesApiError) {
        if (err.status === 401) {
          onUnauthorized();
          return;
        }
        if (err.status === 409) {
          setError(
            "This lead was updated by another user. Refresh the list to load the latest version before saving again."
          );
          return;
        }
        setError(err.message);
      } else {
        setError("Failed to update lead.");
      }
    } finally {
      setSaving(false);
    }
  }

  const qualSignals = lead.qualification_breakdown
    ? Object.values(lead.qualification_breakdown.breakdown)
    : [];

  async function handleQuickCloseStatus(nextStatus: "contacted" | "converted") {
    setSaving(true);
    setMessage(null);
    setError(null);
    try {
      const updated = await client.updateLead(lead.id, {
        expected_version: lead.version,
        status: nextStatus,
      });
      setStatus(updated.status);
      onLeadUpdated(updated);
      setMessage(
        nextStatus === "contacted"
          ? "Call / email marked completed and request closed."
          : "Request closed and marked converted."
      );
    } catch (err) {
      if (err instanceof SalesApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to update request status.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="card stack">
      <div className="row space-between">
        <div>
          <h2 style={{ marginBlockEnd: "0.2rem" }}>
            {lead.contact_name ?? lead.company ?? "Unnamed Lead"}
          </h2>
          <p className="muted mono" style={{ margin: 0 }}>
            ID: {lead.id}
          </p>
        </div>
        <span className={`badge badge-${lead.status}`}>{lead.status}</span>
      </div>

      <div className="subtab-bar" role="tablist" aria-label="Lead workspace sections">
        <button
          type="button"
          role="tab"
          aria-selected={activeLeadTab === "overview"}
          className={`subtab-btn ${activeLeadTab === "overview" ? "subtab-active" : ""}`}
          onClick={() => setActiveLeadTab("overview")}
        >
          Overview &amp; Scores
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeLeadTab === "email"}
          className={`subtab-btn ${activeLeadTab === "email" ? "subtab-active" : ""}`}
          onClick={() => setActiveLeadTab("email")}
        >
          Follow-Up Email
        </button>
        {principal.can_generate_drafts && activeLeadTab !== "email" && (
          <button
            type="button"
            className="btn-primary btn-sm"
            style={{ marginInlineStart: "auto" }}
            onClick={() => setActiveLeadTab("email")}
          >
            Draft / Send Email
          </button>
        )}
      </div>

      {activeLeadTab === "email" && (
        <FollowUpPanel
          client={client}
          leadId={lead.id}
          principal={principal}
          onUnauthorized={onUnauthorized}
        />
      )}

      {activeLeadTab === "overview" && (
      <>

      {(lead.source === "chat_order" || lead.source === "chat_callback") &&
        lead.status === "new" && (
          <div className="banner banner-warn stack" role="status" style={{ gap: "0.55rem" }}>
            <div>
              <strong>
                Action needed —{" "}
                {lead.source === "chat_order"
                  ? "Order Enquiry (Phone Call / Email Follow-up)"
                  : "Consultant Callback (Phone Call / Email Follow-up)"}
              </strong>
              <div style={{ marginTop: "0.2rem" }}>
                <strong>Topic:</strong>{" "}
                {lead.callback_topic || lead.interest || "Product consultation & quote"}
              </div>
              <div style={{ marginTop: "0.15rem" }}>
                <strong>Phone:</strong> {lead.contact_phone || "not provided yet"} ·{" "}
                <strong>Email:</strong> {lead.contact_email || "not provided yet"}
                {lead.budget ? ` · Budget: ${lead.budget}` : ""}
              </div>
            </div>
            {principal.can_edit_leads && (
              <div className="row" style={{ gap: "0.5rem" }}>
                <button
                  type="button"
                  className="btn-primary btn-sm"
                  disabled={saving}
                  onClick={() => void handleQuickCloseStatus("contacted")}
                >
                  {saving ? "Closing..." : "Mark Call / Email Completed"}
                </button>
                <button
                  type="button"
                  className="btn-outline btn-sm"
                  disabled={saving}
                  onClick={() => void handleQuickCloseStatus("converted")}
                >
                  Close &amp; Convert
                </button>
                {principal.can_generate_drafts && (
                  <button
                    type="button"
                    className="btn-outline btn-sm"
                    onClick={() => setActiveLeadTab("email")}
                  >
                    Draft / Send Email
                  </button>
                )}
              </div>
            )}
          </div>
        )}

      {(lead.source === "chat_order" || lead.source === "chat_callback") &&
        (lead.status === "contacted" || lead.status === "converted") && (
          <div className="banner banner-success" role="status">
            <strong>
              {lead.status === "converted"
                ? "Request Closed — Converted"
                : "Call / Email Completed — Request Closed"}
            </strong>
            <div style={{ marginTop: "0.15rem" }}>
              <strong>Topic:</strong>{" "}
              {lead.callback_topic || lead.interest || "Product consultation & quote"}
            </div>
          </div>
        )}

      <section aria-label="Lead scores" className="stack">
        <div className="scores-grid">
          <div className="score-tile">
            <div className="muted">Completeness Score</div>
            <div className="score-value">
              {lead.completeness_score !== null ? `${lead.completeness_score}/100` : "—"}
            </div>
            <div className="muted mono">
              {lead.completeness_rubric_version ?? "lead_data_completeness_v1"}
            </div>
          </div>
          <div className="score-tile">
            <div className="muted">Qualification Score</div>
            <div className="score-value">
              {lead.qualification_score !== null ? `${lead.qualification_score}/100` : "—"}
            </div>
            <div className="muted mono">
              {lead.qualification_rubric_version ?? "lead_qualification_v1"}
            </div>
          </div>
        </div>
        <p className="muted" style={{ margin: 0 }}>
          {lead.scoring_disclaimer}
        </p>

        {qualSignals.length > 0 && (
          <details open>
            <summary style={{ cursor: "pointer", fontWeight: 600 }}>
              Qualification signal breakdown & provenance
            </summary>
            <ul className="signal-list">
              {qualSignals.map((sig) => {
                const provenance = resolveProvenance(sig);
                return (
                  <li key={sig.field} className="signal-item">
                    <div className="row space-between">
                      <span>
                        <strong>{sig.field}</strong>{" "}
                        <span className="mono">
                          ({sig.points_awarded}/{sig.max_points})
                        </span>
                      </span>
                      <span className={`prov-badge prov-${provenance}`}>
                        {PROVENANCE_LABELS[provenance]}
                      </span>
                    </div>
                    <div className="muted" style={{ marginTop: "0.25rem" }}>
                      {sig.status} — {sig.reason}
                    </div>
                    {provenance === "conversation_extracted" && sig.evidence && (
                      <div className="muted" style={{ marginTop: "0.15rem" }}>
                        Quote: “{sig.evidence}”
                      </div>
                    )}
                    {provenance === "manually_verified" && (
                      <div className="muted" style={{ marginTop: "0.15rem" }}>
                        No conversation quote — verified by{" "}
                        <span className="mono">{sig.verified_by ?? "operator"}</span>
                        {sig.verified_at
                          ? ` on ${new Date(sig.verified_at).toLocaleString()}`
                          : ""}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </details>
        )}
      </section>

      <hr style={{ border: "none", borderTop: "1px solid var(--border-subtle)" }} />

      <section aria-labelledby="lead-details-heading">
        <h3 id="lead-details-heading">Lead Record</h3>
        {message && (
          <div role="status" className="banner banner-success" style={{ marginBlockEnd: "0.75rem" }}>
            {message}
          </div>
        )}
        {error && (
          <div role="alert" className="banner banner-error" style={{ marginBlockEnd: "0.75rem" }}>
            {error}
          </div>
        )}

        <form onSubmit={handleSaveLead}>
          <div className="detail-fields-grid">
            <div className="field">
              <label htmlFor="detail-name">Contact name</label>
              <input
                id="detail-name"
                type="text"
                maxLength={255}
                value={contactName}
                onChange={(event) => setContactName(event.target.value)}
                disabled={!principal.can_edit_leads}
              />
            </div>
            <div className="field">
              <label htmlFor="detail-email">Contact email</label>
              <input
                id="detail-email"
                type="email"
                maxLength={255}
                value={contactEmail}
                onChange={(event) => setContactEmail(event.target.value)}
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                disabled={!principal.can_edit_leads}
              />
            </div>
            <div className="field">
              <label htmlFor="detail-phone">Contact phone</label>
              <input
                id="detail-phone"
                type="tel"
                maxLength={64}
                value={contactPhone}
                onChange={(event) => setContactPhone(event.target.value)}
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                disabled={!principal.can_edit_leads}
              />
            </div>
            <div className="field">
              <label htmlFor="detail-company">Company</label>
              <input
                id="detail-company"
                type="text"
                maxLength={255}
                value={company}
                onChange={(event) => setCompany(event.target.value)}
                disabled={!principal.can_edit_leads}
              />
            </div>
            <div className="field">
              <label htmlFor="detail-status">Status</label>
              <select
                id="detail-status"
                value={status}
                onChange={(event) => setStatus(event.target.value as LeadStatus)}
                disabled={!principal.can_edit_leads}
              >
                {LEAD_STATUSES.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="detail-budget">Budget</label>
              <input
                id="detail-budget"
                type="text"
                maxLength={128}
                value={budget}
                onChange={(event) => setBudget(event.target.value)}
                disabled={!principal.can_edit_leads}
              />
            </div>
            <div className="field">
              <label htmlFor="detail-timeline">Timeline</label>
              <input
                id="detail-timeline"
                type="text"
                maxLength={128}
                value={timeline}
                onChange={(event) => setTimeline(event.target.value)}
                disabled={!principal.can_edit_leads}
              />
            </div>
          </div>

          <div className="field">
            <label htmlFor="detail-interest">Stated business interest</label>
            <textarea
              id="detail-interest"
              maxLength={2000}
              value={interest}
              onChange={(event) => setInterest(event.target.value)}
              disabled={!principal.can_edit_leads}
              aria-describedby="detail-interest-help"
            />
            <span id="detail-interest-help" className="muted">
              Manual edits are recorded as operator-verified without fabricating a conversation quote.
            </span>
          </div>

          {principal.can_edit_leads ? (
            <button type="submit" className="btn-primary" disabled={saving}>
              {saving ? "Saving..." : "Save lead changes"}
            </button>
          ) : (
            <p className="muted">Read-only access: your role cannot modify leads or approve emails.</p>
          )}
        </form>
      </section>
      </>
      )}
    </div>
  );
}
