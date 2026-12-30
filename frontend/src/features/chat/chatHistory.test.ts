import { describe, expect, it } from "vitest";

import {
  deriveThreadTitle,
  getThreadDotKind,
  removeThread,
  summarizeThreadMeta,
  upsertThread,
  type ChatEntry,
  type ChatThread,
} from "./chatHistory";

function makeEntry(overrides: Partial<ChatEntry>): ChatEntry {
  return {
    id: overrides.id ?? "e-1",
    role: overrides.role ?? "user",
    text: overrides.text ?? "Hello",
    timestamp: overrides.timestamp ?? "9:00 PM",
    ...overrides,
  };
}

describe("chatHistory helpers", () => {
  it("derives concise single-line session titles", () => {
    expect(deriveThreadTitle("   ")).toBe("New chat");
    expect(deriveThreadTitle("Return\n   policy?")).toBe("Return policy?");
    expect(
      deriveThreadTitle("Compare total revenue and profit by region across H1 2026")
    ).toBe("Compare total revenue and profit by reg…");
  });

  it("prefers the first non-greeting user message for the session title", () => {
    const greetingOnly = summarizeThreadMeta([
      makeEntry({ id: "u1", role: "user", text: "Hii" }),
    ]);
    expect(greetingOnly.title).toBe("Hii");

    const afterFollowup = summarizeThreadMeta([
      makeEntry({ id: "u1", role: "user", text: "Hii" }),
      makeEntry({ id: "a1", role: "assistant", text: "Welcome!" }),
      makeEntry({ id: "u2", role: "user", text: "do you have good laptops ?" }),
      makeEntry({
        id: "a2",
        role: "assistant",
        text: "Here are our best products...",
        result: {
          answer: "Here are our best products...",
          selected_agent: "sales",
          confidence: 0,
          citations: [],
          handoff_required: false,
          metadata: {},
        },
      }),
    ]);
    expect(afterFollowup.title).toBe("do you have good laptops ?");
    expect(afterFollowup.lastAgent).toBe("sales");
  });

  it("ignores empty sessions and orders active sessions newest-first", () => {
    const empty: ChatThread = {
      id: "empty",
      title: "New chat",
      updatedAt: 100,
      datasetId: "",
      entries: [],
      lastAgent: null,
      isGreeting: false,
      isGeneralChat: false,
      handoffRequired: false,
    };
    const t1: ChatThread = {
      id: "t1",
      title: "First",
      updatedAt: 10,
      datasetId: "",
      entries: [makeEntry({ id: "u1", text: "First" })],
      lastAgent: "support",
      isGreeting: false,
      isGeneralChat: false,
      handoffRequired: false,
    };
    const t2: ChatThread = {
      id: "t2",
      title: "Second",
      updatedAt: 20,
      datasetId: "ds-1",
      entries: [makeEntry({ id: "u2", text: "Second" })],
      lastAgent: "analytics",
      isGreeting: false,
      isGeneralChat: false,
      handoffRequired: false,
    };

    let list = upsertThread([], empty);
    expect(list).toHaveLength(0);

    list = upsertThread(list, t1);
    list = upsertThread(list, t2);
    expect(list.map((t) => t.id)).toEqual(["t2", "t1"]);

    list = upsertThread(list, { ...t1, updatedAt: 30 });
    expect(list.map((t) => t.id)).toEqual(["t1", "t2"]);

    expect(removeThread(list, "t1").map((t) => t.id)).toEqual(["t2"]);
  });

  it("maps session dot kinds accurately", () => {
    const base: ChatThread = {
      id: "s1",
      title: "Chat",
      updatedAt: 1,
      datasetId: "",
      entries: [],
      lastAgent: null,
      isGreeting: false,
      isGeneralChat: false,
      handoffRequired: false,
    };
    expect(getThreadDotKind({ ...base, isGreeting: true })).toBe("greeting");
    expect(getThreadDotKind({ ...base, isGeneralChat: true })).toBe("assistant");
    expect(getThreadDotKind({ ...base, handoffRequired: true })).toBe("handoff");
    expect(getThreadDotKind({ ...base, lastAgent: "sales" })).toBe("sales");
    expect(getThreadDotKind({ ...base, lastAgent: "analytics" })).toBe("analytics");
  });
});
