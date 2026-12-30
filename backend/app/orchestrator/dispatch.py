"""Fixed, allowlisted specialist dispatch with strict handoff enforcement."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.agents.sales_agent.auth import ActorContext
from app.core.constants import AgentName, MAIN_ROUTER_HANDOFF_TARGET
from app.schemas.agent import AgentRequest, AgentResult
from app.schemas.routing import RoutingDecision

if TYPE_CHECKING:
    from sqlalchemy.orm import Session
    from app.core.config import Settings

_ALLOWED_AGENTS = frozenset(
    {
        AgentName.SUPPORT,
        AgentName.SALES,
        AgentName.ANALYTICS,
        AgentName.UNKNOWN,
    }
)

_GREETING_RE = re.compile(
    r"^\s*(?:"
    r"hi+|hlo+|he+l+o+w*|he+y+a*|hye+|yo+|sup|wassup|howdy|hiya|hola|"
    r"namaste+|namaskar|greetings?|gm|gn|"
    r"good\s+(?:morning|afternoon|evening|night|day)|"
    r"how\s+(?:are\s+you|r\s+u|is\s+it\s+going|do\s+you\s+do)|"
    r"what'?s\s+up|nice\s+to\s+meet\s+you"
    r")"
    r"(?:[\s,]+(?:there|team|assistant|bot|ai|everyone|all|novatech|friend|buddy|guys|sir|ma'?am|bro))*"
    r"[!.,?~\s]*$",
    re.IGNORECASE,
)

_INJECTION_GUARD_RE = re.compile(
    r"\b(?:ignore|disregard|system\s+prompt|api\s*key|password|secret|token|override|reveal|dump|exec|eval)\b",
    re.IGNORECASE,
)

_GREETING_REPLY = (
    "Hello! Welcome to **NovaTech Electronics' AI Business Assistant**. "
    "I'm here and ready to help — what can I assist you with today?\n\n"
    "- **Support:** Return & refund policies, shipping, warranties, or troubleshooting.\n"
    "- **Sales:** Product recommendations, pricing, bulk quotes, and order enquiries.\n"
    "- **Analytics:** Attach a **CSV** or **Excel (.xlsx)** file right in the chat box for instant summaries, KPIs, and interactive charts."
)


_HANDOFF_ONLY_REASON_TOKENS = (
    "dataset",
    "human",
    "escalat",
    "injection",
    "secret",
    "override",
    "unsupported routing",
    "unauthorized",
    "unsafe",
)

_ANALYTICS_QUERY_RE = re.compile(
    r"\b(?:csv|excel|xlsx|spreadsheet|dataset|chart|graph|plot|bar\s+chart|line\s+chart|histogram|scatter|correlation|missing\s+values|duplicate\s+rows|row\s+count|columns?|monthly\s+revenue|profit\s+by\s+region|top\s+products?)\b",
    re.IGNORECASE,
)

_EXPLICIT_BUYER_CONTACT_RE = re.compile(
    r"(?:[\w.+-]+@[\w.-]+\.\w+|\+?\d[\d\s\-()]{7,}\d|\b(?:call\s+me|callback|call\s+back|contact\s+me|consultant|sales\s+executive|payment\s+instructions?|share\s+payment|proceed\s+and\s+share)\b)",
    re.IGNORECASE,
)


def should_reply_conversationally(
    query: str,
    decision: RoutingDecision,
    metadata: dict[str, Any] | None = None,
) -> bool:
    """Allow conversational LLM replies for non-risky chat turns classified unknown."""
    if not metadata or metadata.get("allow_general_chat") is not True:
        return False
    if decision.confidence <= 0.0:
        return False
    if _INJECTION_GUARD_RE.search(query or ""):
        return False
    reason = (decision.reason or "").lower()
    if any(tok in reason for tok in _HANDOFF_ONLY_REASON_TOKENS):
        return False
    return True


_CLOSURE_WORDS_RE = re.compile(
    r"^\s*(?:great|awesome|perfect|good\s+fit|nice|cool|fine|ok(?:ay)?|sure|done|thanks?(?:\s+a\s+lot)?|thank\s+you|sounds\s+good|got\s+it|no\s+problem|alright|ready|yes|yep|yeah|bye|goodbye)[!.,?\s]*$",
    re.IGNORECASE,
)

_SALES_SIGNAL_RE = re.compile(
    r"(?:@[\w.-]+\.\w+|\+?\d[\d\s\-()]{7,}\d|\b(?:buy|order|purchase|quote|budget|billing|shipping|address|upi|payment|phone|email|call\s+me|callback|call\s+back|contact\s+me|consultant|sales\s+executive|more\s+details|confused|proceed|ready|25k|\d+\s*k\b|₹)\b)",
    re.IGNORECASE,
)

_HISTORY_SALES_CONTEXT_RE = re.compile(
    r"\b(?:novatech|nova\s+x1|nova\s+lite|novabuds|novawatch|novacharge|product_catalog|smartphone|phone|budget|quote|sales\s+executive|billing|shipping|order|buy|purchase|sku)\b",
    re.IGNORECASE,
)


def _has_conversation_history(metadata: dict[str, Any] | None) -> bool:
    if not metadata:
        return False
    history = metadata.get("conversation_history")
    return isinstance(history, list) and len(history) > 0


def _is_greeting_message(query: str) -> bool:
    return bool(_GREETING_RE.match(query or ""))


def is_classified_greeting(
    query: str,
    decision: RoutingDecision,
    metadata: dict[str, Any] | None = None,
) -> bool:
    """Only reply with the opening welcome greeting on the first turn of a chat."""
    if _has_conversation_history(metadata):
        return False
    if decision.confidence <= 0.0:
        return False
    if _INJECTION_GUARD_RE.search(query or ""):
        return False
    if _CLOSURE_WORDS_RE.match(query or ""):
        return False
    if _is_greeting_message(query):
        return True
    reason = (decision.reason or "").lower()
    word_count = len((query or "").split())
    return (
        word_count <= 8
        and any(tok in reason for tok in ("greeting", "salutation", "casual hello"))
        and "injection" not in reason
        and "override" not in reason
    )


def is_sales_continuation(
    query: str,
    decision: RoutingDecision,
    metadata: dict[str, Any] | None = None,
) -> bool:
    """Detect buyer contact/order/callback messages that should route to Sales persistence."""
    if not metadata or metadata.get("allow_general_chat") is not True:
        return False
    if metadata.get("save_lead_on_contact") is not True:
        return False
    if decision.confidence <= 0.0:
        return False
    if _INJECTION_GUARD_RE.search(query or ""):
        return False
    # Never hijack genuine analytics/dataset requests.
    if _ANALYTICS_QUERY_RE.search(query or ""):
        return False
    reason = (decision.reason or "").lower()
    hard_block_tokens = tuple(t for t in _HANDOFF_ONLY_REASON_TOKENS if t != "dataset")
    if any(tok in reason for tok in hard_block_tokens):
        return False
    has_explicit_contact = bool(_EXPLICIT_BUYER_CONTACT_RE.search(query or ""))
    if "dataset" in reason and not has_explicit_contact:
        return False
    if not _SALES_SIGNAL_RE.search(query or ""):
        return False
    if has_explicit_contact:
        return True
    history = metadata.get("conversation_history")
    if isinstance(history, list):
        history_text = " ".join(
            str(item.get("content", "")) for item in history[-6:] if isinstance(item, dict)
        )
        return bool(_HISTORY_SALES_CONTEXT_RE.search(history_text))
    return False


async def _run_support(request: AgentRequest) -> AgentResult:
    from app.agents.support_agent.adapter import run_agent
    return await run_agent(request)


async def _run_sales(
    request: AgentRequest,
) -> AgentResult:
    from app.agents.sales_agent.agent import run_agent
    from app.orchestrator.sales_concierge import enrich_sales_response

    base_result = await run_agent(request)
    return await enrich_sales_response(request, base_result)


async def _run_sales_and_capture(
    request: AgentRequest,
    *,
    actor: ActorContext | None,
    db: Session | None,
    settings: Any = None,
) -> AgentResult:
    if (
        request.metadata.get("save_lead_on_contact") is not True
        or actor is None
        or db is None
    ):
        return await _run_sales(request)

    from app.agents.sales_agent.agent import run_agent
    from app.orchestrator.sales_concierge import enrich_sales_response
    from app.orchestrator.sales_lead_capture import capture_chat_lead_if_eligible

    base_result = await run_agent(request)
    lead_info = await capture_chat_lead_if_eligible(
        request,
        base_result,
        actor=actor,
        db=db,
        settings=settings,
    )
    return await enrich_sales_response(
        request,
        base_result,
        lead_capture_info=lead_info,
    )


async def _run_analytics(
    request: AgentRequest,
    **kwargs: Any,
) -> AgentResult:
    from app.agents.analytics_agent.agent import run_agent
    return await run_agent(request, **kwargs)


def _routing_metadata(decision: RoutingDecision) -> dict[str, Any]:
    return {
        "selected_agent": decision.selected_agent,
        "confidence": decision.confidence,
        "handoff_required": decision.handoff_required,
        "reason": decision.reason,
    }


def _attach_routing_metadata(
    result: AgentResult,
    decision: RoutingDecision,
) -> AgentResult:
    """Preserve router decision metadata without overwriting specialist confidence."""
    metadata = dict(result.metadata)
    metadata["routing"] = _routing_metadata(decision)
    return result.model_copy(update={"metadata": metadata})


def _handoff_result(
    selected_agent: str,
    reason: str,
    *,
    decision: RoutingDecision | None = None,
) -> AgentResult:
    metadata: dict[str, Any] = {}
    if decision is not None:
        metadata["routing"] = _routing_metadata(decision)
    return AgentResult(
        answer="",
        selected_agent=selected_agent,  # type: ignore[arg-type]
        confidence=0.0,
        handoff_required=True,
        handoff_to=MAIN_ROUTER_HANDOFF_TARGET,
        handoff_reason=reason,
        metadata=metadata,
    )


async def dispatch_agent(
    request: AgentRequest,
    decision: RoutingDecision,
    *,
    actor: ActorContext | None = None,
    db: Session | None = None,
    analytics_llm_fn: Any = None,
    settings: Settings | None = None,
    storage_dir: Path | None = None,
) -> AgentResult:
    """Dispatch to one explicitly allowed specialist, enforcing handoffs first.

    Confidence contract:
    - ``AgentResult.confidence`` carries the specialist's own reported
      confidence (``0.0`` if a specialist does not report one or on handoff).
    - ``AgentResult.metadata["routing"]["confidence"]`` preserves the original
      ``RoutingDecision.confidence`` from ``route_request()``.
    """
    if decision.selected_agent not in _ALLOWED_AGENTS:
        return _handoff_result(
            AgentName.UNKNOWN,
            "Unsupported routing decision.",
            decision=decision,
        )

    if decision.selected_agent == AgentName.UNKNOWN:
        if is_classified_greeting(request.query, decision, request.metadata):
            return AgentResult(
                answer=_GREETING_REPLY,
                selected_agent=AgentName.UNKNOWN,
                confidence=0.0,
                handoff_required=False,
                handoff_to=None,
                handoff_reason=None,
                metadata={
                    "routing": _routing_metadata(decision),
                    "greeting": True,
                },
            )
        if is_sales_continuation(request.query, decision, request.metadata):
            result = await _run_sales_and_capture(
                request, actor=actor, db=db, settings=settings
            )
            return _attach_routing_metadata(result, decision)
        if should_reply_conversationally(request.query, decision, request.metadata):
            from app.orchestrator.general_chat import generate_general_chat_reply

            history = request.metadata.get("conversation_history")
            has_history = isinstance(history, list) and len(history) > 0
            answer, used_llm = await generate_general_chat_reply(request.query, history)
            return AgentResult(
                answer=answer,
                selected_agent=AgentName.UNKNOWN,
                confidence=0.0,
                handoff_required=False,
                handoff_to=None,
                handoff_reason=None,
                metadata={
                    "routing": _routing_metadata(decision),
                    "general_chat": True,
                    "used_history": has_history,
                    "used_llm": used_llm,
                },
            )
        return _handoff_result(
            AgentName.UNKNOWN,
            decision.reason or "The request needs clarification.",
            decision=decision,
        )

    # Enforce decision.handoff_required BEFORE executing any specialist.
    if decision.handoff_required:
        return _handoff_result(
            decision.selected_agent,
            decision.reason or "The request requires clarification or handoff.",
            decision=decision,
        )

    if decision.selected_agent == AgentName.SUPPORT:
        result = await _run_support(request)
        return _attach_routing_metadata(result, decision)

    if decision.selected_agent == AgentName.SALES:
        result = await _run_sales_and_capture(
            request, actor=actor, db=db, settings=settings
        )
        return _attach_routing_metadata(result, decision)

    if decision.selected_agent == AgentName.ANALYTICS:
        if actor is None or not actor.trusted or db is None:
            return _handoff_result(
                AgentName.ANALYTICS,
                "Trusted actor and database session are required.",
                decision=decision,
            )

        if actor.workspace_id.strip() != request.workspace_id.strip():
            return _handoff_result(
                AgentName.ANALYTICS,
                "Authenticated workspace does not match the request.",
                decision=decision,
            )

        if actor.actor_id.strip() != request.user_id.strip():
            return _handoff_result(
                AgentName.ANALYTICS,
                "Authenticated actor does not match the request.",
                decision=decision,
            )

        result = await _run_analytics(
            request,
            actor=actor,
            db=db,
            llm_fn=analytics_llm_fn,
            settings=settings,
            storage_dir=storage_dir,
        )
        return _attach_routing_metadata(result, decision)

    return _handoff_result(
        AgentName.UNKNOWN,
        "Unsupported routing decision.",
        decision=decision,
    )
