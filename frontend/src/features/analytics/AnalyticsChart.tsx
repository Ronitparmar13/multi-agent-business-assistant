import { useMemo, useRef, useState } from "react";

import type { ChartSpec } from "../../types/analytics";
import { computeNiceTicks, formatScalar, formatShortLabel } from "./analyticsUtils";

interface AnalyticsChartProps {
  spec: ChartSpec;
}

const PALETTE = [
  "#0f766e",
  "#1d4ed8",
  "#0e7490",
  "#b45309",
  "#047857",
  "#be123c",
  "#0284c7",
  "#4d7c0f",
  "#a16207",
  "#334155",
  "#9a3412",
  "#52525b",
];

const SVG_W = 680;
const SVG_H = 310;
const PAD = { top: 24, right: 24, bottom: 62, left: 66 };
const PLOT_W = SVG_W - PAD.left - PAD.right;
const PLOT_H = SVG_H - PAD.top - PAD.bottom;

export function AnalyticsChart({ spec }: AnalyticsChartProps) {
  const [hovered, setHovered] = useState<{ label: string; value: string; extra?: string } | null>(
    null
  );
  const [copied, setCopied] = useState(false);
  const svgRef = useRef<SVGSVGElement | null>(null);

  const trace = spec.traces[0];

  const barData = useMemo(() => {
    if (!trace || (spec.chart_type !== "bar" && spec.chart_type !== "histogram")) return [];
    return trace.x.map((x, idx) => ({
      label: formatScalar(x),
      value: typeof trace.y[idx] === "number" ? (trace.y[idx] as number) : 0,
    }));
  }, [spec.chart_type, trace]);

  const lineData = useMemo(() => {
    if (!trace || spec.chart_type !== "line") return [];
    return trace.x.map((x, idx) => ({
      label: formatScalar(x),
      value: typeof trace.y[idx] === "number" ? (trace.y[idx] as number) : 0,
    }));
  }, [spec.chart_type, trace]);

  const scatterData = useMemo(() => {
    if (!trace || spec.chart_type !== "scatter") return [];
    const pts: { x: number; y: number; xLabel: string }[] = [];
    for (let i = 0; i < trace.x.length; i += 1) {
      const xv = trace.x[i];
      const yv = trace.y[i];
      const xn = typeof xv === "number" ? xv : Number(xv);
      if (Number.isFinite(xn) && typeof yv === "number" && Number.isFinite(yv)) {
        pts.push({ x: xn, y: yv, xLabel: formatScalar(xv) });
      }
    }
    return pts;
  }, [spec.chart_type, trace]);

  const pieSlices = useMemo(() => {
    if (!trace || spec.chart_type !== "pie") return [];
    const total = trace.values.reduce((acc, v) => acc + Math.max(0, v), 0);
    if (total <= 0) return [];
    let angle = -Math.PI / 2;
    return trace.labels.map((label, idx) => {
      const value = Math.max(0, trace.values[idx] ?? 0);
      const frac = value / total;
      const start = angle;
      angle += frac * Math.PI * 2;
      const end = angle;
      const r = 104;
      const cx = 175;
      const cy = 148;
      const x1 = cx + r * Math.cos(start);
      const y1 = cy + r * Math.sin(start);
      const x2 = cx + r * Math.cos(end);
      const y2 = cy + r * Math.sin(end);
      const largeArc = frac > 0.5 ? 1 : 0;
      const d =
        frac >= 0.9999
          ? `M ${cx} ${cy - r} A ${r} ${r} 0 1 1 ${cx - 0.01} ${cy - r} Z`
          : `M ${cx} ${cy} L ${x1} ${y1} A ${r} ${r} 0 ${largeArc} 1 ${x2} ${y2} Z`;
      return {
        label,
        value,
        pct: frac * 100,
        d,
        color: PALETTE[idx % PALETTE.length],
      };
    });
  }, [spec.chart_type, trace]);

  function handleDownloadSvg() {
    if (!svgRef.current) return;
    const serializer = new XMLSerializer();
    const content = serializer.serializeToString(svgRef.current);
    const blob = new Blob([content], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${spec.chart_type}_chart.svg`;
    link.click();
    URL.revokeObjectURL(url);
  }

  async function handleCopyPlotlyJson() {
    try {
      await navigator.clipboard.writeText(
        JSON.stringify({ data: spec.traces, layout: spec.layout }, null, 2)
      );
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  }

  if (!trace) {
    return (
      <div className="empty-state">
        No chartable data points were returned for this query.
      </div>
    );
  }

  function renderBody() {
    if (spec.chart_type === "bar" || spec.chart_type === "histogram") {
      if (barData.length === 0) return null;
      const minVal = Math.min(0, ...barData.map((d) => d.value));
      const maxVal = Math.max(0, ...barData.map((d) => d.value));
      const range = maxVal - minVal || 1;
      const zeroY = PAD.top + PLOT_H - ((0 - minVal) / range) * PLOT_H;
      const ticks = computeNiceTicks(minVal, maxVal, 4);
      const stepW = PLOT_W / barData.length;
      const barW = Math.max(4, Math.min(44, stepW * (spec.chart_type === "histogram" ? 0.9 : 0.68)));
      const labelStride = Math.max(1, Math.ceil(barData.length / 10));

      return (
        <>
          <defs>
            <linearGradient id="barOceanGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#14b8a6" />
              <stop offset="100%" stopColor="#0f766e" />
            </linearGradient>
            <linearGradient id="barOceanHover" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#0e7490" />
              <stop offset="100%" stopColor="#115e59" />
            </linearGradient>
          </defs>
          {ticks.map((t, idx) => {
            const y = PAD.top + PLOT_H - ((t - minVal) / range) * PLOT_H;
            return (
              <g key={idx}>
                <line x1={PAD.left} x2={SVG_W - PAD.right} y1={y} y2={y} className="chart-grid" />
                <text x={PAD.left - 8} y={y + 4} textAnchor="end" className="chart-tick">
                  {formatScalar(Number(t.toFixed(2)))}
                </text>
              </g>
            );
          })}
          {barData.map((d, idx) => {
            const valY = PAD.top + PLOT_H - ((d.value - minVal) / range) * PLOT_H;
            const y = Math.min(valY, zeroY);
            const h = Math.max(2, Math.abs(zeroY - valY));
            const x = PAD.left + idx * stepW + (stepW - barW) / 2;
            const isActive = hovered?.label === d.label;
            return (
              <g key={`${d.label}-${idx}`} opacity={hovered && !isActive ? 0.55 : 1}>
                <rect
                  x={x}
                  y={y}
                  width={barW}
                  height={h}
                  rx={spec.chart_type === "histogram" ? 2 : 5}
                  fill={isActive ? "url(#barOceanHover)" : "url(#barOceanGrad)"}
                  className="ops-bar"
                  tabIndex={0}
                  role="img"
                  aria-label={`${d.label}: ${formatScalar(d.value)}`}
                  onMouseEnter={() =>
                    setHovered({ label: d.label, value: formatScalar(d.value) })
                  }
                  onMouseLeave={() => setHovered(null)}
                  onFocus={() => setHovered({ label: d.label, value: formatScalar(d.value) })}
                  onBlur={() => setHovered(null)}
                />
                {barData.length <= 12 && (
                  <text
                    x={x + barW / 2}
                    y={Math.max(PAD.top + 10, y - 5)}
                    textAnchor="middle"
                    fontSize="9.5"
                    fontWeight="600"
                    fill="#115e59"
                  >
                    {formatShortLabel(formatScalar(d.value), 10)}
                  </text>
                )}
                {idx % labelStride === 0 && (
                  <text
                    x={x + barW / 2}
                    y={SVG_H - PAD.bottom + 18}
                    textAnchor="middle"
                    className="chart-tick"
                  >
                    {formatShortLabel(d.label, 12)}
                  </text>
                )}
              </g>
            );
          })}
          {spec.x_label && (
            <text x={PAD.left + PLOT_W / 2} y={SVG_H - 12} textAnchor="middle" className="chart-axis-title">
              {spec.x_label}
            </text>
          )}
          {spec.y_label && (
            <text
              x={16}
              y={PAD.top + PLOT_H / 2}
              textAnchor="middle"
              className="chart-axis-title"
              transform={`rotate(-90 16 ${PAD.top + PLOT_H / 2})`}
            >
              {spec.y_label}
            </text>
          )}
        </>
      );
    }

    if (spec.chart_type === "line") {
      if (lineData.length === 0) return null;
      const minVal = Math.min(...lineData.map((d) => d.value));
      const maxVal = Math.max(...lineData.map((d) => d.value));
      const paddedMin = minVal === maxVal ? minVal - 1 : minVal;
      const paddedMax = minVal === maxVal ? maxVal + 1 : maxVal;
      const range = paddedMax - paddedMin || 1;
      const ticks = computeNiceTicks(paddedMin, paddedMax, 4);
      const pts = lineData.map((d, idx) => ({
        ...d,
        cx:
          lineData.length === 1
            ? PAD.left + PLOT_W / 2
            : PAD.left + (idx / (lineData.length - 1)) * PLOT_W,
        cy: PAD.top + PLOT_H - ((d.value - paddedMin) / range) * PLOT_H,
      }));
      const polyline = pts.map((p) => `${p.cx},${p.cy}`).join(" ");
      const baselineY = PAD.top + PLOT_H;
      const areaPath =
        pts.length > 0
          ? `M ${pts[0].cx} ${baselineY} ` +
            pts.map((p) => `L ${p.cx} ${p.cy}`).join(" ") +
            ` L ${pts[pts.length - 1].cx} ${baselineY} Z`
          : "";
      const labelStride = Math.max(1, Math.ceil(lineData.length / 8));

      return (
        <>
          <defs>
            <linearGradient id="lineAreaOcean" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#14b8a6" stopOpacity="0.28" />
              <stop offset="100%" stopColor="#14b8a6" stopOpacity="0.02" />
            </linearGradient>
          </defs>
          {ticks.map((t, idx) => {
            const y = PAD.top + PLOT_H - ((t - paddedMin) / range) * PLOT_H;
            return (
              <g key={idx}>
                <line x1={PAD.left} x2={SVG_W - PAD.right} y1={y} y2={y} className="chart-grid" />
                <text x={PAD.left - 8} y={y + 4} textAnchor="end" className="chart-tick">
                  {formatScalar(Number(t.toFixed(2)))}
                </text>
              </g>
            );
          })}
          {areaPath && <path d={areaPath} fill="url(#lineAreaOcean)" />}
          <polyline fill="none" stroke="#0f766e" strokeWidth={2.75} strokeLinejoin="round" points={polyline} />
          {pts.map((p, idx) => {
            const isActive = hovered?.label === p.label;
            return (
            <g key={`${p.label}-${idx}`}>
              {isActive && (
                <line
                  x1={p.cx}
                  x2={p.cx}
                  y1={PAD.top}
                  y2={baselineY}
                  stroke="#0f766e"
                  strokeOpacity="0.3"
                  strokeDasharray="4 4"
                />
              )}
              <circle
                cx={p.cx}
                cy={p.cy}
                r={isActive ? 7 : 4.5}
                fill={isActive ? "#0f766e" : "#ffffff"}
                stroke={isActive ? "#99f6e4" : "#0f766e"}
                strokeWidth={isActive ? 3 : 2.2}
                className="ops-bar"
                tabIndex={0}
                role="img"
                aria-label={`${p.label}: ${formatScalar(p.value)}`}
                onMouseEnter={() => setHovered({ label: p.label, value: formatScalar(p.value) })}
                onMouseLeave={() => setHovered(null)}
                onFocus={() => setHovered({ label: p.label, value: formatScalar(p.value) })}
                onBlur={() => setHovered(null)}
              />
              {idx % labelStride === 0 && (
                <text x={p.cx} y={SVG_H - PAD.bottom + 18} textAnchor="middle" className="chart-tick">
                  {formatShortLabel(p.label, 12)}
                </text>
              )}
            </g>
            );
          })}
          {spec.x_label && (
            <text x={PAD.left + PLOT_W / 2} y={SVG_H - 12} textAnchor="middle" className="chart-axis-title">
              {spec.x_label}
            </text>
          )}
          {spec.y_label && (
            <text
              x={16}
              y={PAD.top + PLOT_H / 2}
              textAnchor="middle"
              className="chart-axis-title"
              transform={`rotate(-90 16 ${PAD.top + PLOT_H / 2})`}
            >
              {spec.y_label}
            </text>
          )}
        </>
      );
    }

    if (spec.chart_type === "scatter") {
      if (scatterData.length === 0) return null;
      const minX = Math.min(...scatterData.map((p) => p.x));
      const maxX = Math.max(...scatterData.map((p) => p.x));
      const minY = Math.min(...scatterData.map((p) => p.y));
      const maxY = Math.max(...scatterData.map((p) => p.y));
      const rangeX = maxX - minX || 1;
      const rangeY = maxY - minY || 1;
      const yTicks = computeNiceTicks(minY, maxY, 4);
      const xTicks = computeNiceTicks(minX, maxX, 4);

      return (
        <>
          {yTicks.map((t, idx) => {
            const y = PAD.top + PLOT_H - ((t - minY) / rangeY) * PLOT_H;
            return (
              <g key={`y-${idx}`}>
                <line x1={PAD.left} x2={SVG_W - PAD.right} y1={y} y2={y} className="chart-grid" />
                <text x={PAD.left - 8} y={y + 4} textAnchor="end" className="chart-tick">
                  {formatScalar(Number(t.toFixed(1)))}
                </text>
              </g>
            );
          })}
          {xTicks.map((t, idx) => {
            const x = PAD.left + ((t - minX) / rangeX) * PLOT_W;
            return (
              <text key={`x-${idx}`} x={x} y={SVG_H - PAD.bottom + 18} textAnchor="middle" className="chart-tick">
                {formatScalar(Number(t.toFixed(1)))}
              </text>
            );
          })}
          {scatterData.map((p, idx) => {
            const cx = PAD.left + ((p.x - minX) / rangeX) * PLOT_W;
            const cy = PAD.top + PLOT_H - ((p.y - minY) / rangeY) * PLOT_H;
            return (
              <circle
                key={idx}
                cx={cx}
                cy={cy}
                r={5}
                fill="#1d4e89"
                fillOpacity={0.78}
                tabIndex={0}
                role="img"
                aria-label={`(${formatScalar(p.x)}, ${formatScalar(p.y)})`}
                onMouseEnter={() =>
                  setHovered({ label: `${spec.x_label ?? "x"}: ${p.xLabel}`, value: `${spec.y_label ?? "y"}: ${formatScalar(p.y)}` })
                }
                onMouseLeave={() => setHovered(null)}
                onFocus={() =>
                  setHovered({ label: `${spec.x_label ?? "x"}: ${p.xLabel}`, value: `${spec.y_label ?? "y"}: ${formatScalar(p.y)}` })
                }
                onBlur={() => setHovered(null)}
              />
            );
          })}
          {spec.x_label && (
            <text x={PAD.left + PLOT_W / 2} y={SVG_H - 12} textAnchor="middle" className="chart-axis-title">
              {spec.x_label}
            </text>
          )}
          {spec.y_label && (
            <text
              x={16}
              y={PAD.top + PLOT_H / 2}
              textAnchor="middle"
              className="chart-axis-title"
              transform={`rotate(-90 16 ${PAD.top + PLOT_H / 2})`}
            >
              {spec.y_label}
            </text>
          )}
        </>
      );
    }

    if (spec.chart_type === "pie") {
      if (pieSlices.length === 0) return null;
      return (
        <>
          {pieSlices.map((slice) => (
            <path
              key={slice.label}
              d={slice.d}
              fill={slice.color}
              stroke="#ffffff"
              strokeWidth={1.5}
              tabIndex={0}
              role="img"
              aria-label={`${slice.label}: ${formatScalar(slice.value)} (${slice.pct.toFixed(1)}%)`}
              onMouseEnter={() =>
                setHovered({
                  label: slice.label,
                  value: formatScalar(slice.value),
                  extra: `${slice.pct.toFixed(1)}%`,
                })
              }
              onMouseLeave={() => setHovered(null)}
              onFocus={() =>
                setHovered({
                  label: slice.label,
                  value: formatScalar(slice.value),
                  extra: `${slice.pct.toFixed(1)}%`,
                })
              }
              onBlur={() => setHovered(null)}
            />
          ))}
          <g transform="translate(325, 36)">
            {pieSlices.map((slice, idx) => (
              <g key={slice.label} transform={`translate(0, ${idx * 22})`}>
                <rect width={12} height={12} rx={3} fill={slice.color} y={-9} />
                <text x={20} y={1} className="chart-tick">
                  {formatShortLabel(slice.label, 22)} — {slice.pct.toFixed(1)}%
                </text>
              </g>
            ))}
          </g>
        </>
      );
    }

    return null;
  }

  return (
    <div className="chart-card">
      <div className="chart-header">
        <div>
          <h4>{spec.title}</h4>
          <p className="muted" style={{ margin: 0, fontSize: "0.8rem" }}>
            {spec.chart_type.toUpperCase()} · {spec.point_count} data point(s)
            {spec.truncated ? " (truncated)" : ""} · Plotly-compatible spec
          </p>
        </div>
        <div className="chart-actions">
          <button type="button" className="btn-outline btn-sm" onClick={handleDownloadSvg}>
            Download SVG
          </button>
          <button type="button" className="btn-outline btn-sm" onClick={handleCopyPlotlyJson}>
            {copied ? "Copied JSON" : "Copy Plotly JSON"}
          </button>
        </div>
      </div>

      <div className="chart-tooltip-bar" aria-live="polite">
        {hovered ? (
          <span>
            <strong>{hovered.label}</strong>: {hovered.value}
            {hovered.extra ? ` (${hovered.extra})` : ""}
          </span>
        ) : (
          <span className="muted">Hover or focus any data point to inspect exact values.</span>
        )}
      </div>

      <svg
        ref={svgRef}
        viewBox={`0 0 ${SVG_W} ${SVG_H}`}
        className="analytics-svg"
        role="img"
        aria-label={spec.title}
      >
        {renderBody()}
      </svg>
    </div>
  );
}
