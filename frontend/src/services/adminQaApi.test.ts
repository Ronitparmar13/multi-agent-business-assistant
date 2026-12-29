import { describe, expect, it, vi } from "vitest";

import { AdminQaApiError, createAdminQaApiClient } from "./adminQaApi";

describe("createAdminQaApiClient", () => {
  it("requests live status with optional LLM probe flag", async () => {
    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          checked_at: "2026-12-29T00:00:00Z",
          overall_status: "operational",
          components: [],
          principal: {
            actor_id: "admin-1",
            workspace_id: "ws-1",
            roles: ["admin"],
            is_admin: true,
            issuer: "https://idp.test",
            audience: ["maba"],
            expires_at: "2027-01-01T00:00:00Z",
            capabilities: {},
          },
          smtp_is_local_sandbox: true,
          llm_probe_executed: true,
        }),
        { status: 200 }
      )
    );
    const client = createAdminQaApiClient({
      getAccessToken: () => "admin-jwt",
      fetchImpl: fetchSpy as unknown as typeof fetch,
    });

    const status = await client.getStatus(true);
    expect(status.llm_probe_executed).toBe(true);
    expect(fetchSpy.mock.calls[0][0]).toBe("/api/v1/admin/qa/status?probe_llm=true");
  });

  it("rejects non-admin 403 cleanly", async () => {
    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "Admin role is required." }), { status: 403 })
    );
    const client = createAdminQaApiClient({
      getAccessToken: () => "viewer-jwt",
      fetchImpl: fetchSpy as unknown as typeof fetch,
    });
    await expect(client.runSecurityChecks()).rejects.toBeInstanceOf(AdminQaApiError);
  });

  it("runs unauthenticated probe without Authorization header", async () => {
    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(null, { status: 401, headers: { "X-Request-ID": "r-unauth" } })
    );
    const client = createAdminQaApiClient({
      getAccessToken: () => "ignored-for-probe",
      fetchImpl: fetchSpy as unknown as typeof fetch,
    });
    const probe = await client.probeUnauthenticatedChat();
    expect(probe.status).toBe(401);
    expect(probe.requestId).toBe("r-unauth");
    expect(new Headers(fetchSpy.mock.calls[0][1].headers).get("Authorization")).toBeNull();
  });
});
