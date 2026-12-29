import { describe, expect, it, vi } from "vitest";

import { createPlatformApiClient } from "./platformApi";

describe("createPlatformApiClient", () => {
  it("supports cookie-session handoff listing without Bearer header", async () => {
    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ items: [], open_count: 0 }), { status: 200 })
    );
    const client = createPlatformApiClient({
      getAccessToken: () => null,
      isCookieSession: () => true,
      fetchImpl: fetchSpy as unknown as typeof fetch,
    });
    const res = await client.listHandoffs("open");
    expect(res.open_count).toBe(0);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/v1/handoffs?status=open");
    expect(init.credentials).toBe("include");
    expect(new Headers(init.headers).get("Authorization")).toBeNull();
  });
});
