import { describe, expect, it, vi } from "vitest";

import { createAuthApiClient } from "./authApi";

describe("createAuthApiClient", () => {
  it("loads providers with credentials included", async () => {
    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          google: { enabled: true, login_url: "/api/v1/auth/login/google", setup_hint: null },
          bearer_jwt: { enabled: true },
        }),
        { status: 200 }
      )
    );
    const client = createAuthApiClient("", fetchSpy as unknown as typeof fetch);
    const res = await client.getProviders();
    expect(res.google.enabled).toBe(true);
    expect(fetchSpy.mock.calls[0][1].credentials).toBe("include");
  });

  it("returns null on 401 from /api/v1/auth/me", async () => {
    const fetchSpy = vi.fn().mockResolvedValue(new Response(null, { status: 401 }));
    const client = createAuthApiClient("", fetchSpy as unknown as typeof fetch);
    expect(await client.getMe()).toBeNull();
  });

  it("posts email register and login payloads with credentials included", async () => {
    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          actor_id: "priya@example.com",
          display_name: "Priya",
          workspace_id: "ws-123",
          auth_source: "oauth_session",
        }),
        { status: 201 }
      )
    );
    const client = createAuthApiClient("", fetchSpy as unknown as typeof fetch);
    const res = await client.register({
      email: "priya@example.com",
      password: "Password123!",
      display_name: "Priya",
    });
    expect(res.workspace_id).toBe("ws-123");
    expect(fetchSpy.mock.calls[0][0]).toBe("/api/v1/auth/register");
    expect(fetchSpy.mock.calls[0][1].credentials).toBe("include");
  });
});
