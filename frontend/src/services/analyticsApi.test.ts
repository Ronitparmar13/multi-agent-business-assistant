import { describe, expect, it, vi } from "vitest";

import { AnalyticsApiError, createAnalyticsApiClient } from "./analyticsApi";

describe("createAnalyticsApiClient", () => {
  it("fails closed with 401 when bearer token is missing", async () => {
    const fetchImpl = vi.fn();
    const client = createAnalyticsApiClient({
      getAccessToken: () => null,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.listDatasets()).rejects.toMatchObject({
      name: "AnalyticsApiError",
      status: 401,
    });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("sends bearer token with omit credentials and never injects workspace_id", async () => {
    const fetchImpl = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          dataset_id: "ds-1",
          question: "Total revenue?",
          status: "success",
          summary: "Total revenue is 500.",
          clarification_question: null,
          plan: null,
          kpis: [],
          table: null,
          chart: null,
          metrics: {},
          provenance: {
            dataset_id: "ds-1",
            filename: "sales.csv",
            sheet_name: null,
            content_sha256: "abc",
            columns_used: ["revenue"],
            rows_analyzed: 5,
            rows_after_filter: 5,
            operation: "aggregate",
          },
          execution: {
            sandbox_mode: "subprocess",
            model_used: "mock",
            prompt_version: "analytics_planner_v1",
            latency_ms: 12,
            execution_ms: 5,
            cache_hit: false,
            result_row_count: 1,
            truncated: false,
            confidence: 0.9,
          },
          warnings: [],
          handoff_required: false,
          handoff_reason: null,
          created_at: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    });

    const client = createAnalyticsApiClient({
      baseUrl: "http://127.0.0.1:8000/",
      getAccessToken: () => "jwt-token-abc",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const res = await client.runQuery("ds-1", { question: "Total revenue?" });
    expect(res.status).toBe("success");

    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://127.0.0.1:8000/api/v1/analytics/datasets/ds-1/queries");
    expect(init.credentials).toBe("omit");
    expect((init.headers as Headers).get("Authorization")).toBe("Bearer jwt-token-abc");
    expect(JSON.parse(String(init.body))).not.toHaveProperty("workspace_id");
  });

  it("raises AnalyticsApiError with request id on 403", async () => {
    const fetchImpl = vi.fn(async () => {
      return new Response(JSON.stringify({ detail: "Forbidden." }), {
        status: 403,
        headers: { "Content-Type": "application/json", "X-Request-ID": "req-xyz" },
      });
    });
    const client = createAnalyticsApiClient({
      getAccessToken: () => "tok",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(client.deleteDataset("ds-1")).rejects.toEqual(
      new AnalyticsApiError("Forbidden.", 403, "req-xyz")
    );
  });

  it("downloads CSV export using Content-Disposition filename", async () => {
    const fetchImpl = vi.fn(async () => {
      return new Response("col,val\nA,10\n", {
        status: 200,
        headers: {
          "Content-Type": "text/csv",
          "Content-Disposition": 'attachment; filename="analytics_result_12345678.csv"',
        },
      });
    });
    const client = createAnalyticsApiClient({
      getAccessToken: () => "tok",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    const exported = await client.exportQueryCsv("ds-1", "12345678-abcd");
    expect(exported.filename).toBe("analytics_result_12345678.csv");
    expect(await exported.blob.text()).toBe("col,val\nA,10\n");
  });
});
