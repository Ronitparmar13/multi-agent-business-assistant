"""Shared constants and event names.

Import these instead of spelling string literals in multiple modules.
"""


class AgentName:
    SUPPORT = "support"
    SALES = "sales"
    ANALYTICS = "analytics"
    UNKNOWN = "unknown"


class LeadStatusValue:
    NEW = "new"
    QUALIFIED = "qualified"
    CONTACTED = "contacted"
    CONVERTED = "converted"
    LOST = "lost"
    DISQUALIFIED = "disqualified"


# Matches Support RAG handoff_node until the orchestrator exists.
MAIN_ROUTER_HANDOFF_TARGET = "main_router"

# Current Support RAG storage (not migrated).
SUPPORT_COLLECTION_NAME = "novatech_support"
SUPPORT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
SUPPORT_NVIDIA_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
# Provisional preferred generation model for Sales follow-up drafts (paired benchmark winner).
SALES_NVIDIA_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
NVIDIA_DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"

# Reserved shared vector-store path (unused by Support RAG today).
SHARED_CHROMA_DIR = "storage/chroma"

MAX_UPLOAD_SIZE_MB = 25

# WebSocket event names — use these exact spellings when APIs are added.
WS_EVENT_AGENT_RESULT = "agent_result"
WS_EVENT_HANDOFF = "handoff"
WS_EVENT_ERROR = "error"
