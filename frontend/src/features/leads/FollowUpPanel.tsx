import { useCallback, useEffect, useState, type FormEvent } from "react";

import { SalesApiError, type SalesApiClient } from "../../services/salesApi";
import type {
  DeliveryStatusResponse,
  FollowUpDraft,
  PrincipalInfo,
} from "../../types/sales";

interface FollowUpPanelProps {
  client: SalesApiClient;
  leadId: string;
  principal: PrincipalInfo;
  onUnauthorized: () => void;
}

export function FollowUpPanel({
  client,
  leadId,
  principal,
  onUnauthorized,
}: FollowUpPanelProps) {
  const [drafts, setDrafts] = useState<FollowUpDraft[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [contextInput, setContextInput] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editSubject, setEditSubject] = useState("");
  const [editBody, setEditBody] = useState("");
  const [editRecipient, setEditRecipient] = useState("");
  const [rejectReasons, setRejectReasons] = useState<Record<string, string>>({});
  const [deliveryMap, setDeliveryMap] = useState<Record<string, DeliveryStatusResponse>>({});
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const handleApiError = useCallback(
    (err: unknown) => {
      if (err instanceof SalesApiError) {
        if (err.status === 401) {
          onUnauthorized();
          return;
        }
        setErrorMessage(
          err.requestId ? `${err.message} (Ref: ${err.requestId})` : err.message
        );
        return;
      }
      setErrorMessage("Unexpected error while communicating with the API.");
    },
    [onUnauthorized]
  );

  const loadDrafts = useCallback(async () => {
    setLoading(true);
    setErrorMessage(null);
    try {
      const response = await client.listLeadDrafts(leadId);
      setDrafts(response.items);
    } catch (err) {
      handleApiError(err);
    } finally {
      setLoading(false);
    }
  }, [client, leadId, handleApiError]);

  useEffect(() => {
    setEditingId(null);
    setDeliveryMap({});
    setStatusMessage(null);
    void loadDrafts();
  }, [leadId, loadDrafts]);

  async function handleGenerate(event: FormEvent) {
    event.preventDefault();
    setGenerating(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const res = await client.generateDraft(leadId, {
        conversation_context: contextInput.trim() || undefined,
      });
      setContextInput("");
      setStatusMessage(`Draft created in "${res.draft.status}" status. Review before approving.`);
      await loadDrafts();
    } catch (err) {
      handleApiError(err);
    } finally {
      setGenerating(false);
    }
  }

  function startEditing(draft: FollowUpDraft) {
    setEditingId(draft.id);
    setEditSubject(draft.subject);
    setEditBody(draft.body);
    setEditRecipient(draft.recipient_email ?? "");
    setErrorMessage(null);
    setStatusMessage(null);
  }

  async function handleSaveEdit(event: FormEvent, draftId: string) {
    event.preventDefault();
    setBusyId(draftId);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const res = await client.editDraft(draftId, {
        subject: editSubject.trim(),
        body: editBody.trim(),
        recipient_email: editRecipient.trim() || undefined,
        clear_recipient_email: !editRecipient.trim(),
      });
      setEditingId(null);
      setStatusMessage(`Draft updated (status: ${res.draft.status}).`);
      await loadDrafts();
    } catch (err) {
      handleApiError(err);
    } finally {
      setBusyId(null);
    }
  }

  async function runAction(
    draftId: string,
    label: string,
    action: () => Promise<unknown>
  ) {
    setBusyId(draftId);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      await action();
      setStatusMessage(label);
      await loadDrafts();
    } catch (err) {
      handleApiError(err);
    } finally {
      setBusyId(null);
    }
  }

  async function handleSend(draftId: string) {
    setBusyId(draftId);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const res = await client.sendDraft(draftId, `ui-send-${draftId}`);
      if (res.outcome === "failed") {
        setErrorMessage(res.sanitized_error ?? "Email delivery failed.");
      } else if (res.outcome === "already_sent") {
        setStatusMessage("Email was already sent; duplicate send blocked.");
      } else {
        setStatusMessage(
          `Email sent (${res.provider_message_id ?? "provider accepted"}).`
        );
      }
      const delivery = await client.getDeliveryStatus(draftId);
      setDeliveryMap((prev) => ({ ...prev, [draftId]: delivery }));
      await loadDrafts();
    } catch (err) {
      handleApiError(err);
    } finally {
      setBusyId(null);
    }
  }

  async function handleRefreshDelivery(draftId: string) {
    setBusyId(draftId);
    setErrorMessage(null);
    try {
      const delivery = await client.getDeliveryStatus(draftId);
      setDeliveryMap((prev) => ({ ...prev, [draftId]: delivery }));
    } catch (err) {
      handleApiError(err);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section aria-labelledby="followup-heading" className="stack">
      <div className="row space-between">
        <h3 id="followup-heading">Follow-Up Email Drafts</h3>
        <button
          type="button"
          className="btn-outline"
          onClick={() => void loadDrafts()}
          disabled={loading}
        >
          Refresh drafts
        </button>
      </div>

      {statusMessage && (
        <div role="status" aria-live="polite" className="banner banner-success">
          {statusMessage}
        </div>
      )}
      {errorMessage && (
        <div role="alert" aria-live="assertive" className="banner banner-error">
          {errorMessage}
        </div>
      )}

      {principal.can_generate_drafts && (
        <form onSubmit={handleGenerate} aria-labelledby="generate-draft-label">
          <div className="field">
            <label id="generate-draft-label" htmlFor={`draft-ctx-${leadId}`}>
              Optional permitted conversation context
            </label>
            <textarea
              id={`draft-ctx-${leadId}`}
              name="conversation_context"
              maxLength={2000}
              value={contextInput}
              onChange={(event) => setContextInput(event.target.value)}
              aria-describedby={`draft-ctx-help-${leadId}`}
            />
            <span id={`draft-ctx-help-${leadId}`} className="muted">
              Generated drafts always start as unapproved drafts and never send automatically.
            </span>
          </div>
          <button type="submit" className="btn-primary" disabled={generating}>
            {generating ? "Generating draft..." : "Generate follow-up draft"}
          </button>
        </form>
      )}

      {loading ? (
        <p className="muted" role="status">
          Loading follow-up drafts...
        </p>
      ) : drafts.length === 0 ? (
        <p className="muted">No follow-up drafts exist for this lead yet.</p>
      ) : (
        <div className="stack">
          {drafts.map((draft) => {
            const isEditing = editingId === draft.id;
            const isBusy = busyId === draft.id;
            const delivery = deliveryMap[draft.id];
            const canEdit =
              principal.can_approve_and_send &&
              (draft.status === "draft" || draft.status === "pending_approval");
            const canSubmit =
              principal.can_approve_and_send &&
              (draft.status === "draft" || draft.status === "failed");
            const canApprove =
              principal.can_approve_and_send && draft.status === "pending_approval";
            const canReject =
              principal.can_approve_and_send &&
              (draft.status === "draft" ||
                draft.status === "pending_approval" ||
                draft.status === "failed");
            const canCancel =
              principal.can_approve_and_send &&
              draft.status !== "sent" &&
              draft.status !== "rejected" &&
              draft.status !== "cancelled";
            const canSend =
              principal.can_approve_and_send && draft.status === "approved";

            return (
              <article key={draft.id} className="draft-item stack">
                <div className="row space-between">
                  <span className={`badge badge-${draft.status}`}>
                    {draft.status.replace("_", " ")}
                  </span>
                  <span className="muted mono">
                    To: {draft.recipient_email ?? "Not set"}
                  </span>
                </div>

                {isEditing ? (
                  <form
                    onSubmit={(event) => void handleSaveEdit(event, draft.id)}
                    aria-label="Edit follow-up draft"
                  >
                    <div className="field">
                      <label htmlFor={`edit-recipient-${draft.id}`}>
                        Recipient email
                      </label>
                      <input
                        id={`edit-recipient-${draft.id}`}
                        type="email"
                        value={editRecipient}
                        onChange={(event) => setEditRecipient(event.target.value)}
                        autoCorrect="off"
                        autoCapitalize="none"
                        spellCheck={false}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor={`edit-subject-${draft.id}`}>Subject</label>
                      <input
                        id={`edit-subject-${draft.id}`}
                        type="text"
                        required
                        maxLength={255}
                        value={editSubject}
                        onChange={(event) => setEditSubject(event.target.value)}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor={`edit-body-${draft.id}`}>Body</label>
                      <textarea
                        id={`edit-body-${draft.id}`}
                        required
                        maxLength={8000}
                        value={editBody}
                        onChange={(event) => setEditBody(event.target.value)}
                      />
                    </div>
                    <div className="row">
                      <button type="submit" className="btn-primary" disabled={isBusy}>
                        Save changes
                      </button>
                      <button
                        type="button"
                        className="btn-outline"
                        onClick={() => setEditingId(null)}
                        disabled={isBusy}
                      >
                        Cancel edit
                      </button>
                    </div>
                  </form>
                ) : (
                  <>
                    <div>
                      <strong>{draft.subject}</strong>
                      <div className="draft-body-preview">{draft.body}</div>
                    </div>

                    {draft.approved_by && (
                      <p className="muted" style={{ margin: 0 }}>
                        Approved by <span className="mono">{draft.approved_by}</span>
                        {draft.approved_at ? ` on ${new Date(draft.approved_at).toLocaleString()}` : ""}
                      </p>
                    )}

                    {(draft.provider_message_id || draft.sent_at || draft.sanitized_error) && (
                      <div
                        className={`banner ${
                          draft.status === "sent" ? "banner-success" : "banner-warn"
                        }`}
                      >
                        {draft.status === "sent" && (
                          <div>
                            Sent{" "}
                            {draft.sent_at ? new Date(draft.sent_at).toLocaleString() : ""}
                            {draft.provider_message_id
                              ? ` · Message-ID: ${draft.provider_message_id}`
                              : ""}
                          </div>
                        )}
                        {draft.sanitized_error && (
                          <div>Note / error: {draft.sanitized_error}</div>
                        )}
                      </div>
                    )}

                    {delivery && (
                      <div className="banner banner-info">
                        Delivery status: <strong>{delivery.status}</strong> · Can send:{" "}
                        <strong>{delivery.can_send ? "Yes" : "No"}</strong>
                      </div>
                    )}

                    <div className="row">
                      {canEdit && (
                        <button
                          type="button"
                          className="btn-outline"
                          onClick={() => startEditing(draft)}
                          disabled={isBusy}
                        >
                          Edit draft
                        </button>
                      )}
                      {canSubmit && (
                        <button
                          type="button"
                          className="btn-primary"
                          onClick={() =>
                            void runAction(draft.id, "Draft submitted for approval.", () =>
                              client.submitDraft(draft.id)
                            )
                          }
                          disabled={isBusy}
                        >
                          Submit for approval
                        </button>
                      )}
                      {canApprove && (
                        <button
                          type="button"
                          className="btn-primary"
                          onClick={() =>
                            void runAction(draft.id, "Draft approved.", () =>
                              client.approveDraft(draft.id)
                            )
                          }
                          disabled={isBusy}
                        >
                          Approve
                        </button>
                      )}
                      {canSend && (
                        <button
                          type="button"
                          className="btn-primary"
                          onClick={() => void handleSend(draft.id)}
                          disabled={isBusy}
                        >
                          {isBusy ? "Sending..." : "Send approved email"}
                        </button>
                      )}
                      {canCancel && (
                        <button
                          type="button"
                          className="btn-outline"
                          onClick={() =>
                            void runAction(draft.id, "Draft cancelled.", () =>
                              client.cancelDraft(draft.id, rejectReasons[draft.id])
                            )
                          }
                          disabled={isBusy}
                        >
                          Cancel draft
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn-outline"
                        onClick={() => void handleRefreshDelivery(draft.id)}
                        disabled={isBusy}
                      >
                        Check delivery
                      </button>
                    </div>

                    {canReject && (
                      <div className="row">
                        <label
                          htmlFor={`reject-reason-${draft.id}`}
                          className="sr-only"
                        >
                          Rejection reason
                        </label>
                        <input
                          id={`reject-reason-${draft.id}`}
                          type="text"
                          placeholder="Optional rejection/cancellation reason"
                          value={rejectReasons[draft.id] ?? ""}
                          onChange={(event) =>
                            setRejectReasons((prev) => ({
                              ...prev,
                              [draft.id]: event.target.value,
                            }))
                          }
                          style={{ flex: "1 1 200px" }}
                        />
                        <button
                          type="button"
                          className="btn-danger"
                          onClick={() =>
                            void runAction(draft.id, "Draft rejected.", () =>
                              client.rejectDraft(draft.id, rejectReasons[draft.id])
                            )
                          }
                          disabled={isBusy}
                        >
                          Reject
                        </button>
                      </div>
                    )}
                  </>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
