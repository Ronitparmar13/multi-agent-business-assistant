import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { WorkspaceMenubar } from "./WorkspaceMenubar";

describe("WorkspaceMenubar", () => {
  it("renders accessible tablist items with active state and count badges", () => {
    const html = renderToStaticMarkup(
      createElement(WorkspaceMenubar<"overview" | "datasets" | "ask" | "history">, {
        ariaLabel: "Analytics Agent sections",
        activeId: "datasets",
        onChange: () => undefined,
        items: [
          { id: "overview", label: "Overview" },
          { id: "datasets", label: "Upload & Dataset Overview", badge: 2, badgeTone: "accent" },
          { id: "ask", label: "Ask Your Dataset" },
          { id: "history", label: "Query History", badge: 5, badgeTone: "ok" },
        ],
      })
    );

    expect(html).toContain('role="tablist"');
    expect(html).toContain('aria-label="Analytics Agent sections"');
    expect(html).toContain('aria-selected="true"');
    expect(html).toContain("Upload &amp; Dataset Overview");
    expect(html).toContain("workspace-menubar__tab--active");
    expect(html).toContain("workspace-menubar__badge--accent");
    expect(html).toContain(">5<");
  });
});
