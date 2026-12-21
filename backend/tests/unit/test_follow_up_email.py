from __future__ import annotations

import json
import smtplib
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from app.agents.sales_agent.auth import ActorContext, SalesAuthorizationError, SalesRole
from app.agents.sales_agent.email_drafts import (
    DraftGenerationError,
    DraftLeadNotFoundError,
    DraftLifecycleError,
    DraftNotFoundError,
    DraftValidationError,
    approve_follow_up_draft,
    cancel_follow_up_draft,
    edit_follow_up_draft,
    generate_follow_up_draft,
    reject_follow_up_draft,
    send_approved_follow_up,
    submit_follow_up_for_approval,
)
from app.agents.sales_agent.email_provider import (
    EmailConfigurationError,
    EmailSendResult,
    OutboundEmail,
    SMTPConfig,
    SMTPEmailProvider,
    sanitize_email_error,
)
from app.core.config import clear_settings_cache
from app.core.constants import SALES_NVIDIA_MODEL
from app.core.llm import generate_response, reset_nvidia_client
from app.database.lead_repository import create_lead
from app.database.models import FollowUpDraft, FollowUpDraftStatus


def _actor(
    workspace_id: str = "ws-alpha",
    *,
    actor_id: str = "rep-1",
    roles: frozenset[str] = frozenset({SalesRole.SALES_REP.value}),
    trusted: bool = True,
) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        workspace_id=workspace_id,
        roles=roles,
        trusted=trusted,
        auth_source="unit-test",
    )


class FakeEmailProvider:
    def __init__(
        self,
        *,
        from_email: str = "sales@novatech.example",
        result: EmailSendResult | None = None,
        raise_exc: Exception | None = None,
    ) -> None:
        self._from_email = from_email
        self._result = result or EmailSendResult(
            success=True,
            provider_message_id="<msg-123@novatech.example>",
        )
        self._raise_exc = raise_exc
        self.sent_messages: list[OutboundEmail] = []

    @property
    def from_email(self) -> str:
        return self._from_email

    def send(self, message: OutboundEmail) -> EmailSendResult:
        self.sent_messages.append(message)
        if self._raise_exc is not None:
            raise self._raise_exc
        return self._result


def _create_sample_lead(db_session, *, workspace_id: str = "ws-alpha", email: str | None = "asha@example.com"):
    lead = create_lead(
        db_session,
        workspace_id=workspace_id,
        contact_name="Asha Patel",
        contact_email=email,
        company="Example Tech",
        interest="bulk earbuds",
        budget="$12,000",
        timeline="Q2 2027",
    )
    db_session.commit()
    return lead


