from __future__ import annotations

import io
import zipfile
from pathlib import Path

import openpyxl
import pytest

from app.agents.analytics_agent.ingestion import (
    delete_stored_dataset_file,
    ingest_dataset_bytes,
    list_xlsx_sheets,
    read_stored_dataset_bytes,
    store_dataset_file,
)
from app.tools.analytics.validation import (
    AnalyticsLimits,
    DatasetValidationError,
    normalize_column_names,
    resolve_workspace_storage_path,
    sanitize_cell_for_export,
    sanitize_original_filename,
)


def _make_xlsx_bytes(sheets: dict[str, list[list[object]]]) -> bytes:
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        if first:
            ws = wb.active
            ws.title = name
            first = False
        else:
            ws = wb.create_sheet(title=name)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_csv_ingestion_normalization_and_profiling() -> None:
    raw = (
        "Order Date,Product Name,Revenue ($),Region,Notes,Empty Col,Product Name\n"
        "2026-01-05,Widget A,\"$1,200.50\",North,ok,,dup1\n"
        "2026-01-10,Widget B,\"$800.00\",South,,,dup2\n"
        "2026-01-10,Widget B,\"$800.00\",South,,,dup2\n"
        "2026-02-01,Widget A,N/A,North,missing,,dup3\n"
    ).encode("utf-8")

    parsed = ingest_dataset_bytes("sales_q1.csv", raw)
    assert parsed.file_type == "csv"
    assert parsed.profile.row_count == 4
    assert parsed.profile.column_count == 7
    assert parsed.profile.duplicate_row_count == 1
    assert "order_date" in parsed.profile.datetime_columns
    assert "revenue_usd" in parsed.profile.numeric_columns
    assert "empty_col" in parsed.profile.empty_columns
    assert "product_name_2" in parsed.dataframe.columns
    assert parsed.profile.missing_cell_count >= 5
    rev_col = next(c for c in parsed.profile.columns if c.name == "revenue_usd")
    assert rev_col.numeric_stats is not None
    assert rev_col.numeric_stats.sum == pytest.approx(2800.5)
    assert rev_col.numeric_stats.mean == pytest.approx(933.5)
    assert len(parsed.preview.rows) == 4


def test_xlsx_ingestion_multiple_sheets_and_selection() -> None:
    content = _make_xlsx_bytes(
        {
            "Summary": [["Metric", "Value"], ["Orders", 42]],
            "Transactions": [
                ["Date", "Region", "Revenue"],
                ["2026-01-01", "West", 100.0],
                ["2026-02-01", "East", 250.0],
            ],
        }
    )
    limits = AnalyticsLimits()
    assert list_xlsx_sheets(content, limits=limits) == ["Summary", "Transactions"]

    parsed = ingest_dataset_bytes(
        "workbook.xlsx",
        content,
        sheet_name="Transactions",
        limits=limits,
    )
    assert parsed.file_type == "xlsx"
    assert parsed.sheet_name == "Transactions"
    assert parsed.available_sheets == ["Summary", "Transactions"]
    assert parsed.profile.row_count == 2
    assert "revenue" in parsed.profile.numeric_columns

    with pytest.raises(DatasetValidationError) as exc_info:
        ingest_dataset_bytes("workbook.xlsx", content, sheet_name="MissingSheet", limits=limits)
    assert exc_info.value.code == "sheet_not_found"


def test_csv_missing_header_detection() -> None:
    raw = b"101,250.5,2026-01-01\n102,300.0,2026-01-02\n103,150.0,2026-01-03\n"
    parsed = ingest_dataset_bytes("no_header.csv", raw)
    assert list(parsed.dataframe.columns) == ["column_1", "column_2", "column_3"]
    assert parsed.profile.row_count == 3
    assert any("No header row detected" in w for w in parsed.warnings)


def test_csv_semicolon_delimiter_and_cp1252_encoding() -> None:
    text = "Region;Product;Price\nZ\u00fcrich;Caf\u00e9;12.5\nM\u00fcnchen;Tea;8.0\n"
    raw = text.encode("cp1252")
    parsed = ingest_dataset_bytes("euro.csv", raw)
    assert parsed.profile.row_count == 2
    assert "price" in parsed.profile.numeric_columns
    assert any("Windows-1252" in w for w in parsed.warnings)


@pytest.mark.parametrize(
    ("filename", "payload", "expected_code"),
    [
        ("empty.csv", b"", "empty_file"),
        ("spaces.csv", b"   \n  \r\n", "empty_file"),
        ("header_only.csv", b"a,b,c\n", "empty_file"),
        ("script.py", b"print('hi')", "invalid_extension"),
        ("macro.xlsm", b"PK\x03\x04fake", "invalid_extension"),
        ("legacy.xls", b"\xd0\xcf\x11\xe0fake", "invalid_extension"),
        ("pdf_as_csv.csv", b"%PDF-1.7\nhello", "invalid_file_type"),
        ("zip_as_csv.csv", b"PK\x03\x04hello", "invalid_file_type"),
        ("null_bytes.csv", b"a,b\n1,\x002\n", "invalid_file_type"),
        ("utf16.csv", "a,b\n1,2\n".encode("utf-16"), "unsupported_encoding"),
        ("bad_quote.csv", b'a,b\n"unclosed quote,2\n3,4\n', "malformed_csv"),
        ("fake.xlsx", b"not a zip archive at all", "invalid_workbook"),
    ],
)
def test_ingestion_rejects_invalid_and_malformed_uploads(
    filename: str,
    payload: bytes,
    expected_code: str,
) -> None:
    with pytest.raises(DatasetValidationError) as exc_info:
        ingest_dataset_bytes(filename, payload)
    assert exc_info.value.code == expected_code


