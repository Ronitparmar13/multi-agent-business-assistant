import { describe, expect, it } from "vitest";

import {
  createInitialVisitedWorkspaces,
  getSessionScopeKey,
  markWorkspaceVisited,
  resolveAllowedWorkspace,
  shouldRenderWorkspacePane,
} from "./workspaceKeepAlive";

describe("workspaceKeepAlive", () => {
  it("keeps chat and visited specialist tabs mounted for admins", () => {
    let visited = createInitialVisitedWorkspaces("chat");
    expect(shouldRenderWorkspacePane("chat", "chat", visited, true)).toBe(true);
    expect(shouldRenderWorkspacePane("sales", "chat", visited, true)).toBe(false);
    expect(shouldRenderWorkspacePane("analytics", "chat", visited, true)).toBe(false);

    // Switch to Sales: Chat stays mounted (hidden), Sales mounts lazily.
    visited = markWorkspaceVisited(visited, "sales");
    expect(shouldRenderWorkspacePane("chat", "sales", visited, true)).toBe(true);
    expect(shouldRenderWorkspacePane("sales", "sales", visited, true)).toBe(true);
    expect(shouldRenderWorkspacePane("analytics", "sales", visited, true)).toBe(false);

    // Switch to Analytics: both Chat and Sales stay mounted (hidden).
    visited = markWorkspaceVisited(visited, "analytics");
    expect(shouldRenderWorkspacePane("chat", "analytics", visited, true)).toBe(true);
    expect(shouldRenderWorkspacePane("sales", "analytics", visited, true)).toBe(true);
    expect(shouldRenderWorkspacePane("analytics", "analytics", visited, true)).toBe(true);

    // Switch back to Chat: all previously visited tabs remain mounted.
    expect(shouldRenderWorkspacePane("chat", "chat", visited, true)).toBe(true);
    expect(shouldRenderWorkspacePane("sales", "chat", visited, true)).toBe(true);
    expect(shouldRenderWorkspacePane("analytics", "chat", visited, true)).toBe(true);
  });

  it("restricts end users strictly to chat (never mounts sales, analytics, or qa)", () => {
    let visited = createInitialVisitedWorkspaces("chat");
    visited = markWorkspaceVisited(visited, "sales");
    visited = markWorkspaceVisited(visited, "analytics");
    visited = markWorkspaceVisited(visited, "qa");

    expect(shouldRenderWorkspacePane("chat", "chat", visited, false)).toBe(true);
    expect(shouldRenderWorkspacePane("sales", "sales", visited, false)).toBe(false);
    expect(shouldRenderWorkspacePane("analytics", "analytics", visited, false)).toBe(false);
    expect(shouldRenderWorkspacePane("qa", "qa", visited, false)).toBe(false);
    expect(shouldRenderWorkspacePane("qa", "qa", visited, true)).toBe(true);

    expect(resolveAllowedWorkspace("sales", false)).toBe("chat");
    expect(resolveAllowedWorkspace("analytics", false)).toBe("chat");
    expect(resolveAllowedWorkspace("qa", false)).toBe("chat");
    expect(resolveAllowedWorkspace("analytics", true)).toBe("analytics");
    expect(resolveAllowedWorkspace("qa", true)).toBe("qa");
  });

  it("produces distinct scope keys across actors and workspaces so switching resets state", () => {
    const wsA = getSessionScopeKey({ actor_id: "user-1", workspace_id: "ws-a" });
    const wsB = getSessionScopeKey({ actor_id: "user-1", workspace_id: "ws-b" });
    const otherUser = getSessionScopeKey({ actor_id: "user-2", workspace_id: "ws-a" });

    expect(wsA).not.toBe(wsB);
    expect(wsA).not.toBe(otherUser);
    expect(wsB).not.toBe(otherUser);
  });

  it("returns the same Set instance when revisiting an already-visited tab", () => {
    const initial = createInitialVisitedWorkspaces("chat");
    const next = markWorkspaceVisited(initial, "chat");
    expect(next).toBe(initial);
  });
});