def test_generate_follow_up_draft_uses_provisional_ultra_model_and_never_auto_sends(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SALES_DRAFT_MODEL", raising=False)
    clear_settings_cache()

    lead = _create_sample_lead(db_session)
    captured: dict = {}

    def fake_llm(messages, *, model=None):
        captured["messages"] = messages
        captured["model"] = model
        return AIMessage(
            content=json.dumps(
                {
                    "subject": "Follow-up on bulk earbuds inquiry",
                    "body": (
                        "Hello Asha Patel,\n\n"
                        "Thank you for reaching out from Example Tech regarding bulk earbuds. "
                        "We noted your stated budget of $12,000 and Q2 2027 timeline. "
                        "Please reply with any questions or preferred next steps."
                    ),
                }
            )
        )

    res = generate_follow_up_draft(
        db_session,
        actor=_actor(),
        lead_id=lead.id,
        idempotency_key="draft-key-1",
        llm_fn=fake_llm,
    )
    db_session.commit()

    assert captured["model"] == SALES_NVIDIA_MODEL
    assert res.outcome == "created"
    assert res.model_used == SALES_NVIDIA_MODEL
    assert res.draft.status == FollowUpDraftStatus.DRAFT.value
    assert res.draft.lead_id == lead.id
    assert res.draft.recipient_email == "asha@example.com"
    assert res.draft.sent_at is None
    assert res.draft.approved_by is None

    # Idempotent retry skips second LLM call.
    def fail_if_called(*args, **kwargs):
        raise AssertionError("LLM should not be called on duplicate idempotency key")

    dup = generate_follow_up_draft(
        db_session,
        actor=_actor(),
        lead_id=lead.id,
        idempotency_key="draft-key-1",
        llm_fn=fail_if_called,
    )
    assert dup.outcome == "duplicate"
    assert dup.draft.id == res.draft.id
    assert db_session.query(FollowUpDraft).count() == 1


def test_generate_follow_up_draft_handles_incomplete_lead_gracefully(db_session) -> None:
    lead = create_lead(
        db_session,
        workspace_id="ws-alpha",
        interest="warehouse sensors",
    )
    db_session.commit()

    captured_payload: dict = {}

    def fake_llm(messages, *, model=None):
        captured_payload.update(json.loads(messages[1]["content"]))
        return AIMessage(
            content=json.dumps(
                {
                    "subject": "Following up on your warehouse sensors inquiry",
                    "body": (
                        "Hello,\n\n"
                        "Thank you for your interest in warehouse sensors. "
                        "Whenever you are ready, please reply with any questions."
                    ),
                }
            )
        )

    res = generate_follow_up_draft(
        db_session,
        actor=_actor(),
        lead_id=lead.id,
        llm_fn=fake_llm,
    )
    db_session.commit()

    assert captured_payload["validated_lead_fields"] == {"interest": "warehouse sensors"}
    assert res.draft.recipient_email is None
    assert res.draft.status == FollowUpDraftStatus.DRAFT.value


@pytest.mark.parametrize(
    "bad_body,expected_fragment",
    [
        ("We can offer you a 20% discount today.", "fabricated_discount"),
        ("Let us start a free trial immediately.", "fabricated_free_offer"),
        ("We guarantee ROI within 30 days.", "fabricated_guarantee"),
        ("We have scheduled a call for Tuesday at 10am.", "fabricated_meeting"),
        ("Thank you for confirming your purchase with us.", "fabricated_agreement"),
        ("Estimated price is $99,999 for the package.", "ungrounded currency amount"),
    ],
)
def test_generate_follow_up_draft_rejects_fabricated_claims(
    db_session,
    bad_body: str,
    expected_fragment: str,
) -> None:
    lead = _create_sample_lead(db_session)

    def fake_llm(messages, *, model=None):
        return AIMessage(content=json.dumps({"subject": "Quick follow-up", "body": bad_body}))

    with pytest.raises(DraftGenerationError, match=expected_fragment):
        generate_follow_up_draft(
            db_session,
            actor=_actor(),
            lead_id=lead.id,
            llm_fn=fake_llm,
        )

    assert db_session.query(FollowUpDraft).count() == 0


def test_generate_follow_up_draft_rejects_cross_workspace_lead(db_session) -> None:
    lead_alpha = _create_sample_lead(db_session, workspace_id="ws-alpha")

    with pytest.raises(DraftLeadNotFoundError):
        generate_follow_up_draft(
            db_session,
            actor=_actor("ws-beta"),
            lead_id=lead_alpha.id,
            llm_fn=lambda *a, **k: AIMessage(content='{"subject":"x","body":"y"}'),
        )


def test_edit_submit_approve_and_send_lifecycle(db_session) -> None:
    lead = _create_sample_lead(db_session)
    provider = FakeEmailProvider()

    created = generate_follow_up_draft(
        db_session,
        actor=_actor(),
        lead_id=lead.id,
        llm_fn=lambda *a, **k: AIMessage(
            content=json.dumps(
                {
                    "subject": "Initial subject",
                    "body": "Hello Asha Patel, thank you for your bulk earbuds inquiry.",
                }
            )
        ),
    )
    draft_id = created.draft.id

    # Cannot approve directly from draft.
    with pytest.raises(DraftLifecycleError):
        approve_follow_up_draft(db_session, actor=_actor(), draft_id=draft_id)

    # Cannot send unapproved draft.
    with pytest.raises(DraftLifecycleError):
        send_approved_follow_up(
            db_session,
            actor=_actor(),
            draft_id=draft_id,
            provider=provider,
        )
    assert provider.sent_messages == []

    # Edit draft, submit, then edit again -> resets to draft to prevent stale approval.
    edited = edit_follow_up_draft(
        db_session,
        actor=_actor(),
        draft_id=draft_id,
        subject="Updated follow-up subject",
        body="Hello Asha Patel, please let us know what questions you have.",
    )
    assert edited.draft.subject == "Updated follow-up subject"

    submitted = submit_follow_up_for_approval(db_session, actor=_actor(), draft_id=draft_id)
    assert submitted.draft.status == FollowUpDraftStatus.PENDING_APPROVAL.value

    re_edited = edit_follow_up_draft(
        db_session,
        actor=_actor(),
        draft_id=draft_id,
        subject="Final follow-up subject",
    )
    assert re_edited.draft.status == FollowUpDraftStatus.DRAFT.value

    submit_follow_up_for_approval(db_session, actor=_actor(), draft_id=draft_id)

    # Unauthorized roles / untrusted actors / workspace mismatch cannot approve or send.
    for bad_actor in (
        _actor(roles=frozenset({SalesRole.VIEWER.value})),
        _actor(roles=frozenset({SalesRole.SYSTEM.value})),
        _actor(trusted=False),
    ):
        with pytest.raises(SalesAuthorizationError):
            approve_follow_up_draft(db_session, actor=bad_actor, draft_id=draft_id)

    with pytest.raises(SalesAuthorizationError):
        approve_follow_up_draft(
            db_session,
            actor=_actor(workspace_id="ws-beta"),
            workspace_id="ws-alpha",
            draft_id=draft_id,
        )
    with pytest.raises(DraftNotFoundError):
        approve_follow_up_draft(
            db_session,
            actor=_actor(workspace_id="ws-beta"),
            draft_id=draft_id,
        )

    approved = approve_follow_up_draft(
        db_session,
        actor=_actor(actor_id="sales-manager-1"),
        draft_id=draft_id,
    )
    assert approved.draft.status == FollowUpDraftStatus.APPROVED.value
    assert approved.draft.approved_by == "sales-manager-1"
    assert approved.draft.approved_at is not None

    # Approved drafts cannot be silently edited.
    with pytest.raises(DraftLifecycleError):
        edit_follow_up_draft(
            db_session,
            actor=_actor(),
            draft_id=draft_id,
            body="Tampered body",
        )

    sent = send_approved_follow_up(
        db_session,
        actor=_actor(actor_id="sales-manager-1"),
        draft_id=draft_id,
        provider=provider,
        idempotency_key="send-001",
    )
    db_session.commit()

    assert sent.outcome == "sent"
    assert sent.provider_called is True
    assert sent.provider_message_id == "<msg-123@novatech.example>"
    assert sent.draft.status == FollowUpDraftStatus.SENT.value
    assert sent.draft.sent_at is not None
    assert len(provider.sent_messages) == 1

    # Duplicate send (with same key or different key) is blocked cleanly.
    dup1 = send_approved_follow_up(
        db_session,
        actor=_actor(),
        draft_id=draft_id,
        provider=provider,
        idempotency_key="send-001",
    )
    dup2 = send_approved_follow_up(
        db_session,
        actor=_actor(),
        draft_id=draft_id,
        provider=provider,
        idempotency_key="send-002",
    )
    assert dup1.outcome == "already_sent"
    assert dup1.provider_called is False
    assert dup2.outcome == "already_sent"
    assert dup2.provider_called is False
    assert len(provider.sent_messages) == 1

    # Sent drafts cannot be cancelled or rejected.
    with pytest.raises(DraftLifecycleError):
        cancel_follow_up_draft(db_session, actor=_actor(), draft_id=draft_id)
    with pytest.raises(DraftLifecycleError):
        reject_follow_up_draft(db_session, actor=_actor(), draft_id=draft_id)


def test_reject_and_cancel_draft_transitions(db_session) -> None:
    lead = _create_sample_lead(db_session)
    d1 = generate_follow_up_draft(
        db_session,
        actor=_actor(),
        lead_id=lead.id,
        llm_fn=lambda *a, **k: AIMessage(
            content='{"subject":"Sub 1","body":"Hello Asha Patel."}'
        ),
    ).draft
    rejected = reject_follow_up_draft(
        db_session,
        actor=_actor(),
        draft_id=d1.id,
        reason="Wrong tone password=supersecret",
    )
    assert rejected.draft.status == FollowUpDraftStatus.REJECTED.value
    assert "supersecret" not in (rejected.draft.sanitized_error or "")
    assert "[REDACTED]" in (rejected.draft.sanitized_error or "")

    d2 = generate_follow_up_draft(
        db_session,
        actor=_actor(),
        lead_id=lead.id,
        llm_fn=lambda *a, **k: AIMessage(
            content='{"subject":"Sub 2","body":"Hello Asha Patel."}'
        ),
    ).draft
    submit_follow_up_for_approval(db_session, actor=_actor(), draft_id=d2.id)
    cancelled = cancel_follow_up_draft(db_session, actor=_actor(), draft_id=d2.id)
    assert cancelled.draft.status == FollowUpDraftStatus.CANCELLED.value


def test_missing_or_invalid_recipient_blocks_approval_and_sending(db_session) -> None:
    lead = _create_sample_lead(db_session, email=None)
    draft = generate_follow_up_draft(
        db_session,
        actor=_actor(),
        lead_id=lead.id,
        llm_fn=lambda *a, **k: AIMessage(
            content='{"subject":"Sub","body":"Hello Asha Patel."}'
        ),
    ).draft
    submit_follow_up_for_approval(db_session, actor=_actor(), draft_id=draft.id)

    with pytest.raises(DraftValidationError, match="recipient_email"):
        approve_follow_up_draft(db_session, actor=_actor(), draft_id=draft.id)

    with pytest.raises(DraftValidationError, match="format"):
        edit_follow_up_draft(
            db_session,
            actor=_actor(),
            draft_id=draft.id,
            recipient_email="not-an-email",
        )


def test_failed_send_and_empty_provider_message_id_never_mark_sent(db_session) -> None:
    lead = _create_sample_lead(db_session)
    draft = generate_follow_up_draft(
        db_session,
        actor=_actor(),
        lead_id=lead.id,
        llm_fn=lambda *a, **k: AIMessage(
            content='{"subject":"Sub","body":"Hello Asha Patel."}'
        ),
    ).draft
    submit_follow_up_for_approval(db_session, actor=_actor(), draft_id=draft.id)
    approve_follow_up_draft(db_session, actor=_actor(), draft_id=draft.id)

    # Provider returning success=True without message id must NOT mark sent.
    bad_provider = FakeEmailProvider(
        result=EmailSendResult(success=True, provider_message_id=None)
    )
    res1 = send_approved_follow_up(
        db_session,
        actor=_actor(),
        draft_id=draft.id,
        provider=bad_provider,
    )
    assert res1.outcome == "failed"
    assert res1.draft.status == FollowUpDraftStatus.FAILED.value
    assert res1.draft.sent_at is None

    # Resubmit and re-approve; simulate provider raising with secret in message.
    submit_follow_up_for_approval(db_session, actor=_actor(), draft_id=draft.id)
    approve_follow_up_draft(db_session, actor=_actor(), draft_id=draft.id)
    failing_provider = FakeEmailProvider(
        raise_exc=RuntimeError("AUTH PLAIN secret123 /Users/dev/secret.pem password=my-pass")
    )
    res2 = send_approved_follow_up(
        db_session,
        actor=_actor(),
        draft_id=draft.id,
        provider=failing_provider,
    )
    db_session.commit()

    assert res2.outcome == "failed"
    assert res2.draft.status == FollowUpDraftStatus.FAILED.value
    err = res2.sanitized_error or ""
    assert "secret123" not in err
    assert "my-pass" not in err
    assert "/Users/dev/secret.pem" not in err


def test_missing_smtp_configuration_raises_explicit_error(db_session) -> None:
    lead = _create_sample_lead(db_session)
    draft = generate_follow_up_draft(
        db_session,
        actor=_actor(),
        lead_id=lead.id,
        llm_fn=lambda *a, **k: AIMessage(
            content='{"subject":"Sub","body":"Hello Asha Patel."}'
        ),
    ).draft
    submit_follow_up_for_approval(db_session, actor=_actor(), draft_id=draft.id)
    approve_follow_up_draft(db_session, actor=_actor(), draft_id=draft.id)

    unconfigured = SMTPEmailProvider(SMTPConfig())
    with pytest.raises(EmailConfigurationError, match="SMTP_FROM_EMAIL"):
        send_approved_follow_up(
            db_session,
            actor=_actor(),
            draft_id=draft.id,
            provider=unconfigured,
        )

    reloaded = db_session.get(FollowUpDraft, draft.id)
    assert reloaded is not None
    assert reloaded.status == FollowUpDraftStatus.APPROVED.value
    assert reloaded.sent_at is None


def test_smtp_config_validation_and_error_sanitization() -> None:
    with pytest.raises(EmailConfigurationError, match="SMTP_HOST"):
        SMTPConfig(from_email="sales@example.com").validate_required()
    with pytest.raises(EmailConfigurationError, match="both be true"):
        SMTPConfig(
            host="smtp.example.com",
            from_email="sales@example.com",
            use_tls=True,
            use_ssl=True,
        ).validate_required()
    with pytest.raises(EmailConfigurationError, match="SMTP_USERNAME"):
        SMTPConfig(
            host="smtp.example.com",
            from_email="sales@example.com",
            username="mailer",
            password="",
        ).validate_required()

    auth_err = smtplib.SMTPAuthenticationError(535, b"bad password=topsecret")
    assert "topsecret" not in sanitize_email_error(auth_err, secrets=("topsecret",))
    assert "authentication failed" in sanitize_email_error(auth_err).lower()


def test_shared_llm_generate_response_supports_optional_model_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NVIDIA_API_KEY", "fake-key")
    clear_settings_cache()
    reset_nvidia_client()

    seen: dict = {}

    class FakeCompletions:
        def create(self, **kwargs):
            seen.update(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"subject":"ok","body":"hi"}'))]
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    monkeypatch.setattr("app.core.llm.get_nvidia_client", lambda: fake_client)

    msg = generate_response(
        [{"role": "user", "content": "hello"}],
        model=SALES_NVIDIA_MODEL,
    )
    assert msg.content == '{"subject":"ok","body":"hi"}'
    assert seen["model"] == SALES_NVIDIA_MODEL

    clear_settings_cache()
    reset_nvidia_client()
