import type { QACheckResult, QARunRecord } from "../../types/adminQa";

const JWT_REDACTION_RE = /eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+/g;

export function redactTokens(input: string): string {
  return input.replace(JWT_REDACTION_RE, "[REDACTED_JWT]");
}

function escapeCsvCell(raw: string): string {
  const redacted = redactTokens(raw);
  // Neutralize CSV formula injection in spreadsheet tools.
  const safe = /^[=+\-@\t\r]/.test(redacted) ? `'${redacted}` : redacted;
  return `"${safe.replace(/"/g, '""')}"`;
}

export function buildQaReportJson(runs: QARunRecord[]): string {
  return redactTokens(
    JSON.stringify(
      {
        exportedAt: new Date().toISOString(),
        totalRuns: runs.length,
        runs,
      },
      null,
      2
    )
  );
}

export function buildQaReportCsv(results: QACheckResult[]): string {
  const header = [
    "id",
    "category",
    "name",
    "status",
    "duration_ms",
    "expected",
    "actual",
    "detail",
    "request_id",
  ].join(",");
  const rows = results.map((item) =>
    [
      item.id,
      item.category,
      item.name,
      item.status,
      String(item.duration_ms),
      item.expected,
      item.actual,
      item.detail,
      item.request_id ?? "",
    ]
      .map(escapeCsvCell)
      .join(",")
  );
  return [header, ...rows].join("\n");
}

export function summarizeResults(results: QACheckResult[]) {
  return {
    passed: results.filter((r) => r.status === "pass").length,
    failed: results.filter((r) => r.status === "fail").length,
    skipped: results.filter((r) => r.status === "skipped").length,
    errors: results.filter((r) => r.status === "error").length,
  };
}

export function triggerTextDownload(filename: string, content: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
