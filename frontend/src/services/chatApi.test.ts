import { describe, expect, it, vi } from "vitest";

import { ChatApiError, createChatApiClient } from "./chatApi";

describe("createChatApiClient", () => {
  it("fails closed when access token is missing", async () => {
    const fetchSpy = vi.fn();
    const client = createChatApiClient({
      getAccessToken: () => null,
      fetchImpl: fetchSpy as unknown as typeof fetch,
    });
    await expect(client.sendMessage({ query: "Hello" })).rejects.toThrow(ChatApiError);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("sends Bearer header and returns AgentResult with requestId", async () => {
    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          answer: "Returns accepted within 7 days.",
          selected_agent: "support",
          confidence: 0,
          citations: [{ source: "policy.pdf", page: 1 }],
          handoff_required: false,
          metadata: { routing: { selected_agent: "support", confidence: 0.94, handoff_required: false } },
        }),
        { status: 200, headers: { "X-Request-ID": "req-abc-123" } }
      )
    );
    const client = createChatApiClient({
      baseUrl: "http://example.test/",
      getAccessToken: () => "tok-123",
      fetchImpl: fetchSpy as unknown as typeof fetch,
    });

    const out = await client.sendMessage({ query: "Return policy?" });
    expect(out.requestId).toBe("req-abc-123");
    expect(out.result.selected_agent).toBe("support");
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("http://example.test/api/v1/chat/messages");
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer tok-123");
  });

  it("propagates status and detail on HTTP error", async () => {
    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "Unauthorized" }), {
        status: 401,
        headers: { "X-Request-ID": "req-401" },
      })
    );
    const client = createChatApiClient({
      getAccessToken: () => "bad",
      fetchImpl: fetchSpy as unknown as typeof fetch,
    });
    await expect(client.sendMessage({ query: "Hi" })).rejects.toMatchObject({
      status: 401,
      requestId: "req-401",
    });
  });
});
