import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  BentoBarsVisual,
  BentoCurveVisual,
  BentoProgressVisual,
  MagicBento,
} from "./MagicBento";

describe("MagicBento", () => {
  it("renders light-mode grid items with per-card glow colors and accessible button roles", () => {
    const html = renderToStaticMarkup(
      createElement(MagicBento, {
        columns: 2,
        ariaLabel: "Sample bento",
        items: [
          {
            id: "a",
            label: "Analytics",
            title: "Live Requests",
            description: "Real DB counts",
            glowColor: "#0f766e",
            onClick: () => undefined,
          },
          {
            id: "b",
            label: "Sales",
            glowColor: "#1d4ed8",
            visual: createElement(BentoProgressVisual, {
              displayValue: "75%",
              note: "3 of 4",
              percent: 75,
              accentColor: "#0f766e",
            }),
          },
        ],
      })
    );

    expect(html).toContain('aria-label="Sample bento"');
    expect(html).toContain('role="button"');
    expect(html).toContain("--mb-glow-rgb:15, 118, 110");
    expect(html).toContain("--mb-glow-rgb:29, 78, 216");
    expect(html).toContain("75%");
    expect(html).toContain("width:75%");
  });

  it("renders real data curve and bar visuals without crashing under SSR", () => {
    const html = renderToStaticMarkup(
      createElement(MagicBento, {
        columns: 2,
        items: [
          {
            id: "curve",
            label: "Trend",
            visual: createElement(BentoCurveVisual, {
              values: [1, 4, 2, 7],
              labels: ["12-26", "12-27", "12-28", "12-29"],
              displayValue: "7",
              note: "7-day trend",
              accentColor: "#d97706",
            }),
          },
          {
            id: "bars",
            label: "Streams",
            visual: createElement(BentoBarsVisual, {
              items: [
                { label: "Sales", value: 2 },
                { label: "Analytics", value: 5 },
              ],
              displayValue: "7",
              note: "Active",
              accentColor: "#059669",
            }),
          },
        ],
      })
    );

    expect(html).toContain("magic-bento__chart");
    expect(html).toContain("magic-bento__bars-plot");
    expect(html).toContain('title="Analytics: 5"');
    expect(html).toContain("data-peak=\"\"");
  });
});
