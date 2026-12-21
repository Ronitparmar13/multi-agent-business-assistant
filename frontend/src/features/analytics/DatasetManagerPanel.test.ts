import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { DatasetDetail, DatasetProfile, DatasetSummary } from "../../types/analytics";
import {
  applyDatasetLoaded,
  applyDatasetLoadFailed,
  beginDatasetSelection,
  clearDeletedDatasetSelection,
  initialDatasetSelection,
  resolveDisplayedSheet,
  type DatasetSelectionState,
} from "./analyticsUtils";
import { DatasetManagerPanel } from "./DatasetManagerPanel";

const WORKBOOK_SHEETS = [
  "Read_Me",
  "Sales_Transactions",
  "Product_Catalog",
  "Regional_Targets",
];

function makeProfile(sheetName: string | null, colName: string): DatasetProfile {
  return {
    row_count: 2,
    column_count: 1,
    duplicate_row_count: 0,
    missing_cell_count: 0,
    missing_cell_pct: 0,
    total_cell_count: 2,
    numeric_columns: [],
    datetime_columns: [],
    boolean_columns: [],
    categorical_columns: [],
    text_columns: [colName],
    empty_columns: [],
    sheet_name: sheetName,
    available_sheets: sheetName ? WORKBOOK_SHEETS : [],
    warnings: [],
    columns: [],
  };
}

function makeSummary(id: string, filename: string, sheetName: string | null): DatasetSummary {
  return {
    id,
    workspace_id: "ws-demo",
    original_filename: filename,
    file_type: sheetName ? "xlsx" : "csv",
    file_size_bytes: 2048,
    content_sha256: `sha-${id}`,
    sheet_name: sheetName,
    available_sheets: sheetName ? WORKBOOK_SHEETS : [],
    row_count: 10,
    column_count: 3,
    uploaded_by: "owner-1",
    status: "ready",
    created_at: "2026-12-21T10:00:00Z",
    updated_at: "2026-12-21T10:00:00Z",
  };
}

function makeDetail(
  base: DatasetSummary,
  activeSheet: string | null,
  previewCol: string,
  previewVal: string
): DatasetDetail {
  return {
    ...base,
    // Persistent dataset metadata remains the workbook's default sheet_name.
    profile: makeProfile(activeSheet, previewCol),
    preview: {
      columns: [previewCol],
      rows: [{ [previewCol]: previewVal }],
      total_rows: 1,
      offset: 0,
      limit: 25,
    },
  };
}

function renderPanel(
  datasets: DatasetSummary[],
  state: DatasetSelectionState,
  previewLoading = false
): string {
  return renderToStaticMarkup(
    createElement(DatasetManagerPanel, {
      datasets,
      selectedId: state.selectedId,
      selectedDetail: state.selectedDetail,
      preview: state.preview,
      previewLoading,
      loading: false,
      canDelete: true,
      activeSheet: state.activeSheet,
      onSelect: () => undefined,
      onDelete: async () => undefined,
      onRefresh: () => undefined,
      onChangeSheet: () => undefined,
      onPreviewPage: () => undefined,
    })
  );
}

function extractBadgeText(html: string, datasetId: string): string | null {
  const re = new RegExp(`data-testid="dataset-sheet-badge-${datasetId}">([^<]*)<`);
  const match = re.exec(html);
  return match ? match[1] : null;
}

