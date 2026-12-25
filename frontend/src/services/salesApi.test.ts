import { describe, expect, it, vi } from "vitest";

import { createSalesApiClient, SalesApiError } from "./salesApi";

describe("createSalesApiClient", () => {
  it("fails closed with 401 when bearer token is missing", async () => {
    const fetchImpl = vi.fn();
    const client = createSalesApiClient({
      getAccessToken: () => null,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.getPrincipal()).rejects.toMatchObject({
      name: "SalesApiError",
      status: 401,
    });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("sends Authorization header and omits cookies without injecting workspace_id", async () => {
    const fetchImpl = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          outcome: "persisted",
          extraction_status: "success",
          reason: null,
          errors: [],
          lead: null,
        }),
        { status: 201, headers: { "Content-Type": "application/json" } }
      );
    });

    const client = createSalesApiClient({
      baseUrl: "http://127.0.0.1:8000/",
      getAccessToken: () => "header.payload.signature",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await client.createLead({ query: "Hi, I am Asha from Acme.", source: "web_chat" });
    expect(fetchImpl).toHaveBeenCalledTimes(1);

    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://127.0.0.1:8000/api/v1/sales/leads");
    expect(init.credentials).toBe("omit");
    const headers = init.headers as Headers;
    expect(headers.get("Authorization")).toBe("Bearer header.payload.signature");

    const parsedBody = JSON.parse(String(init.body));
    expect(parsedBody).not.toHaveProperty("workspace_id");
    expect(parsedBody).not.toHaveProperty("trusted");
    expect(parsedBody).not.toHaveProperty("roles");
  });

  it("returns structured 422 rejection payload on rejected lead extraction", async () => {
    const fetchImpl = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          outcome: "rejected",
          extraction_status: "failed",
          reason: "extraction_failed",
          errors: ["Malformed JSON"],
          lead: null,
        }),
        { status: 422, headers: { "Content-Type": "application/json" } }
      );
    });

    const client = createSalesApiClient({
      getAccessToken: () => "tok",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const result = await client.createLead({ query: "not a lead" });
    expect(result.outcome).toBe("rejected");
    expect(result.reason).toBe("extraction_failed");
  });

  it("throws SalesApiError with request id on 403 unauthorized role", async () => {
    const fetchImpl = vi.fn(async () => {
      return new Response(
        JSON.stringify({ detail: "You do not have permission." }),
        {
          status: 403,
          headers: {
            "Content-Type": "application/json",
            "X-Request-ID": "req-abc",
          },
        }
      );
    });

    const client = createSalesApiClient({
      getAccessToken: () => "tok",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.approveDraft("d-1")).rejects.toEqual(
      new SalesApiError("You do not have permission.", 403, "req-abc")
    );
  });

  it("patches only edited lead fields including interest without auth overrides", async () => {
    const fetchImpl = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          id: "lead-1",
          workspace_id: "ws-1",
          contact_name: "Alex Morgan",
          contact_email: "alex@example.com",
          contact_phone: null,
          company: "Northstar Logistics",
          interest: "shipment tracking automation",
          budget: null,
          timeline: null,
          status: "new",
          source: null,
          idempotency_key: null,
          version: 2,
          completeness_score: 55,
          completeness_rubric_version: "lead_data_completeness_v1",
          completeness_breakdown: null,
          qualification_score: 50,
          qualification_rubric_version: "lead_qualification_v1",
          qualification_breakdown: null,
          qualification_notes: [],
          scoring_disclaimer: "Not a conversion probability.",
          created_at: null,
          updated_at: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    });

    const client = createSalesApiClient({
      getAccessToken: () => "tok",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const updated = await client.updateLead("lead-1", {
      company: "Northstar Logistics",
      interest: "shipment tracking automation",
    });

    expect(updated.qualification_score).toBe(50);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/sales/leads/lead-1");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(String(init.body))).toEqual({
      company: "Northstar Logistics",
      interest: "shipment tracking automation",
    });
  });
});
