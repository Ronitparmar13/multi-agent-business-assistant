"""CSV and Excel (.xlsx) dataset ingestion with validation and safe storage."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import openpyxl
import pandas as pd

from app.agents.analytics_agent.profiling import profile_dataframe
from app.agents.analytics_agent.schemas import DatasetPreview, DatasetProfile
from app.agents.analytics_agent.profiling import build_preview
from app.tools.analytics.validation import (
    AnalyticsLimits,
    DatasetValidationError,
    decode_csv_bytes,
    detect_and_validate_file_type,
    ensure_safe_directory,
    normalize_column_names,
    resolve_workspace_storage_path,
    sanitize_original_filename,
    validate_storage_key_file_type,
    validate_xlsx_zip_safety,
)

_POSSIBLE_DELIMITERS = (",", ";", "\t", "|")
_MISSING_VALUES_TOKENS = {"", "na", "n/a", "null", "none", "nan", "-"}
_NUMBER_LIKE_RE = re.compile(r"^[+-]?[\$€£₹]?\d[\d,]*(\.\d+)?%?$")
_DATE_LIKE_RE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}")


@dataclass(frozen=True)
class ParsedDataset:
    """In-memory result of validating and parsing an uploaded CSV/XLSX dataset."""

    dataframe: pd.DataFrame
    file_type: Literal["csv", "xlsx"]
    original_column_map: dict[str, str]
    sheet_name: str | None
    available_sheets: list[str]
    profile: DatasetProfile
    preview: DatasetPreview
    warnings: list[str]


def _sniff_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:25])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters="".join(_POSSIBLE_DELIMITERS))
        if dialect.delimiter in _POSSIBLE_DELIMITERS:
            return dialect.delimiter
    except csv.Error:
        pass

    counts = {d: sample.count(d) for d in _POSSIBLE_DELIMITERS}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else ","


def _looks_like_data_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, (int, float, bool)):
        return True
    text = str(value).strip()
    if not text:
        return True
    if _NUMBER_LIKE_RE.fullmatch(text):
        return True
    if _DATE_LIKE_RE.match(text):
        return True
    return False


def _is_missing_header_row(first_row: list[Any], second_row: list[Any] | None) -> bool:
    """Conservatively detect when row 0 is actually data rather than column names."""
    if not first_row or second_row is None:
        return False
    non_empty = [cell for cell in first_row if cell is not None and str(cell).strip() != ""]
    if not non_empty:
        return True
    # If every non-empty cell looks purely numeric/date-like, treat as missing header.
    return all(_looks_like_data_value(cell) for cell in non_empty)


def _clean_cell_missing(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.lower() in _MISSING_VALUES_TOKENS:
            return None
        return stripped
    return value


def _build_dataframe_from_rows(
    rows: list[list[Any]],
    *,
    limits: AnalyticsLimits,
    warnings: list[str],
) -> tuple[pd.DataFrame, dict[str, str]]:
    """Convert raw parsed rows into a bounded, header-normalized DataFrame."""
    # Drop completely empty trailing/leading blank lines.
    non_empty_rows = [
        row for row in rows if any(cell is not None and str(cell).strip() != "" for cell in row)
    ]
    if not non_empty_rows:
        raise DatasetValidationError(
            "Dataset contains no non-empty rows.",
            code="empty_file",
        )

    max_width = max(len(r) for r in non_empty_rows)
    if max_width == 0:
        raise DatasetValidationError("Dataset contains no columns.", code="empty_file")
    if max_width > limits.max_columns:
        raise DatasetValidationError(
            f"Dataset has {max_width} columns, exceeding maximum of {limits.max_columns}.",
            code="too_many_columns",
        )

    padded = [row + [None] * (max_width - len(row)) for row in non_empty_rows]
    first_row = padded[0]
    second_row = padded[1] if len(padded) > 1 else None

    if _is_missing_header_row(first_row, second_row):
        raw_headers: list[Any] = [f"column_{i}" for i in range(1, max_width + 1)]
        data_rows = padded
        warnings.append(
            "No header row detected; generated default column names (column_1, column_2, ...)."
        )
    else:
        raw_headers = first_row
        data_rows = padded[1:]

    if len(data_rows) > limits.max_rows:
        raise DatasetValidationError(
            f"Dataset has {len(data_rows)} rows, exceeding maximum of {limits.max_rows}.",
            code="too_many_rows",
        )
    total_cells = len(data_rows) * max_width
    if total_cells > limits.max_cells:
        raise DatasetValidationError(
            f"Dataset has {total_cells} cells, exceeding maximum of {limits.max_cells}.",
            code="too_many_cells",
        )

    normalized_cols, orig_map = normalize_column_names(raw_headers)
    if len(set(str(h).strip().lower() for h in raw_headers if h is not None and str(h).strip())) < len(
        [h for h in raw_headers if h is not None and str(h).strip()]
    ):
        warnings.append("Duplicate column names were detected and renamed deterministically.")

    if not data_rows:
        raise DatasetValidationError(
            "Dataset has a header row but no data rows.",
            code="empty_file",
        )

    cleaned_rows = [[_clean_cell_missing(cell) for cell in row] for row in data_rows]
    df = pd.DataFrame(cleaned_rows, columns=normalized_cols)
    return df, orig_map


def parse_csv_bytes(
    content: bytes,
    *,
    limits: AnalyticsLimits,
) -> tuple[pd.DataFrame, dict[str, str], list[str]]:
    """Safely parse validated CSV bytes into a normalized DataFrame."""
    decoded, encoding_used = decode_csv_bytes(content)
    warnings: list[str] = []
    if encoding_used == "cp1252":
        warnings.append("Decoded CSV using Windows-1252 fallback encoding.")

    delimiter = _sniff_delimiter(decoded)
    rows: list[list[Any]] = []
    try:
        reader = csv.reader(io.StringIO(decoded, newline=""), delimiter=delimiter, strict=True)
        for row in reader:
            rows.append(row)
            # Enforce row cap during streaming parse (+1 for potential header row).
            if len(rows) > limits.max_rows + 2:
                raise DatasetValidationError(
                    f"Dataset exceeds maximum allowed row count of {limits.max_rows}.",
                    code="too_many_rows",
                )
            if len(row) > limits.max_columns:
                raise DatasetValidationError(
                    f"Dataset exceeds maximum allowed column count of {limits.max_columns}.",
                    code="too_many_columns",
                )
    except csv.Error as exc:
        raise DatasetValidationError(
            f"Malformed CSV file: could not parse row structure.",
            code="malformed_csv",
        ) from exc

    # Reject severely inconsistent/ragged CSVs (e.g. unclosed quotes or random text).
    non_empty = [r for r in rows if any(str(c).strip() for c in r)]
    if not non_empty:
        raise DatasetValidationError("Uploaded CSV file contains no usable rows.", code="empty_file")
    if len(non_empty) >= 2:
        expected_width = len(non_empty[0])
        if expected_width > 0:
            ragged = sum(1 for r in non_empty[1:] if len(r) != expected_width)
            if ragged / (len(non_empty) - 1) > 0.25:
                warnings.append(
                    f"{ragged} row(s) had inconsistent column counts and were padded with empty cells."
                )

    df, orig_map = _build_dataframe_from_rows(rows, limits=limits, warnings=warnings)
    return df, orig_map, warnings


def list_xlsx_sheets(content: bytes, *, limits: AnalyticsLimits) -> list[str]:
    """Validate workbook container and return worksheet names without loading full data."""
    validate_xlsx_zip_safety(content, limits=limits)
    wb = None
    try:
        wb = openpyxl.load_workbook(
            io.BytesIO(content),
            read_only=True,
            data_only=True,
            keep_links=False,
        )
        sheets = list(wb.sheetnames)
        if not sheets:
            raise DatasetValidationError("Excel workbook contains no worksheets.", code="invalid_workbook")
        if len(sheets) > limits.max_sheets:
            raise DatasetValidationError(
                f"Excel workbook has {len(sheets)} sheets, exceeding maximum of {limits.max_sheets}.",
                code="too_many_sheets",
            )
        return sheets
    except DatasetValidationError:
        raise
    except Exception as exc:
        raise DatasetValidationError(
            "Uploaded Excel workbook is corrupted or unreadable.",
            code="invalid_workbook",
        ) from exc
    finally:
        if wb is not None:
            wb.close()


def parse_xlsx_bytes(
    content: bytes,
    *,
    sheet_name: str | None = None,
    limits: AnalyticsLimits,
) -> tuple[pd.DataFrame, dict[str, str], str, list[str], list[str]]:
    """Safely parse one worksheet from a validated .xlsx workbook."""
    validate_xlsx_zip_safety(content, limits=limits)
    warnings: list[str] = []
    wb = None
    try:
        wb = openpyxl.load_workbook(
            io.BytesIO(content),
            read_only=True,
            data_only=True,
            keep_links=False,
        )
        available_sheets = list(wb.sheetnames)
        if not available_sheets:
            raise DatasetValidationError("Excel workbook contains no worksheets.", code="invalid_workbook")
        if len(available_sheets) > limits.max_sheets:
            raise DatasetValidationError(
                f"Excel workbook has {len(available_sheets)} sheets, exceeding maximum of {limits.max_sheets}.",
                code="too_many_sheets",
            )

        selected = sheet_name.strip() if isinstance(sheet_name, str) and sheet_name.strip() else available_sheets[0]
        if selected not in available_sheets:
            raise DatasetValidationError(
                f"Worksheet '{selected}' was not found in the workbook.",
                code="sheet_not_found",
            )

        ws = wb[selected]
        rows: list[list[Any]] = []
        cell_budget_used = 0
        for raw_row in ws.iter_rows(values_only=True):
            row = list(raw_row)
            if len(row) > limits.max_columns:
                raise DatasetValidationError(
                    f"Worksheet exceeds maximum allowed column count of {limits.max_columns}.",
                    code="too_many_columns",
                )
            rows.append(row)
            cell_budget_used += len(row)
            if len(rows) > limits.max_rows + 2:
                raise DatasetValidationError(
                    f"Worksheet exceeds maximum allowed row count of {limits.max_rows}.",
                    code="too_many_rows",
                )
            if cell_budget_used > limits.max_cells + limits.max_columns * 2:
                raise DatasetValidationError(
                    f"Worksheet exceeds maximum allowed cell count of {limits.max_cells}.",
                    code="too_many_cells",
                )
    except DatasetValidationError:
        raise
    except Exception as exc:
        raise DatasetValidationError(
            "Uploaded Excel workbook is corrupted or unreadable.",
            code="invalid_workbook",
        ) from exc
    finally:
        if wb is not None:
            wb.close()

    df, orig_map = _build_dataframe_from_rows(rows, limits=limits, warnings=warnings)
    return df, orig_map, selected, available_sheets, warnings


def ingest_dataset_bytes(
    filename: str | None,
    content: bytes,
    *,
    sheet_name: str | None = None,
    limits: AnalyticsLimits | None = None,
    preview_rows: int = 25,
) -> ParsedDataset:
    """Validate, parse, profile, and preview uploaded CSV or XLSX bytes."""
    effective_limits = limits or AnalyticsLimits()
    safe_filename = sanitize_original_filename(filename)
    file_type = detect_and_validate_file_type(safe_filename, content, limits=effective_limits)

    if file_type == "csv":
        df, orig_map, warnings = parse_csv_bytes(content, limits=effective_limits)
        selected_sheet: str | None = None
        available_sheets: list[str] = []
    else:
        df, orig_map, selected_sheet, available_sheets, warnings = parse_xlsx_bytes(
            content,
            sheet_name=sheet_name,
            limits=effective_limits,
        )

    profile = profile_dataframe(
        df,
        original_column_map=orig_map,
        sheet_name=selected_sheet,
        available_sheets=available_sheets,
        warnings=warnings,
    )
    preview = build_preview(df, offset=0, limit=preview_rows)
    return ParsedDataset(
        dataframe=df,
        file_type=file_type,
        original_column_map=orig_map,
        sheet_name=selected_sheet,
        available_sheets=available_sheets,
        profile=profile,
        preview=preview,
        warnings=profile.warnings,
    )


def store_dataset_file(
    storage_dir: Path,
    workspace_id: str,
    file_type: Literal["csv", "xlsx"],
    content: bytes,
) -> tuple[str, str]:
    """Persist validated dataset bytes atomically using an opaque server-side key.

    Returns ``(storage_key, sha256_hex)``.
    """
    storage_key = f"{uuid.uuid4().hex}.{file_type}"
    validate_storage_key_file_type(storage_key, file_type)
    target_path = resolve_workspace_storage_path(storage_dir, workspace_id, storage_key)
    ensure_safe_directory(storage_dir.resolve())
    ensure_safe_directory(target_path.parent)

    fd, tmp_name = tempfile.mkstemp(prefix=".upload_", dir=target_path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        os.replace(tmp_name, target_path)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise

    digest = hashlib.sha256(content).hexdigest()
    return storage_key, digest


def read_stored_dataset_bytes(
    storage_dir: Path,
    workspace_id: str,
    storage_key: str,
    file_type: str,
    *,
    limits: AnalyticsLimits,
) -> bytes:
    """Read stored dataset bytes strictly inside the verified workspace directory."""
    validate_storage_key_file_type(storage_key, file_type)
    path = resolve_workspace_storage_path(storage_dir, workspace_id, storage_key)
    if not path.is_file():
        raise DatasetValidationError("Dataset file could not be found in storage.", code="storage_missing")
    size = path.stat().st_size
    if size > limits.max_upload_bytes:
        raise DatasetValidationError("Stored dataset exceeds configured size limit.", code="file_too_large")
    return path.read_bytes()


def delete_stored_dataset_file(
    storage_dir: Path,
    workspace_id: str,
    storage_key: str,
    file_type: str,
) -> bool:
    """Remove a regular dataset file safely inside its workspace storage directory."""
    validate_storage_key_file_type(storage_key, file_type)
    path = resolve_workspace_storage_path(storage_dir, workspace_id, storage_key)
    if not path.exists():
        return False
    if not path.is_file():
        raise DatasetValidationError(
            "Refusing to remove non-regular dataset path.",
            code="path_traversal",
        )
    path.unlink()
    return True


def load_dataset_dataframe(
    path: Path,
    file_type: Literal["csv", "xlsx"],
    *,
    sheet_name: str | None = None,
    limits: AnalyticsLimits,
) -> tuple[pd.DataFrame, dict[str, str], str | None, list[str], list[str]]:
    """Load a dataset file from a verified path with full validation."""
    if not path.is_file():
        raise DatasetValidationError("Dataset file not found.", code="storage_missing")
    if path.stat().st_size > limits.max_upload_bytes:
        raise DatasetValidationError("Dataset file exceeds maximum allowed size.", code="file_too_large")
    content = path.read_bytes()
    if file_type == "csv":
        df, orig_map, warnings = parse_csv_bytes(content, limits=limits)
        return df, orig_map, None, [], warnings
    return parse_xlsx_bytes(content, sheet_name=sheet_name, limits=limits)