describe("DatasetManagerPanel worksheet badge propagation", () => {
  it("tracks initial sheet, switches across workbook sheets, isolates datasets, and preserves defaults", () => {
    const workbookA = makeSummary("ds-a", "business_workbook.xlsx", "Read_Me");
    const workbookB = makeSummary("ds-b", "other_workbook.xlsx", "Overview");
    const datasets = [workbookA, workbookB];

    // 1. Initial worksheet selection: Read_Me
    let state = beginDatasetSelection(initialDatasetSelection, "ds-a");
    state = applyDatasetLoaded(state, makeDetail(workbookA, "Read_Me", "readme_note", "Welcome"));
    let html = renderPanel(datasets, state);
    expect(extractBadgeText(html, "ds-a")).toBe("Read_Me");
    expect(extractBadgeText(html, "ds-b")).toBe("Overview");
    expect(html).toContain("readme_note");
    expect(html).toContain('<option value="Read_Me" selected="">Read_Me</option>');

    // 2. Switch Read_Me -> Sales_Transactions (immediate badge update; stale preview hidden)
    state = beginDatasetSelection(state, "ds-a", "Sales_Transactions");
    html = renderPanel(datasets, state, true);
    expect(extractBadgeText(html, "ds-a")).toBe("Sales_Transactions");
    expect(extractBadgeText(html, "ds-b")).toBe("Overview");
    expect(html).not.toContain("readme_note");
    expect(html).toContain("Loading preview rows");

    state = applyDatasetLoaded(
      state,
      makeDetail(workbookA, "Sales_Transactions", "revenue", "50140")
    );
    html = renderPanel(datasets, state);
    expect(extractBadgeText(html, "ds-a")).toBe("Sales_Transactions");
    expect(html).toContain('<option value="Sales_Transactions" selected="">Sales_Transactions</option>');
    expect(html).toContain("revenue");
    // Persistent dataset metadata was NOT mutated.
    expect(workbookA.sheet_name).toBe("Read_Me");

    // 3. Switch to Product_Catalog
    state = beginDatasetSelection(state, "ds-a", "Product_Catalog");
    state = applyDatasetLoaded(
      state,
      makeDetail(workbookA, "Product_Catalog", "sku", "CS-100")
    );
    html = renderPanel(datasets, state);
    expect(extractBadgeText(html, "ds-a")).toBe("Product_Catalog");
    expect(html).toContain('<option value="Product_Catalog" selected="">Product_Catalog</option>');
    expect(html).toContain("sku");

    // 4. Switch to Regional_Targets
    state = beginDatasetSelection(state, "ds-a", "Regional_Targets");
    state = applyDatasetLoaded(
      state,
      makeDetail(workbookA, "Regional_Targets", "target_usd", "90000")
    );
    html = renderPanel(datasets, state);
    expect(extractBadgeText(html, "ds-a")).toBe("Regional_Targets");
    expect(html).toContain('<option value="Regional_Targets" selected="">Regional_Targets</option>');
    expect(html).toContain("target_usd");
    expect(workbookA.sheet_name).toBe("Read_Me");

    // 5. Switch to Dataset B: Regional_Targets must NOT bleed onto Dataset B while loading
    state = beginDatasetSelection(state, "ds-b");
    expect(state.activeSheet).toBeNull();
    expect(state.selectedDetail).toBeNull();
    expect(resolveDisplayedSheet(workbookB, state.selectedId, state.activeSheet)).toBe("Overview");
    html = renderPanel(datasets, state, true);
    expect(extractBadgeText(html, "ds-b")).toBe("Overview");
    expect(extractBadgeText(html, "ds-a")).toBe("Read_Me");
    expect(html).not.toContain("target_usd");

    state = applyDatasetLoaded(state, makeDetail(workbookB, "Overview", "summary_kpi", "42"));
    html = renderPanel(datasets, state);
    expect(extractBadgeText(html, "ds-b")).toBe("Overview");
    expect(extractBadgeText(html, "ds-a")).toBe("Read_Me");
    expect(html).toContain("summary_kpi");

    // 6. Return to Dataset A: initializes cleanly to its persisted default (Read_Me)
    state = beginDatasetSelection(state, "ds-a");
    expect(state.activeSheet).toBeNull();
    expect(resolveDisplayedSheet(workbookA, state.selectedId, state.activeSheet)).toBe("Read_Me");
    state = applyDatasetLoaded(state, makeDetail(workbookA, "Read_Me", "readme_note", "Welcome"));
    html = renderPanel(datasets, state);
    expect(extractBadgeText(html, "ds-a")).toBe("Read_Me");
    expect(html).toContain("readme_note");
    expect(extractBadgeText(html, "ds-b")).toBe("Overview");
  });

  it("restores previous worksheet on failed sheet load and clears activeSheet on delete", () => {
    const workbookA = makeSummary("ds-a", "business_workbook.xlsx", "Read_Me");
    let state = beginDatasetSelection(initialDatasetSelection, "ds-a");
    state = applyDatasetLoaded(
      state,
      makeDetail(workbookA, "Sales_Transactions", "revenue", "50140")
    );

    // Failed sheet switch restores Sales_Transactions badge and preview.
    state = beginDatasetSelection(state, "ds-a", "Broken_Sheet");
    state = applyDatasetLoadFailed(state, "ds-a", "Broken_Sheet");
    expect(state.activeSheet).toBe("Sales_Transactions");
    expect(state.preview?.columns).toEqual(["revenue"]);

    // Deleting the selected dataset clears activeSheet and preview state completely.
    state = clearDeletedDatasetSelection(state, "ds-a");
    expect(state).toEqual(initialDatasetSelection);
  });
});
