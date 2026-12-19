"""Report sanitization and JSON/Markdown writers for evaluation artifacts."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|apikey|secret|password|"
    r"^(?:proxy[_-])?authorization(?:[_-](?:header|value|token|key))?$|"
    r"^(?:set[_-])?cookies?$|"
    r"^(?:.*[_-])?token$|"
    r"^(?:raw_completion|raw_response|raw_content|system_prompt|prompt|prompts|"
    r"messages|traceback|exception_message|customer_query|query_text)$)",
    re.IGNORECASE,
)
_NVAPI_RE = re.compile(r"\b(nvapi-[A-Za-z0-9_-]+)\b")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
_POSIX_PATH_RE = re.compile(r"/(?:Users|home|private|var|tmp)/[^\s\"',:;)]+")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[^\s\"',:;)]+\\)*[^\s\"',:;)]*")
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _slugify(value: str) -> str:
    return _SLUG_RE.sub("_", value).strip("._-")[:64] or "run"


def sanitize(value: Any) -> Any:
    """Recursively redact secrets, disallowed raw content keys, and local paths."""
    if isinstance(value, dict):
        return {
            key: (
                "[REDACTED]"
                if _SECRET_KEY_RE.search(str(key))
                else sanitize(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    if isinstance(value, str):
        cleaned = _NVAPI_RE.sub("[REDACTED]", value)
        cleaned = _BEARER_RE.sub(r"\1[REDACTED]", cleaned)
        cleaned = _POSIX_PATH_RE.sub("[REDACTED_PATH]", cleaned)
        cleaned = _WIN_PATH_RE.sub("[REDACTED_PATH]", cleaned)
        return cleaned
    return value


def write_report(
    report: dict[str, Any],
    directory: str | Path,
    *,
    tag: str | None = None,
    markdown_body: str | None = None,
) -> tuple[Path, Path]:
    """Write sanitized JSON and Markdown report files without overwriting."""
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    track = _slugify(str(report.get("track", "eval")))
    suffix = f"_{_slugify(tag)}" if tag else ""
    stem = f"{stamp}_{track}{suffix}"
    json_path = out_dir / f"{stem}.json"
    counter = 1
    while json_path.exists() or json_path.with_suffix(".md").exists():
        json_path = out_dir / f"{stem}_{counter}.json"
        counter += 1
    md_path = json_path.with_suffix(".md")

    data = sanitize(report)
    json_path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if markdown_body is not None:
        md_text = sanitize(markdown_body)
        if not md_text.endswith("\n"):
            md_text += "\n"
    else:
        md_text = "# Sales Agent evaluation\n\n```json\n" + json.dumps(data, indent=2) + "\n```\n"
    md_path.write_text(md_text, encoding="utf-8")
    return json_path, md_path
