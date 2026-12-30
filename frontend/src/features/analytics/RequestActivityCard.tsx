import { useState } from "react";

import {
  BentoBarsVisual,
  BentoCurveVisual,
  BentoProgressVisual,
  MagicBento,
  type MagicBentoItem,
} from "../../components/MagicBento";
import type { OperationsMetricsResponse } from "../../types/analytics";

interface RequestActivityCardProps {
  metrics: OperationsMetricsResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}

interface HoveredBarInfo {
  title: string;
  live: number;
  completed: number;
}

export function RequestActivityCard({
  metrics,
  loading,
  error,
  onRefresh,
}: RequestActivityCardProps) {
  const [showLive, setShowLive] = useState(true);
  const [showCompleted, setShowCompleted] = useState(true);
  const [hovered, setHovered] = useState<HoveredBarInfo | null>(null);

  const streams = metrics?.streams ?? [];
  const daily = metrics?.daily ?? [];

  const maxStreamVal = Math.max(
    1,
    ...streams.flatMap((s) => [
      showLive ? s.live : 0,
      showCompleted ? s.completed : 0,
    ])
  );
  const maxDailyVal = Math.max(
    1,
    ...daily.flatMap((d) => [
      showLive ? d.live : 0,
      showCompleted ? d.completed : 0,
    ])
  );

  function renderHoverInfo() {
    if (!hovered) {
      return (
        <span className="muted" style={{ fontSize: "0.82rem" }}>
          Hover or focus any bar to inspect exact counts and completion rate. Click legend chips to filter.
        </span>
      );
    }
    const total = hovered.live + hovered.completed;
    const pct = total > 0 ? Math.round((hovered.completed / total) * 100) : 0;
    return (
      <div className="chart-tooltip-pill" aria-live="polite">
        <strong>{hovered.title}</strong>
        <span>
          <strong style={{ color: "var(--warn)" }}>{hovered.live}</strong> live
        </span>
        <span>
          <strong style={{ color: "var(--ok)" }}>{hovered.completed}</strong> completed
        </span>
        <span className="muted">{pct}% done</span>
      </div>
    );
  }

  const dayLabels = daily.map((d) => d.date.slice(5));
  const liveSeries = daily.map((d) => d.live);
  const doneSeries = daily.map((d) => d.completed);
  const streamBars = streams.map((s) => ({ label: s.label, value: s.live + s.completed }));

  const kpiItems: MagicBentoItem[] = [
    {
      id: "ops-live",
      label: "Live Requests",
      glowColor: "#d97706",
      visual: (
        <BentoCurveVisual
          values={liveSeries}
          labels={dayLabels}
          displayValue={metrics ? String(metrics.live_requests) : "—"}
          note={metrics ? "7-day trend" : "Loading"}
          valueColor="var(--warn)"
          accentColor="#d97706"
          height={44}
        />
      ),
    },
    {
      id: "ops-completed",
      label: "Completed Requests",
      glowColor: "#059669",
      visual: (
        <BentoCurveVisual
          values={doneSeries}
          labels={dayLabels}
          displayValue={metrics ? String(metrics.completed_requests) : "—"}
          note={metrics ? "7-day trend" : "Loading"}
          valueColor="var(--ok)"
          accentColor="#059669"
          height={44}
        />
      ),
    },
    {
      id: "ops-rate",
      label: "Completion Rate",
      glowColor: "#0f766e",
      visual: (
        <BentoProgressVisual
          displayValue={metrics ? `${metrics.completion_rate_pct}%` : "—"}
          note={
            metrics
              ? `${metrics.completed_requests} of ${metrics.live_requests + metrics.completed_requests}`
              : "Loading"
          }
          percent={metrics ? metrics.completion_rate_pct : 0}
          valueColor="var(--accent)"
          accentColor="#0f766e"
        />
      ),
    },
    {
      id: "ops-callbacks",
      label: "Pending Call / Email",
      glowColor: "#1d4ed8",
      visual: (
        <BentoBarsVisual
          items={streamBars}
          displayValue={metrics ? String(metrics.pending_sales_callbacks) : "—"}
          note={metrics ? "Active streams" : "Loading"}
          valueColor="var(--sales)"
          accentColor="#1d4ed8"
          height={44}
        />
      ),
    },
  ];

  const chartItems: MagicBentoItem[] = metrics
    ? [
        {
          id: "ops-chart-streams",
          glowColor: "#0f766e",
          content: (
            <figure className="ops-chart-box" style={{ border: "none", padding: 0, background: "transparent" }}>
              <figcaption className="ops-chart-title">By Workflow Stream</figcaption>
              <svg
                viewBox="0 0 380 185"
                className="ops-svg"
                role="img"
                aria-label="Interactive grouped bar chart comparing live and completed requests by workflow stream"
              >
                <defs>
                  <linearGradient id="opsLiveGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#fbbf24" />
                    <stop offset="100%" stopColor="#d97706" />
                  </linearGradient>
                  <linearGradient id="opsDoneGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#34d399" />
                    <stop offset="100%" stopColor="#059669" />
                  </linearGradient>
                </defs>

                {[0, 0.5, 1].map((tick) => {
                  const y = 140 - tick * 108;
                  const val = Math.round(tick * maxStreamVal);
                  return (
                    <g key={tick}>
                      <line
                        x1="36"
                        y1={y}
                        x2="364"
                        y2={y}
                        stroke={tick === 0 ? "#cbd5e1" : "#e2e8f0"}
                        strokeDasharray={tick === 0 ? undefined : "3 3"}
                      />
                      <text x="30" y={y + 4} textAnchor="end" fontSize="10" fill="#64748b">
                        {val}
                      </text>
                    </g>
                  );
                })}

                {streams.map((stream, idx) => {
                  const groupWidth = 104;
                  const baseX = 56 + idx * groupWidth;
                  const liveH = showLive ? (stream.live / maxStreamVal) * 108 : 0;
                  const doneH = showCompleted ? (stream.completed / maxStreamVal) * 108 : 0;
                  const isFocused = hovered?.title === stream.label;
                  const info = { title: stream.label, live: stream.live, completed: stream.completed };
                  return (
                    <g
                      key={stream.key}
                      className="ops-bar"
                      tabIndex={0}
                      role="img"
                      aria-label={`${stream.label}: ${stream.live} live, ${stream.completed} completed`}
                      onMouseEnter={() => setHovered(info)}
                      onMouseLeave={() => setHovered(null)}
                      onFocus={() => setHovered(info)}
                      onBlur={() => setHovered(null)}
                      opacity={hovered && !isFocused ? 0.55 : 1}
                    >
                      {isFocused && (
                        <rect
                          x={baseX - 8}
                          y={20}
                          width={74}
                          height={120}
                          rx="8"
                          fill="#f0fdfa"
                        />
                      )}
                      {showLive && (
                        <>
                          <rect
                            x={baseX}
                            y={140 - liveH}
                            width="26"
                            height={Math.max(liveH, stream.live > 0 ? 4 : 0)}
                            rx="5"
                            fill="url(#opsLiveGrad)"
                          />
                          <text x={baseX + 13} y={134 - liveH} textAnchor="middle" fontSize="10" fill="#b45309" fontWeight="700">
                            {stream.live}
                          </text>
                        </>
                      )}
                      {showCompleted && (
                        <>
                          <rect
                            x={showLive ? baseX + 32 : baseX + 16}
                            y={140 - doneH}
                            width="26"
                            height={Math.max(doneH, stream.completed > 0 ? 4 : 0)}
                            rx="5"
                            fill="url(#opsDoneGrad)"
                          />
                          <text
                            x={showLive ? baseX + 45 : baseX + 29}
                            y={134 - doneH}
                            textAnchor="middle"
                            fontSize="10"
                            fill="#047857"
                            fontWeight="700"
                          >
                            {stream.completed}
                          </text>
                        </>
                      )}
                      <text x={baseX + 29} y="160" textAnchor="middle" fontSize="10.5" fontWeight="600" fill="#334155">
                        {stream.label}
                      </text>
                    </g>
                  );
                })}
              </svg>
            </figure>
          ),
        },
        {
          id: "ops-chart-daily",
          glowColor: "#0e7490",
          content: (
            <figure className="ops-chart-box" style={{ border: "none", padding: 0, background: "transparent" }}>
              <figcaption className="ops-chart-title">Last 7 Days Trend</figcaption>
              <svg
                viewBox="0 0 380 185"
                className="ops-svg"
                role="img"
                aria-label="Interactive daily bar chart showing live and completed requests over the last 7 days"
              >
                <defs>
                  <linearGradient id="opsDailyLiveGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#fbbf24" />
                    <stop offset="100%" stopColor="#d97706" />
                  </linearGradient>
                  <linearGradient id="opsDailyDoneGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#34d399" />
                    <stop offset="100%" stopColor="#059669" />
                  </linearGradient>
                </defs>

                {[0, 0.5, 1].map((tick) => {
                  const y = 140 - tick * 108;
                  const val = Math.round(tick * maxDailyVal);
                  return (
                    <g key={tick}>
                      <line
                        x1="32"
                        y1={y}
                        x2="366"
                        y2={y}
                        stroke={tick === 0 ? "#cbd5e1" : "#e2e8f0"}
                        strokeDasharray={tick === 0 ? undefined : "3 3"}
                      />
                      <text x="26" y={y + 4} textAnchor="end" fontSize="10" fill="#64748b">
                        {val}
                      </text>
                    </g>
                  );
                })}

                {daily.map((point, idx) => {
                  const baseX = 42 + idx * 46;
                  const liveH = showLive ? (point.live / maxDailyVal) * 108 : 0;
                  const doneH = showCompleted ? (point.completed / maxDailyVal) * 108 : 0;
                  const shortDate = point.date.slice(5);
                  const isFocused = hovered?.title === point.date;
                  const info = { title: point.date, live: point.live, completed: point.completed };
                  return (
                    <g
                      key={point.date}
                      className="ops-bar"
                      tabIndex={0}
                      role="img"
                      aria-label={`${point.date}: ${point.live} live, ${point.completed} completed`}
                      onMouseEnter={() => setHovered(info)}
                      onMouseLeave={() => setHovered(null)}
                      onFocus={() => setHovered(info)}
                      onBlur={() => setHovered(null)}
                      opacity={hovered && !isFocused ? 0.55 : 1}
                    >
                      {isFocused && (
                        <rect
                          x={baseX - 4}
                          y={20}
                          width={38}
                          height={120}
                          rx="6"
                          fill="#f0fdfa"
                        />
                      )}
                      {showLive && (
                        <rect
                          x={baseX}
                          y={140 - liveH}
                          width="14"
                          height={Math.max(liveH, point.live > 0 ? 4 : 0)}
                          rx="4"
                          fill="url(#opsDailyLiveGrad)"
                        />
                      )}
                      {showCompleted && (
                        <rect
                          x={showLive ? baseX + 16 : baseX + 8}
                          y={140 - doneH}
                          width="14"
                          height={Math.max(doneH, point.completed > 0 ? 4 : 0)}
                          rx="4"
                          fill="url(#opsDailyDoneGrad)"
                        />
                      )}
                      <text x={baseX + 15} y="160" textAnchor="middle" fontSize="9.8" fill="#475569">
                        {shortDate}
                      </text>
                    </g>
                  );
                })}
              </svg>
            </figure>
          ),
        },
      ]
    : [];

  const meterItems: MagicBentoItem[] = streams.map((stream) => {
    const sum = stream.live + stream.completed;
    const donePct = sum > 0 ? (stream.completed / sum) * 100 : 0;
    const livePct = sum > 0 ? (stream.live / sum) * 100 : 0;
    return {
      id: `meter-${stream.key}`,
      glowColor: stream.live > stream.completed ? "#d97706" : "#059669",
      content: (
        <div className="ops-meter-inner">
          <div className="row space-between" style={{ fontSize: "0.82rem" }}>
            <strong>{stream.label}</strong>
            <span className="muted mono">
              {stream.completed}/{sum} closed
            </span>
          </div>
          <div className="ops-meter-track" aria-hidden="true">
            <div className="ops-meter-done" style={{ width: `${donePct}%` }} />
            <div className="ops-meter-live" style={{ width: `${livePct}%` }} />
          </div>
        </div>
      ),
    };
  });

  return (
    <section className="card stack" aria-labelledby="ops-metrics-heading">
      <div className="row space-between">
        <div>
          <h2 id="ops-metrics-heading" style={{ margin: 0 }}>
            Live vs Completed Requests
          </h2>
          <p className="muted" style={{ margin: "0.1rem 0 0" }}>
            Real workspace counts across Sales callbacks, Analytics queries, and Hand-offs.
          </p>
        </div>
        <div className="row">
          <button
            type="button"
            className={`ops-legend-btn ${!showLive ? "ops-legend-btn-off" : ""}`}
            aria-pressed={showLive}
            onClick={() => setShowLive((v) => !v)}
          >
            <span className="ops-swatch" style={{ background: "#d97706" }} /> Live
          </button>
          <button
            type="button"
            className={`ops-legend-btn ${!showCompleted ? "ops-legend-btn-off" : ""}`}
            aria-pressed={showCompleted}
            onClick={() => setShowCompleted((v) => !v)}
          >
            <span className="ops-swatch" style={{ background: "#059669" }} /> Completed
          </button>
          <button
            type="button"
            className="btn-outline btn-sm"
            onClick={onRefresh}
            disabled={loading}
          >
            {loading ? "Refreshing..." : "Refresh graph"}
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="banner banner-error">
          {error}
        </div>
      )}

      <MagicBento
        items={kpiItems}
        columns={4}
        rowHeight={132}
        gap={12}
        radius={14}
        theme="light"
        glowColor="#0f766e"
        enableBorderGlow
        enableSpotlight
        spotlightRadius={240}
        enableStars
        particleCount={14}
        enableTilt
        enableMagnetism
        clickEffect
        intro={false}
        ariaLabel="Live and completed request KPIs"
      />

      {metrics && (
        <>
          <div style={{ minHeight: "32px", display: "flex", alignItems: "center" }}>
            {renderHoverInfo()}
          </div>

          <MagicBento
            items={chartItems}
            columns={2}
            minCellWidth={280}
            rowHeight="auto"
            gap={14}
            radius={14}
            theme="light"
            glowColor="#0f766e"
            enableBorderGlow
            enableSpotlight
            spotlightRadius={300}
            clickEffect
            intro={false}
            ariaLabel="Interactive workflow request charts"
          />

          <MagicBento
            items={meterItems}
            columns={Math.max(1, Math.min(3, streams.length || 3))}
            rowHeight="auto"
            gap={10}
            radius={12}
            theme="light"
            glowColor="#0f766e"
            enableBorderGlow
            enableSpotlight
            spotlightRadius={200}
            clickEffect
            intro={false}
            ariaLabel="Completion breakdown by stream"
          />
        </>
      )}
    </section>
  );
}
