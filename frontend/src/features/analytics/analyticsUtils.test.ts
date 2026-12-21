import { describe, expect, it } from "vitest";

import type { DatasetProfile } from "../../types/analytics";
import {
  buildSuggestedQuestions,
  computeNiceTicks,
  formatBytes,
  formatScalar,
  validateUploadFile,
} from "./analyticsUtils";

describe("analyticsUtils", () => {
  it("formats bytes and scalars cleanly", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatScalar(null)).toBe("—");
    expect(formatScalar(true)).toBe("Yes");
    expect(formatScalar(1234)).toBe("1,234");
  });

  it("validates upload file extension, emptiness, and size", () => {
    expect(validateUploadFile(new File(["a,b\n1,2"], "sales.csv"))).toBeNull();
    expect(validateUploadFile(new File(["pk"], "report.xlsx"))).toBeNull();
    expect(validateUploadFile(new File(["x"], "bad.exe"))).toContain("Unsupported");
    expect(validateUploadFile(new File([], "empty.csv"))).toContain("empty");
  });

  it("derives suggested questions from actual dataset column schema", () => {
    const profile: DatasetProfile = {
      row_count: 10,
      column_count: 4,
      duplicate_row_count: 0,
      missing_cell_count: 0,
      missing_cell_pct: 0,
      total_cell_count: 40,
      numeric_columns: ["revenue", "ad_spend"],
      datetime_columns: ["order_date"],
      boolean_columns: [],
      categorical_columns: ["region"],
      text_columns: [],
      empty_columns: [],
      sheet_name: null,
      available_sheets: [],
      warnings: [],
      columns: [],
    };
    const qs = buildSuggestedQuestions(profile);
    expect(qs).toContain("Summarize the dataset");
    expect(qs.some((q) => q.includes("revenue") && q.includes("region"))).toBe(true);
    expect(qs.some((q) => q.includes("monthly revenue"))).toBe(true);
    expect(qs.some((q) => q.includes("ad spend"))).toBe(true);
  });

  it("computes nice axis ticks safely for constant and varied ranges", () => {
    expect(computeNiceTicks(0, 100, 4)).toEqual([0, 25, 50, 75, 100]);
    expect(computeNiceTicks(0, 0, 4)).toEqual([0, 1]);
  });
});
