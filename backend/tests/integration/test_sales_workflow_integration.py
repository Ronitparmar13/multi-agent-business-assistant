from __future__ import annotations

import asyncio
import json
import smtplib
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.exc import IntegrityError

from app.agents.sales_agent import extraction as sales_extraction
from app.agents.sales_agent.auth import ActorContext, SalesRole
from app.agents.sales_agent.email_drafts import (
    approve_follow_up_draft,
    edit_follow_up_draft,
    generate_follow_up_draft,
    send_approved_follow_up,
    submit_follow_up_for_approval,
)
from app.agents.sales_agent.email_provider import (
    OutboundEmail,
    SMTPConfig,
    SMTPEmailProvider,
)
from app.agents.sales_agent.workflow import run_sales_lead_workflow
from app.database.follow_up_draft_repository import create_follow_up_draft
from app.database.lead_repository import create_lead
from app.database.models import FollowUpDraft, FollowUpDraftStatus, Lead, LeadStatus
from app.schemas.agent import AgentRequest

QUERY = (
    "Hi, I am Asha Patel from Example Tech. "
    "My email is asha@example.com and phone is +91 98765 43210. "
    "We are interested in bulk earbuds. "
    "Our budget is $12,000. Timeline is Q2 2027."
)

EXTRACTION_RESPONSE = {
    "contact_name": {"value": "Asha Patel", "evidence": "I am Asha Patel"},
    "contact_email": {"value": "asha@example.com", "evidence": "asha@example.com"},
    "contact_phone": {"value": "+91 98765 43210", "evidence": "+91 98765 43210"},
    "company": {"value": "Example Tech", "evidence": "from Example Tech"},
    "interest": {"value": "bulk earbuds", "evidence": "interested in bulk earbuds"},
    "budget": {"value": "$12,000", "evidence": "budget is $12,000"},
    "timeline": {"value": "Q2 2027", "evidence": "Timeline is Q2 2027"},
}


def _rep(workspace_id: str = "ws-acme", actor_id: str = "rep-1") -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        workspace_id=workspace_id,
        roles=frozenset({SalesRole.SALES_REP.value}),
        trusted=True,
        auth_source="integration-test",
    )


def test_end_to_end_extract_score_persist_draft_approve_send(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sales_extraction,
        "generate_response",
        lambda messages: AIMessage(content=json.dumps(EXTRACTION_RESPONSE)),
    )

    fake_smtp = MagicMock()
    fake_smtp.__enter__.return_value = fake_smtp
    fake_smtp.__exit__.return_value = False
    fake_smtp.send_message.return_value = {}
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=fake_smtp))

    actor = _rep()
    request = AgentRequest(
        query=QUERY,
        user_id="user-1",
        workspace_id="ws-acme",
        conversation_id="conv-1",
        message_id="msg-1",
    )

    # 1. Production extraction -> deterministic validation -> scoring -> DB persistence.
    lead_res = asyncio.run(
        run_sales_lead_workflow(
            db_session,
            actor=actor,
            request=request,
            source="web_chat",
            idempotency_key="msg-1",
        )
    )
    db_session.commit()

    assert lead_res.outcome == "persisted"
    assert lead_res.lead_id is not None
    assert lead_res.lead is not None
    assert lead_res.lead.status == LeadStatus.NEW.value
    assert lead_res.lead.lead_score == 100.0
    assert lead_res.completeness is not None
    assert lead_res.completeness.lead_data_completeness_score == 100.0

    # 2. Generate grounded draft (mocked LLM), edit, submit, approve.
    draft_res = generate_follow_up_draft(
        db_session,
        actor=actor,
        lead_id=lead_res.lead_id,
        idempotency_key="draft-1",
        llm_fn=lambda messages, *, model=None: AIMessage(
            content=json.dumps(
                {
                    "subject": "Follow-up on bulk earbuds inquiry",
                    "body": (
                        "Hello Asha Patel,\n\n"
                        "Thank you for reaching out from Example Tech about bulk earbuds. "
                        "We noted your stated budget of $12,000 and Q2 2027 timeline."
                    ),
                }
            )
        ),
    )
    assert draft_res.draft.status == FollowUpDraftStatus.DRAFT.value

    edit_follow_up_draft(
        db_session,
        actor=actor,
        draft_id=draft_res.draft.id,
        body=(
            "Hello Asha Patel,\n\n"
            "Thank you for contacting Example Tech regarding bulk earbuds. "
            "Please reply with any questions or preferred next steps."
        ),
    )
    submit_follow_up_for_approval(
        db_session,
        actor=actor,
        draft_id=draft_res.draft.id,
    )
    approve_follow_up_draft(
        db_session,
        actor=_rep(actor_id="manager-1"),
        draft_id=draft_res.draft.id,
    )
    db_session.commit()

    # 3. Send via mocked SMTP adapter.
    smtp_provider = SMTPEmailProvider(
        SMTPConfig(
            host="smtp.example.com",
            port=587,
            username="mailer",
            password="unit-test-password",
            from_email="sales@example.com",
            use_tls=True,
            use_ssl=False,
        )
    )
    send_res = send_approved_follow_up(
        db_session,
        actor=_rep(actor_id="manager-1"),
        draft_id=draft_res.draft.id,
        provider=smtp_provider,
        idempotency_key="send-1",
    )
    db_session.commit()

    assert send_res.outcome == "sent"
    assert send_res.provider_called is True
    assert send_res.provider_message_id is not None
    fake_smtp.starttls.assert_called_once()
    fake_smtp.login.assert_called_once_with("mailer", "unit-test-password")
    fake_smtp.send_message.assert_called_once()

    stored_lead = db_session.get(Lead, lead_res.lead_id)
    stored_draft = db_session.get(FollowUpDraft, draft_res.draft.id)
    assert stored_lead is not None and stored_lead.status == LeadStatus.NEW.value
    assert stored_draft is not None
    assert stored_draft.status == FollowUpDraftStatus.SENT.value
    assert stored_draft.approved_by == "manager-1"
    assert stored_draft.provider_message_id == send_res.provider_message_id
    assert stored_draft.sent_at is not None


