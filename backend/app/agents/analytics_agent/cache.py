"""Workspace- and version-scoped LRU/TTL cache for deterministic query results.

Cache keys always include ``workspace_id``, ``dataset_id``, ``content_sha256``,
``sheet_name``, canonicalized validated plan JSON, pagination parameters, and
relevant execution limits so cached results can never leak across workspaces or
stale dataset versions.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

from app.agents.analytics_agent.schemas import AnalysisPlan, SandboxResult


@dataclass
class _CacheEntry:
    value: SandboxResult
    expires_at: float
    workspace_id: str
    dataset_id: str


def build_query_cache_key(
    *,
    workspace_id: str,
    dataset_id: str,
    content_sha256: str,
    sheet_name: str | None,
    plan: AnalysisPlan,
    table_page: int,
    table_page_size: int,
    max_result_rows: int,
    max_chart_points: int,
) -> str:
    """Compute a deterministic SHA-256 cache key strictly scoped to workspace & version."""
    canonical = json.dumps(
        {
            "ws": workspace_id,
            "ds": dataset_id,
            "sha": content_sha256,
            "sheet": sheet_name or "",
            "plan": plan.model_dump(mode="json", exclude={"reasoning_note"}),
            "page": int(table_page),
            "page_size": int(table_page_size),
            "max_rows": int(max_result_rows),
            "max_pts": int(max_chart_points),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AnalyticsQueryCache:
    """Thread-safe bounded in-memory LRU/TTL cache scoped by workspace."""

    def __init__(self, *, max_entries: int = 256, ttl_seconds: int = 300) -> None:
        self._max_entries = max(0, int(max_entries))
        self._ttl_seconds = max(0, int(ttl_seconds))
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()

    def get(self, key: str, *, workspace_id: str, dataset_id: str) -> SandboxResult | None:
        if self._max_entries == 0 or self._ttl_seconds == 0:
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.expires_at <= now:
                del self._entries[key]
                return None
            # Defense-in-depth double-check against hash collision or caller misuse.
            if entry.workspace_id != workspace_id or entry.dataset_id != dataset_id:
                return None
            self._entries.move_to_end(key)
            return entry.value.model_copy(deep=True)

    def set(
        self,
        key: str,
        value: SandboxResult,
        *,
        workspace_id: str,
        dataset_id: str,
    ) -> None:
        if self._max_entries == 0 or self._ttl_seconds == 0 or not value.ok:
            return
        expires_at = time.monotonic() + self._ttl_seconds
        with self._lock:
            if key in self._entries:
                del self._entries[key]
            self._entries[key] = _CacheEntry(
                value=value.model_copy(deep=True),
                expires_at=expires_at,
                workspace_id=workspace_id,
                dataset_id=dataset_id,
            )
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def invalidate_dataset(self, *, workspace_id: str, dataset_id: str) -> int:
        with self._lock:
            to_remove = [
                key
                for key, entry in self._entries.items()
                if entry.workspace_id == workspace_id and entry.dataset_id == dataset_id
            ]
            for key in to_remove:
                del self._entries[key]
            return len(to_remove)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


DEFAULT_QUERY_CACHE = AnalyticsQueryCache()
