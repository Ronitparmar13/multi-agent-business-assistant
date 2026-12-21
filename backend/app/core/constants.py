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

# Analytics Agent defaults (reuses SUPPORT_NVIDIA_MODEL for shared NVIDIA client).
ANALYTICS_DEFAULT_MODEL = SUPPORT_NVIDIA_MODEL
ANALYTICS_MAX_ROWS = 100_000
ANALYTICS_MAX_COLUMNS = 200
ANALYTICS_MAX_CELLS = 2_000_000
ANALYTICS_MAX_SHEETS = 20
ANALYTICS_MAX_ZIP_RATIO = 100.0
ANALYTICS_MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
ANALYTICS_MAX_RESULT_ROWS = 500
ANALYTICS_MAX_CHART_POINTS = 200
ANALYTICS_MAX_EXECUTION_SECONDS = 15
ANALYTICS_MAX_MEMORY_MB = 512
ANALYTICS_MAX_OUTPUT_BYTES = 2 * 1024 * 1024
ANALYTICS_DEFAULT_PREVIEW_ROWS = 25
ANALYTICS_MAX_PREVIEW_ROWS = 100
ANALYTICS_DEFAULT_SANDBOX_MODE = "subprocess"

# WebSocket event names — use these exact spellings when APIs are added.
WS_EVENT_AGENT_RESULT = "agent_result"
WS_EVENT_HANDOFF = "handoff"
WS_EVENT_ERROR = "error"
