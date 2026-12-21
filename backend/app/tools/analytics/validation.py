"""Validation, sanitization, and safe storage helpers for uploaded datasets."""

from __future__ import annotations

import hashlib
import io
import os
import re
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

from app.core.config import Settings, get_settings
from app.core.constants import (
    ANALYTICS_MAX_CELLS,
    ANALYTICS_MAX_CHART_POINTS,
    ANALYTICS_MAX_COLUMNS,
    ANALYTICS_MAX_EXECUTION_SECONDS,
    ANALYTICS_MAX_MEMORY_MB,
    ANALYTICS_MAX_OUTPUT_BYTES,
    ANALYTICS_MAX_RESULT_ROWS,
    ANALYTICS_MAX_ROWS,
    ANALYTICS_MAX_SHEETS,
    ANALYTICS_MAX_ZIP_RATIO,
    ANALYTICS_MAX_ZIP_UNCOMPRESSED_BYTES,
    MAX_UPLOAD_SIZE_MB,
)

ALLOWED_FILE_EXTENSIONS = frozenset({".csv", ".xlsx"})
ALLOWED_FILE_TYPES = frozenset({"csv", "xlsx"})

_STORAGE_KEY_RE = re.compile(r"\A[a-f0-9]{32}\.(?:csv|xlsx)\Z")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_NON_IDENT_RE = re.compile(r"[^a-z0-9_]+")
_MULTI_UNDERSCORE_RE = re.compile(r"_+")
_DANGEROUS_XML_RE = re.compile(rb"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

_BINARY_MAGIC_PREFIXES = (
    b"PK\x03\x04",
    b"PK\x05\x06",
    b"PK\x07\x08",
    b"%PDF-",
    b"\x7fELF",
    b"MZ",
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"\xd0\xcf\x11\xe0",  # Legacy OLE2 (.xls, .doc, .ppt)
    b"\x1f\x8b",  # gzip
    b"Rar!",
    b"7z\xbc\xaf",
)

_MAX_ZIP_MEMBERS = 500
_MAX_XML_SCAN_BYTES = 10 * 1024 * 1024
_MAX_FILENAME_LENGTH = 180
_MAX_COLUMN_NAME_LENGTH = 80
_SUPPORTED_TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252")


class DatasetValidationError(ValueError):
    """Raised when an uploaded file, sheet, path, or dimension violates rules."""

    def __init__(self, message: str, *, code: str = "invalid_dataset") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AnalyticsLimits:
    """Central configurable bounds for ingestion, execution, and responses."""

    max_upload_bytes: int = MAX_UPLOAD_SIZE_MB * 1024 * 1024
    max_rows: int = ANALYTICS_MAX_ROWS
    max_columns: int = ANALYTICS_MAX_COLUMNS
    max_cells: int = ANALYTICS_MAX_CELLS
    max_sheets: int = ANALYTICS_MAX_SHEETS
    max_zip_ratio: float = ANALYTICS_MAX_ZIP_RATIO
    max_zip_uncompressed_bytes: int = ANALYTICS_MAX_ZIP_UNCOMPRESSED_BYTES
    max_result_rows: int = ANALYTICS_MAX_RESULT_ROWS
    max_chart_points: int = ANALYTICS_MAX_CHART_POINTS
    max_execution_seconds: int = ANALYTICS_MAX_EXECUTION_SECONDS
    max_memory_mb: int = ANALYTICS_MAX_MEMORY_MB
    max_output_bytes: int = ANALYTICS_MAX_OUTPUT_BYTES

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> AnalyticsLimits:
        cfg = get_settings() if settings is None else settings
        return cls(
            max_upload_bytes=int(cfg.analytics_max_upload_size_mb) * 1024 * 1024,
            max_rows=int(cfg.analytics_max_rows),
            max_columns=int(cfg.analytics_max_columns),
            max_cells=int(cfg.analytics_max_cells),
            max_sheets=int(cfg.analytics_max_sheets),
            max_zip_ratio=float(cfg.analytics_max_zip_ratio),
            max_zip_uncompressed_bytes=int(cfg.analytics_max_zip_uncompressed_bytes),
            max_result_rows=int(cfg.analytics_max_result_rows),
            max_chart_points=int(cfg.analytics_max_chart_points),
            max_execution_seconds=int(cfg.analytics_max_execution_seconds),
            max_memory_mb=int(cfg.analytics_max_memory_mb),
            max_output_bytes=int(cfg.analytics_max_output_bytes),
        )


def sanitize_untrusted_text(value: Any, *, max_len: int = 80) -> str:
    """Strip control characters, collapse whitespace, and bound length."""
    if value is None:
        return ""
    text = str(value)
    text = _CONTROL_CHARS_RE.sub("", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if len(text) > max_len:
        return text[: max(0, max_len - 3)] + "..."
    return text


def sanitize_original_filename(filename: str | None) -> str:
    """Return a display-safe basename without path separators or control chars."""
    if not filename or not isinstance(filename, str):
        return "dataset.csv"
    # Handle both POSIX and Windows separators supplied by untrusted clients.
    posix_name = PurePosixPath(filename).name
    win_name = PureWindowsPath(posix_name).name
    cleaned = sanitize_untrusted_text(win_name, max_len=_MAX_FILENAME_LENGTH)
    cleaned = cleaned.replace("/", "_").replace("\\", "_").replace("..", "_")
    cleaned = cleaned.strip(" .")
    if not cleaned:
        return "dataset.csv"
    return cleaned


def _extract_extension(filename: str) -> str:
    cleaned = sanitize_original_filename(filename)
    return PurePosixPath(cleaned).suffix.lower()


def validate_xlsx_zip_safety(content: bytes, *, limits: AnalyticsLimits) -> None:
    """Inspect XLSX ZIP container before passing it to openpyxl.

    Defends against:
    - Non-ZIP disguised files and corrupted archives
    - Zip bombs (uncompressed byte cap, compression ratio cap, member cap)
    - Encrypted entries and ZIP path traversal member names
    - Macro-enabled payloads (vbaProject.bin)
    - Non-OOXML ZIP archives renamed to .xlsx
    - XML DTD / entity expansion payloads (<!DOCTYPE / <!ENTITY)
    """
    if not content.startswith(b"PK\x03\x04"):
        raise DatasetValidationError(
            "Uploaded .xlsx file is not a valid Excel workbook container.",
            code="invalid_workbook",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(content), "r") as zf:
            infos = zf.infolist()
            if not infos:
                raise DatasetValidationError(
                    "Uploaded Excel workbook is empty.",
                    code="invalid_workbook",
                )
            if len(infos) > _MAX_ZIP_MEMBERS:
                raise DatasetValidationError(
                    "Excel workbook contains too many archive entries.",
                    code="zip_bomb",
                )

            member_names: set[str] = set()
            total_uncompressed = 0
            total_compressed = 0

            for info in infos:
                name = info.filename
                if (
                    name.startswith(("/", "\\"))
                    or ".." in PurePosixPath(name).parts
                    or ".." in PureWindowsPath(name).parts
                    or "\x00" in name
                ):
                    raise DatasetValidationError(
                        "Excel workbook contains unsafe internal archive paths.",
                        code="invalid_workbook",
                    )
                if info.flag_bits & 0x1:
                    raise DatasetValidationError(
                        "Password-protected or encrypted Excel workbooks are not supported.",
                        code="invalid_workbook",
                    )
                lowered = name.lower()
                if lowered.endswith("vbaproject.bin") or "xl/macrosheets/" in lowered:
                    raise DatasetValidationError(
                        "Macro-enabled Excel workbooks are not permitted.",
                        code="unsafe_workbook",
                    )
                if info.file_size < 0 or info.compress_size < 0:
                    raise DatasetValidationError(
                        "Excel workbook archive metadata is invalid.",
                        code="invalid_workbook",
                    )

                total_uncompressed += info.file_size
                total_compressed += max(1, info.compress_size)
                if total_uncompressed > limits.max_zip_uncompressed_bytes:
                    raise DatasetValidationError(
                        "Excel workbook uncompressed size exceeds safety limit.",
                        code="zip_bomb",
                    )
                if info.file_size > 1024 * 1024:
                    entry_ratio = info.file_size / max(1, info.compress_size)
                    if entry_ratio > limits.max_zip_ratio:
                        raise DatasetValidationError(
                            "Excel workbook compression ratio exceeds safety limit.",
                            code="zip_bomb",
                        )
                member_names.add(lowered)

            overall_ratio = total_uncompressed / max(1, total_compressed)
            if total_uncompressed > 1024 * 1024 and overall_ratio > limits.max_zip_ratio:
                raise DatasetValidationError(
                    "Excel workbook compression ratio exceeds safety limit.",
                    code="zip_bomb",
                )

            if "[content_types].xml" not in member_names or "xl/workbook.xml" not in member_names:
                raise DatasetValidationError(
                    "Uploaded archive is not a valid OOXML Excel (.xlsx) workbook.",
                    code="invalid_workbook",
                )

            # Bounded XML scan for DTD/ENTITY declarations against XXE / billion-laughs.
            for info in infos:
                lowered = info.filename.lower()
                if not (lowered.endswith(".xml") or lowered.endswith(".rels")):
                    continue
                if info.is_dir():
                    continue
                with zf.open(info, "r") as stream:
                    chunk = stream.read(min(info.file_size, _MAX_XML_SCAN_BYTES) + 1)
                if len(chunk) > _MAX_XML_SCAN_BYTES:
                    raise DatasetValidationError(
                        "Excel workbook XML component exceeds safety limit.",
                        code="zip_bomb",
                    )
                if _DANGEROUS_XML_RE.search(chunk):
                    raise DatasetValidationError(
                        "Excel workbook contains disallowed XML DTD or entity declarations.",
                        code="unsafe_xml",
                    )
    except DatasetValidationError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError) as exc:
        raise DatasetValidationError(
            "Uploaded Excel workbook is corrupted or unreadable.",
            code="invalid_workbook",
        ) from exc


def decode_csv_bytes(content: bytes) -> tuple[str, str]:
    """Decode CSV bytes safely across supported encodings, rejecting binary payloads."""
    if not content:
        raise DatasetValidationError("Uploaded CSV file is empty.", code="empty_file")

    for prefix in _BINARY_MAGIC_PREFIXES:
        if content.startswith(prefix):
            raise DatasetValidationError(
                "Uploaded file content does not match a plain-text CSV file.",
                code="invalid_file_type",
            )

    if b"\x00" in content:
        if content.startswith((b"\xff\xfe", b"\xfe\xff")):
            raise DatasetValidationError(
                "UTF-16 encoded CSV files are not supported. Please export as UTF-8 CSV.",
                code="unsupported_encoding",
            )
        raise DatasetValidationError(
            "Uploaded CSV file contains binary null bytes and cannot be parsed safely.",
            code="invalid_file_type",
        )

    decoded: str | None = None
    used_encoding = ""
    for encoding in _SUPPORTED_TEXT_ENCODINGS:
        try:
            candidate = content.decode(encoding, errors="strict")
        except UnicodeDecodeError:
            continue
        decoded = candidate
        used_encoding = encoding
        break

    if decoded is None:
        raise DatasetValidationError(
            "Unsupported CSV character encoding. Please upload UTF-8 or Windows-1252 CSV.",
            code="unsupported_encoding",
        )

    if not decoded.strip():
        raise DatasetValidationError("Uploaded CSV file contains no data.", code="empty_file")

    # Reject text streams dominated by control characters (mislabelled binaries).
    sample = decoded[:16_384]
    control_count = sum(
        1 for ch in sample if ord(ch) < 0x20 and ch not in ("\t", "\r", "\n")
    )
    if sample and (control_count / len(sample)) > 0.01:
        raise DatasetValidationError(
            "Uploaded CSV file contains excessive control characters.",
            code="unsupported_encoding",
        )

    return decoded, used_encoding


def detect_and_validate_file_type(
    filename: str | None,
    content: bytes,
    *,
    limits: AnalyticsLimits,
) -> Literal["csv", "xlsx"]:
    """Validate upload size, extension, and actual byte structure."""
    if not content:
        raise DatasetValidationError("Uploaded file is empty.", code="empty_file")
    if len(content) > limits.max_upload_bytes:
        max_mb = limits.max_upload_bytes // (1024 * 1024)
        raise DatasetValidationError(
            f"Uploaded file exceeds maximum allowed size of {max_mb} MB.",
            code="file_too_large",
        )

    ext = _extract_extension(filename or "")
    if ext not in ALLOWED_FILE_EXTENSIONS:
        raise DatasetValidationError(
            "Unsupported file type. Only .csv and .xlsx files are accepted.",
            code="invalid_extension",
        )

    if ext == ".xlsx":
        validate_xlsx_zip_safety(content, limits=limits)
        return "xlsx"

    decode_csv_bytes(content)
    return "csv"


def normalize_column_names(
    raw_columns: Sequence[Any],
) -> tuple[list[str], dict[str, str]]:
    """Normalize arbitrary/duplicate/blank headers into unique safe identifiers.

    Returns ``(normalized_columns, normalized_to_original_display_map)``.
    """
    normalized: list[str] = []
    display_map: dict[str, str] = {}
    used: set[str] = set()

    for idx, raw in enumerate(raw_columns, start=1):
        original_display = sanitize_untrusted_text(raw, max_len=120)
        if not original_display or original_display.lower().startswith("unnamed:"):
            base = f"column_{idx}"
            original_display = original_display or f"Column {idx}"
        else:
            ascii_lower = (
                original_display.lower()
                .replace("%", "pct")
                .replace("$", "usd")
                .replace("#", "num")
            )
            cleaned = _NON_IDENT_RE.sub("_", ascii_lower)
            cleaned = _MULTI_UNDERSCORE_RE.sub("_", cleaned).strip("_")
            if not cleaned:
                base = f"column_{idx}"
            else:
                if cleaned[0].isdigit():
                    cleaned = f"col_{cleaned}"
                base = cleaned[:_MAX_COLUMN_NAME_LENGTH].rstrip("_") or f"column_{idx}"

        candidate = base
        suffix = 2
        while candidate in used:
            suffix_str = f"_{suffix}"
            candidate = f"{base[: _MAX_COLUMN_NAME_LENGTH - len(suffix_str)]}{suffix_str}"
            suffix += 1

        used.add(candidate)
        normalized.append(candidate)
        display_map[candidate] = original_display

    return normalized, display_map


def sanitize_cell_for_export(value: Any) -> Any:
    """Neutralize spreadsheet formula injection in exported CSV string cells."""
    if isinstance(value, str) and value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def workspace_storage_subdir_name(workspace_id: str) -> str:
    """Map an arbitrary validated workspace_id to a traversal-proof folder name."""
    ws = workspace_id.strip() if isinstance(workspace_id, str) else ""
    if not ws or len(ws) > 64:
        raise DatasetValidationError("Invalid workspace identifier.", code="path_traversal")
    digest = hashlib.sha256(ws.encode("utf-8")).hexdigest()[:24]
    return f"ws_{digest}"


def resolve_workspace_storage_path(
    base_dir: Path,
    workspace_id: str,
    storage_key: str,
) -> Path:
    """Resolve an opaque server-generated storage key strictly inside workspace dir.

    Checks symlink status BEFORE calling ``resolve()`` so intra-directory and
    cross-workspace symlinks cannot evade detection.
    """
    if not isinstance(storage_key, str) or not _STORAGE_KEY_RE.fullmatch(storage_key):
        raise DatasetValidationError(
            "Invalid dataset storage reference.",
            code="path_traversal",
        )
    base_resolved = base_dir.resolve()
    ws_raw = base_resolved / workspace_storage_subdir_name(workspace_id)
    if ws_raw.is_symlink():
        raise DatasetValidationError(
            "Symlink storage directory is forbidden.",
            code="path_traversal",
        )
    ws_dir = ws_raw.resolve()
    if not ws_dir.is_relative_to(base_resolved) or ws_dir == base_resolved:
        raise DatasetValidationError(
            "Storage path escaped base directory.",
            code="path_traversal",
        )

    candidate_raw = ws_dir / storage_key
    if candidate_raw.is_symlink():
        raise DatasetValidationError(
            "Symlink dataset file is forbidden.",
            code="path_traversal",
        )
    candidate = candidate_raw.resolve()
    if not candidate.is_relative_to(ws_dir) or candidate.parent != ws_dir:
        raise DatasetValidationError(
            "Storage path escaped workspace directory.",
            code="path_traversal",
        )
    return candidate


def validate_storage_key_file_type(storage_key: str, expected_file_type: str) -> None:
    """Ensure storage key suffix matches the declared dataset file type."""
    if expected_file_type not in ALLOWED_FILE_TYPES:
        raise DatasetValidationError("Unsupported dataset file type.", code="invalid_file_type")
    if not _STORAGE_KEY_RE.fullmatch(storage_key):
        raise DatasetValidationError("Invalid storage key.", code="path_traversal")
    if not storage_key.endswith(f".{expected_file_type}"):
        raise DatasetValidationError("Storage key type mismatch.", code="invalid_file_type")


def ensure_safe_directory(path: Path) -> None:
    """Create a directory with restrictive owner-only permissions."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
