"""Sales Agent specialist package."""

from app.agents.sales_agent.agent import run_agent
from app.agents.sales_agent.auth import (
    ActorContext,
    DefaultTrustedAuthorizer,
    SalesAuthorizationError,
    SalesAuthorizer,
    SalesRole,
)
from app.agents.sales_agent.email_drafts import (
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
    EmailProvider,
    EmailSendResult,
    EmailValidationError,
    OutboundEmail,
    SMTPConfig,
    SMTPEmailProvider,
    build_smtp_provider_from_settings,
)
from app.agents.sales_agent.qualification import (
    QUALIFICATION_RUBRIC_VERSION,
    LeadQualificationResult,
    score_lead_qualification,
)
from app.agents.sales_agent.workflow import (
    LeadWorkflowResult,
    PersistedLeadSnapshot,
    SalesPersistenceError,
    SalesWorkflowService,
    get_persisted_lead,
    list_persisted_leads,
    process_extraction_and_persist_lead,
    run_sales_lead_workflow,
    update_persisted_lead,
)

__all__ = [
    "ActorContext",
    "DefaultTrustedAuthorizer",
    "EmailConfigurationError",
    "EmailProvider",
    "EmailSendResult",
    "EmailValidationError",
    "LeadQualificationResult",
    "LeadWorkflowResult",
    "OutboundEmail",
    "PersistedLeadSnapshot",
    "QUALIFICATION_RUBRIC_VERSION",
    "SMTPConfig",
    "SMTPEmailProvider",
    "SalesAuthorizationError",
    "SalesAuthorizer",
    "SalesPersistenceError",
    "SalesRole",
    "SalesWorkflowService",
    "approve_follow_up_draft",
    "build_smtp_provider_from_settings",
    "cancel_follow_up_draft",
    "edit_follow_up_draft",
    "generate_follow_up_draft",
    "get_persisted_lead",
    "list_persisted_leads",
    "process_extraction_and_persist_lead",
    "reject_follow_up_draft",
    "run_agent",
    "run_sales_lead_workflow",
    "score_lead_qualification",
    "send_approved_follow_up",
    "submit_follow_up_for_approval",
    "update_persisted_lead",
]