def test_smtp_adapter_handles_refused_recipient_and_auth_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = SMTPConfig(
        host="smtp.example.com",
        port=587,
        username="mailer",
        password="secret-password-value",
        from_email="sales@example.com",
    )
    provider = SMTPEmailProvider(cfg)
    msg = OutboundEmail(
        to_email="asha@example.com",
        from_email="sales@example.com",
        subject="Hello",
        body="Body content",
    )

    refusing_smtp = MagicMock()
    refusing_smtp.__enter__.return_value = refusing_smtp
    refusing_smtp.__exit__.return_value = False
    refusing_smtp.send_message.return_value = {"asha@example.com": (550, b"refused")}
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=refusing_smtp))
    res_refused = provider.send(msg)
    assert res_refused.success is False
    assert res_refused.provider_message_id is None
    assert res_refused.sanitized_error is not None

    auth_smtp = MagicMock()
    auth_smtp.__enter__.return_value = auth_smtp
    auth_smtp.__exit__.return_value = False
    auth_smtp.login.side_effect = smtplib.SMTPAuthenticationError(
        535, b"invalid secret-password-value"
    )
    monkeypatch.setattr(smtplib, "SMTP", MagicMock(return_value=auth_smtp))
    res_auth = provider.send(msg)
    assert res_auth.success is False
    assert res_auth.sanitized_error is not None
    assert "secret-password-value" not in res_auth.sanitized_error


def test_repository_blocks_cross_workspace_draft_creation_and_transaction_rollback(
    db_session,
) -> None:
    lead_a = create_lead(db_session, workspace_id="ws-a", contact_email="a@example.com")
    db_session.commit()

    with pytest.raises(ValueError, match="workspace"):
        create_follow_up_draft(
            db_session,
            workspace_id="ws-b",
            lead_id=lead_a.id,
            subject="Hi",
            body="Body",
        )

    create_follow_up_draft(
        db_session,
        workspace_id="ws-a",
        lead_id=lead_a.id,
        subject="Hi",
        body="Body",
    )
    db_session.rollback()
    assert db_session.query(FollowUpDraft).count() == 0


def test_orm_enforces_sent_requires_delivery_proof(db_session) -> None:
    lead = create_lead(db_session, workspace_id="ws-a")
    db_session.commit()
    bad_draft = FollowUpDraft(
        workspace_id="ws-a",
        lead_id=lead.id,
        subject="Hi",
        body="Body",
        status=FollowUpDraftStatus.SENT.value,
    )
    db_session.add(bad_draft)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
