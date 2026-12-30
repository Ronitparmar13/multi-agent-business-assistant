"""Chat-to-Sales canonical lead capture & update helper.

Reuses the existing Sales Agent extraction, dual scoring, authorization, and
``leads`` table repository (no duplicate models, no schema migrations).

Only executes when the caller explicitly opts in via
``request.metadata["save_lead_on_contact"] = True``, has a verified trusted
``ActorContext`` with write permission, and supplies actionable contact or
purchase details inside the current conversation.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.sales_agent.auth import LEAD_WRITE_ALLOWED_ROLES, ActorContext
from app.agents.sales_agent.extraction import extract_lead
from app.agents.sales_agent.schemas import (
    LEAD_FIELD_NAMES,
    LeadExtractionResult,
    LeadFields,
)
from app.agents.sales_agent.workflow import (
    SalesPersistenceError,
    process_extraction_and_persist_lead,
    update_persisted_lead,
)
from app.core.config import Settings
from app.core.oauth import resolve_inbox_workspace_id
from app.database.lead_repository import get_lead_by_idempotency_key
from app.schemas.agent import AgentRequest, AgentResult

logger = logging.getLogger(__name__)

_BUY_ORDER_RE = re.compile(
    r"\b(?:buy|order|purchase|proceed|confirm|ready|quote|billing|shipping|address|upi|payment|pay|cod|checkout|book\s+one|take\s+it|want\s+one|wanna\s+buy)\b",
    re.IGNORECASE,
)
_CALLBACK_RE = re.compile(
    r"\b(?:call\s+me|callback|call\s+back|contact\s+me|reach\s+out|consultant|sales\s+executive|speak\s+to|talk\s+to|confused|help\s+me\s+choose|more\s+details|follow\s+up|email\s+me|phone\s+call)\b",
    re.IGNORECASE,
)
_MAX_COMBINED_BUYER_CHARS = 6000


def _collect_buyer_messages(request: AgentRequest) -> str:
    """Concatenate ONLY user-authored messages (never assistant messages) for extraction."""
    parts: list[str] = []
    history = request.metadata.get("conversation_history")
    if isinstance(history, list):
        for turn in history[-10:]:
            if isinstance(turn, dict) and turn.get("role") == "user":
                content = turn.get("content")
                if isinstance(content, str) and content.strip():
                    parts.append(content.strip())
    parts.append(request.query.strip())
    combined = "\n".join(parts).strip()
    return combined[:_MAX_COMBINED_BUYER_CHARS]


def _classify_chat_lead_source(buyer_text: str) -> str:
    if _BUY_ORDER_RE.search(buyer_text):
        return "chat_order"
    if _CALLBACK_RE.search(buyer_text):
        return "chat_callback"
    return "chat_callback"


def _derive_callback_topic(buyer_text: str, fields: LeadFields) -> str:
    """Build a concise, factual topic summary strictly from user-provided details."""
    parts: list[str] = []
    if fields.interest and fields.interest.strip():
        parts.append(fields.interest.strip())
    if fields.budget and fields.budget.strip() and fields.budget.strip() not in " ".join(parts):
        parts.append(f"budget {fields.budget.strip()}")
    if parts:
        return " · ".join(parts)[:180]

    # Fall back to the first substantive user line (without exposing raw email/phone strings).
    cleaned = re.sub(r"[\w.+-]+@[\w.-]+\.\w+", "", buyer_text)
    cleaned = re.sub(r"\+?\d[\d\s\-()]{7,}\d", "", cleaned)
    for line in cleaned.splitlines():
        compact = re.sub(r"\s+", " ", line).strip(" ,;:-.")
        if len(compact) >= 8 and not re.match(r"^(?:hi+|hello+|hey+|good\s+\w+|great|thanks?)\b", compact, re.I):
            return compact[:160] + ("…" if len(compact) > 160 else "")
    return "General product consultation & quote"


def _attach_chat_topic(
    db: Session,
    lead_id: str,
    workspace_id: str,
    topic: str,
    *,
    submitted_by_user_id: str | None = None,
    source_workspace_id: str | None = None,
) -> None:
    """Persist ``chat_topic`` and safe origin provenance without touching scores."""
    from app.database.lead_repository import get_lead

    row = get_lead(db, workspace_id=workspace_id, lead_id=lead_id)
    if row is None:
        return
    payload = dict(row.scoring_breakdown) if isinstance(row.scoring_breakdown, dict) else {}
    changed = False
    if payload.get("chat_topic") != topic:
        payload["chat_topic"] = topic
        changed = True
    if submitted_by_user_id and payload.get("submitted_by_user_id") != submitted_by_user_id:
        payload["submitted_by_user_id"] = submitted_by_user_id
        changed = True
    if source_workspace_id and payload.get("source_workspace_id") != source_workspace_id:
        payload["source_workspace_id"] = source_workspace_id
        changed = True
    if changed:
        row.scoring_breakdown = payload
        db.flush()


def _is_actionable_lead(fields: LeadFields, buyer_text: str) -> bool:
    has_contact = bool(fields.contact_email or fields.contact_phone)
    has_name_and_intent = bool(
        fields.contact_name
        and (fields.interest or fields.budget or _BUY_ORDER_RE.search(buyer_text) or _CALLBACK_RE.search(buyer_text))
    )
    return has_contact or has_name_and_intent


def _extract_fields_from_sales_meta(base_result: AgentResult) -> LeadFields | None:
    sales_meta = base_result.metadata.get("sales")
    if not isinstance(sales_meta, dict) or sales_meta.get("extraction_status") == "failed":
        return None
    raw_fields = sales_meta.get("fields")
    if not isinstance(raw_fields, dict):
        return None
    clean: dict[str, Any] = {}
    for name in LEAD_FIELD_NAMES:
        val = raw_fields.get(name)
        if isinstance(val, str) and val.strip():
            clean[name] = val.strip()
    return LeadFields(**clean)


def _merge_missing_updates(
    existing: Any,
    incoming: LeadFields,
    next_source: str,
) -> dict[str, Any]:
    """Update only newly discovered fields without overwriting existing non-null values."""
    updates: dict[str, Any] = {}
    for name in LEAD_FIELD_NAMES:
        new_val = getattr(incoming, name)
        old_val = getattr(existing, name, None)
        if isinstance(new_val, str) and new_val.strip():
            if not old_val or (name == "interest" and len(new_val.strip()) > len(str(old_val))):
                updates[name] = new_val.strip()
    if next_source == "chat_order" and getattr(existing, "source", None) != "chat_order":
        updates["source"] = "chat_order"
    return updates


async def capture_chat_lead_if_eligible(
    request: AgentRequest,
    base_result: AgentResult,
    *,
    actor: ActorContext | None,
    db: Session | None,
    settings: Settings | None = None,
) -> dict[str, Any] | None:
    """Persist or enrich a canonical ``Lead`` from an opted-in chat sales turn."""
    if request.metadata.get("save_lead_on_contact") is not True:
        return None
    if actor is None or not actor.trusted or db is None:
        return None
    if actor.workspace_id.strip() != request.workspace_id.strip():
        return None
    # Route least-privilege End User (viewer) inquiries into the Admin/business inbox
    # workspace (write-only server routing; viewers never gain read access there).
    inbox_workspace_id = resolve_inbox_workspace_id(
        db,
        actor_workspace_id=actor.workspace_id,
        actor_roles=actor.roles,
        settings=settings,
    )
    # Scoped server-side system actor allows authenticated End Users (viewer) to save
    # their own chat callback/order request into the business inbox workspace, while direct
    # /api/v1/sales/* endpoints stay strictly restricted to ADMIN / sales roles.
    writer_actor = (
        actor
        if (actor.roles & LEAD_WRITE_ALLOWED_ROLES) and inbox_workspace_id == actor.workspace_id
        else ActorContext(
            actor_id=actor.actor_id,
            workspace_id=inbox_workspace_id,
            roles=frozenset({"system"}),
            trusted=True,
            auth_source="chat_lead_capture",
        )
    )

    sales_meta = base_result.metadata.get("sales")
    if isinstance(sales_meta, dict) and sales_meta.get("extraction_status") == "failed":
        return None

    history = request.metadata.get("conversation_history")
    has_prior_user_msgs = isinstance(history, list) and any(
        isinstance(t, dict) and t.get("role") == "user" for t in history
    )
    buyer_text = _collect_buyer_messages(request)

    extraction: LeadExtractionResult | None = None
    if has_prior_user_msgs:
        try:
            extraction = await extract_lead(buyer_text)
        except Exception as exc:
            logger.warning(
                "Chat combined lead extraction failed error_type=%s",
                type(exc).__name__,
            )
            return None
        fields = extraction.fields if extraction.status == "success" else None
    else:
        fields = _extract_fields_from_sales_meta(base_result)
        if fields is not None:
            evidence_raw = sales_meta.get("evidence") if isinstance(sales_meta, dict) else {}
            rejected_raw = sales_meta.get("rejected_fields") if isinstance(sales_meta, dict) else {}
            extraction = LeadExtractionResult(
                status="success",
                fields=fields,
                evidence=dict(evidence_raw) if isinstance(evidence_raw, dict) else {},
                rejected_fields=dict(rejected_raw) if isinstance(rejected_raw, dict) else {},
                errors=[],
            )

    if extraction is None or extraction.status != "success" or fields is None:
        return None

    if not _is_actionable_lead(fields, buyer_text):
        missing_contact = [
            label
            for field, label in (
                ("contact_name", "name"),
                ("contact_email", "email"),
                ("contact_phone", "phone"),
            )
            if not getattr(fields, field)
        ]
        return {
            "saved": False,
            "reason": "awaiting_contact_details",
            "missing_contact": missing_contact,
        }

    source = _classify_chat_lead_source(buyer_text)
    callback_topic = _derive_callback_topic(buyer_text, fields)
    conv_id = (request.conversation_id or "session").strip()[:100]
    routed_to_shared_inbox = inbox_workspace_id != actor.workspace_id
    idempotency_key = (
        f"chat:{actor.workspace_id}:{conv_id}"[:128]
        if routed_to_shared_inbox
        else f"chat:{conv_id}"
    )

    try:
        existing = get_lead_by_idempotency_key(
            db,
            workspace_id=inbox_workspace_id,
            idempotency_key=idempotency_key,
        )
        if existing is None:
            wf = process_extraction_and_persist_lead(
                db,
                actor=writer_actor,
                extraction=extraction,
                source=source,
                idempotency_key=idempotency_key,
                workspace_id=writer_actor.workspace_id,
            )
            if wf.outcome not in {"persisted", "duplicate"} or wf.lead is None:
                return None
            saved_lead = wf.lead
            outcome = "saved" if wf.outcome == "persisted" else "updated"
        else:
            updates = _merge_missing_updates(existing, fields, source)
            if updates:
                saved_lead = update_persisted_lead(
                    db,
                    actor=writer_actor,
                    lead_id=existing.id,
                    changes=updates,
                    expected_version=existing.version,
                    workspace_id=writer_actor.workspace_id,
                )
                if saved_lead is None:
                    return None
                outcome = "updated"
            else:
                saved_lead = existing
                outcome = "existing"
        _attach_chat_topic(
            db,
            saved_lead.id,
            inbox_workspace_id,
            callback_topic,
            submitted_by_user_id=actor.actor_id,
            source_workspace_id=actor.workspace_id if routed_to_shared_inbox else None,
        )
    except (SalesPersistenceError, SQLAlchemyError, ValueError) as exc:
        logger.warning(
            "Chat lead persistence failed error_type=%s",
            type(exc).__name__,
        )
        return None

    missing_contact = [
        label
        for field, label in (
            ("contact_name", "name"),
            ("contact_email", "email"),
            ("contact_phone", "phone"),
        )
        if not getattr(saved_lead, field, None)
    ]
    return {
        "saved": True,
        "outcome": outcome,
        "lead_id": saved_lead.id,
        "source": getattr(saved_lead, "source", source) or source,
        "topic": callback_topic,
        "has_email": bool(getattr(saved_lead, "contact_email", None)),
        "has_phone": bool(getattr(saved_lead, "contact_phone", None)),
        "contact_name": getattr(saved_lead, "contact_name", None),
        "interest": getattr(saved_lead, "interest", None),
        "budget": getattr(saved_lead, "budget", None),
        "missing_contact": missing_contact,
    }
