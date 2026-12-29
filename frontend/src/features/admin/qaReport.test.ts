import { describe, expect, it } from "vitest";

import {
  buildQaReportCsv,
  buildQaReportJson,
  redactTokens,
  summarizeResults,
} from "./qaReport";

describe("qaReport helpers", () => {
  it("redacts JWT-like strings from exported reports", () => {
    const fakeJwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJhZG1pbiJ9.signaturepart123";
    expect(redactTokens(`token=${fakeJwt}`)).toBe("token=[REDACTED_JWT]");

    const json = buildQaReportJson([
      {
        id: "r1",
        startedAt: "2026-12-29T00:00:00Z",
        suite: "Security",
        passed: 1,
        failed: 0,
        skipped: 0,
        errors: 0,
        results: [
          {
            id: "c1",
            category: "security",
            name: "No token leak",
            status: "pass",
            duration_ms: 5,
            expected: "redacted",
            actual: fakeJwt,
            detail: "",
          },
        ],
      },
    ]);
    expect(json).not.toContain(fakeJwt);
    expect(json).toContain("[REDACTED_JWT]");
  });

  it("escapes CSV formula injection cells", () => {
    const csv = buildQaReportCsv([
      {
        id: "c1",
        category: "analytics",
        name: "=CMD('calc')",
        status: "skipped",
        duration_ms: 0,
        expected: "+SUM(1,2)",
        actual: "@evil",
        detail: "normal",
      },
    ]);
    expect(csv).toContain("\"'=CMD('calc')\"");
    expect(csv).toContain("\"'+SUM(1,2)\"");
    expect(csv).toContain("\"'@evil\"");
  });

  it("never counts skipped tests as passed", () => {
    const counts = summarizeResults([
      { id: "1", category: "a", name: "p", status: "pass", duration_ms: 1, expected: "", actual: "", detail: "" },
      { id: "2", category: "a", name: "s", status: "skipped", duration_ms: 0, expected: "", actual: "", detail: "" },
      { id: "3", category: "a", name: "f", status: "fail", duration_ms: 2, expected: "", actual: "", detail: "" },
      { id: "4", category: "a", name: "e", status: "error", duration_ms: 3, expected: "", actual: "", detail: "" },
    ]);
    expect(counts).toEqual({ passed: 1, failed: 1, skipped: 1, errors: 1 });
  });
});