def test_xlsx_rejects_generic_zip_macro_payload_and_xxe() -> None:
    # 1. Generic ZIP disguised as .xlsx
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("hello.txt", "world")
    with pytest.raises(DatasetValidationError) as exc:
        ingest_dataset_bytes("not_excel.xlsx", buf.getvalue())
    assert exc.value.code == "invalid_workbook"

    # 2. Macro-enabled payload smuggled into .xlsx
    valid = _make_xlsx_bytes({"Sheet1": [["a", "b"], [1, 2]]})
    buf_macro = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(valid), "r") as zin, zipfile.ZipFile(buf_macro, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr("xl/vbaProject.bin", b"macro-bytes")
    with pytest.raises(DatasetValidationError) as exc:
        ingest_dataset_bytes("macro.xlsx", buf_macro.getvalue())
    assert exc.value.code == "unsafe_workbook"

    # 3. XXE entity declaration inside XML
    buf_xxe = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(valid), "r") as zin, zipfile.ZipFile(buf_xxe, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/workbook.xml":
                data = b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>' + data
            zout.writestr(item, data)
    with pytest.raises(DatasetValidationError) as exc:
        ingest_dataset_bytes("xxe.xlsx", buf_xxe.getvalue())
    assert exc.value.code == "unsafe_xml"


def test_xlsx_rejects_zip_bomb_compression_ratio() -> None:
    valid = _make_xlsx_bytes({"Sheet1": [["a"], [1]]})
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(valid), "r") as zin, zipfile.ZipFile(
        buf, "w", compression=zipfile.ZIP_DEFLATED
    ) as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        # Highly compressible ~2 MiB payload triggers ratio > 10.
        zout.writestr("xl/media/bomb.xml", b"A" * (2 * 1024 * 1024))

    strict_limits = AnalyticsLimits(max_zip_ratio=10.0)
    with pytest.raises(DatasetValidationError) as exc:
        ingest_dataset_bytes("bomb.xlsx", buf.getvalue(), limits=strict_limits)
    assert exc.value.code == "zip_bomb"


def test_ingestion_enforces_size_row_column_and_cell_limits() -> None:
    csv_data = b"a,b,c\n1,2,3\n4,5,6\n7,8,9\n"
    with pytest.raises(DatasetValidationError) as exc:
        ingest_dataset_bytes("big.csv", csv_data, limits=AnalyticsLimits(max_upload_bytes=10))
    assert exc.value.code == "file_too_large"

    with pytest.raises(DatasetValidationError) as exc:
        ingest_dataset_bytes("rows.csv", csv_data, limits=AnalyticsLimits(max_rows=2))
    assert exc.value.code == "too_many_rows"

    with pytest.raises(DatasetValidationError) as exc:
        ingest_dataset_bytes("cols.csv", csv_data, limits=AnalyticsLimits(max_columns=2))
    assert exc.value.code == "too_many_columns"

    with pytest.raises(DatasetValidationError) as exc:
        ingest_dataset_bytes("cells.csv", csv_data, limits=AnalyticsLimits(max_cells=5))
    assert exc.value.code == "too_many_cells"


def test_column_normalization_handles_duplicates_collisions_and_injection() -> None:
    cols, mapping = normalize_column_names(
        ["A", "a", "a_2", "", "Unnamed: 4", "2026 Sales (%)", "=HYPERLINK('http://evil')"]
    )
    assert len(cols) == len(set(cols))
    assert cols[0] == "a"
    assert cols[1] == "a_2"
    assert cols[2] == "a_2_2"
    assert cols[3] == "column_4"
    assert cols[4] == "column_5"
    assert cols[5] == "col_2026_sales_pct"
    assert not cols[6].startswith("=")
    assert mapping["a"] == "A"


def test_filename_export_and_storage_path_traversal_protection(tmp_path: Path) -> None:
    assert sanitize_original_filename("../../etc/passwd.csv") == "passwd.csv"
    assert sanitize_original_filename(r"C:\Windows\System32\data.xlsx") == "data.xlsx"
    assert sanitize_cell_for_export("=SUM(A1:A10)") == "'=SUM(A1:A10)"
    assert sanitize_cell_for_export("+cmd|' /C calc'!A0") == "'+cmd|' /C calc'!A0"
    assert sanitize_cell_for_export(-42.5) == -42.5
    assert sanitize_cell_for_export("normal text") == "normal text"

    key, digest = store_dataset_file(tmp_path, "ws-alpha", "csv", b"a,b\n1,2\n")
    assert len(digest) == 64
    assert read_stored_dataset_bytes(
        tmp_path, "ws-alpha", key, "csv", limits=AnalyticsLimits()
    ) == b"a,b\n1,2\n"

    # Cross-workspace read cannot find ws-alpha file under ws-beta directory.
    with pytest.raises(DatasetValidationError):
        read_stored_dataset_bytes(
            tmp_path, "ws-beta", key, "csv", limits=AnalyticsLimits()
        )

    # Traversal storage keys are rejected outright.
    for bad_key in ("../secret.csv", "/etc/passwd", "abc.csv", key + "../x.csv"):
        with pytest.raises(DatasetValidationError) as exc:
            resolve_workspace_storage_path(tmp_path, "ws-alpha", bad_key)
        assert exc.value.code == "path_traversal"

    assert delete_stored_dataset_file(tmp_path, "ws-alpha", key, "csv") is True
    assert delete_stored_dataset_file(tmp_path, "ws-alpha", key, "csv") is False
