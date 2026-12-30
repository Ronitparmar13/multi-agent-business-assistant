import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";

import "./MagicBento.css";

const useIsomorphicLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

type ThemeName = "dark" | "light";

const THEMES: Record<ThemeName, Record<string, string | number>> = {
  dark: {
    "--mb-surface": "linear-gradient(180deg, #111c30 0%, #0b1220 100%)",
    "--mb-edge": "rgba(148, 163, 184, 0.16)",
    "--mb-highlight": "rgba(255, 255, 255, 0.08)",
    "--mb-shadow": "0 22px 44px -26px rgba(2, 6, 23, 0.85), 0 8px 18px -12px rgba(2, 6, 23, 0.6)",
    "--mb-tile": "linear-gradient(180deg, #1e293b 0%, #0f172a 100%)",
    "--mb-tile-edge": "rgba(148, 163, 184, 0.16)",
    "--mb-tile-highlight": "rgba(255, 255, 255, 0.12)",
    "--mb-tile-shadow": "0 4px 10px -4px rgba(2, 6, 23, 0.7)",
    "--mb-well": "rgba(255, 255, 255, 0.04)",
    "--mb-well-edge": "rgba(148, 163, 184, 0.12)",
    "--mb-ink": "#f1f5f9",
    "--mb-muted": "rgba(226, 232, 240, 0.68)",
    "--mb-faint": "rgba(226, 232, 240, 0.34)",
    "--mb-line": "rgba(148, 163, 184, 0.16)",
    "--mb-secondary": "#94a3b8",
    "--mb-secondary-ink": "#0b1220",
    "--mb-ring": "rgba(11, 18, 32, 0.9)",
    "--mb-focus": "rgba(45, 212, 191, 0.65)",
    "--mb-glow-alpha": 0.85,
    "--mb-spot-alpha": 0.085,
  },
  light: {
    "--mb-surface": "linear-gradient(180deg, #ffffff 0%, #f6fafc 100%)",
    "--mb-edge": "rgba(15, 23, 42, 0.09)",
    "--mb-highlight": "rgba(255, 255, 255, 1)",
    "--mb-shadow": "0 16px 36px -24px rgba(15, 23, 42, 0.22), 0 4px 12px -8px rgba(15, 23, 42, 0.1)",
    "--mb-tile": "linear-gradient(180deg, #ffffff 0%, #f1f5f9 100%)",
    "--mb-tile-edge": "rgba(15, 23, 42, 0.09)",
    "--mb-tile-highlight": "rgba(255, 255, 255, 1)",
    "--mb-tile-shadow": "0 4px 10px -5px rgba(15, 23, 42, 0.16)",
    "--mb-well": "rgba(15, 23, 42, 0.03)",
    "--mb-well-edge": "rgba(15, 23, 42, 0.07)",
    "--mb-ink": "#0f172a",
    "--mb-muted": "#475569",
    "--mb-faint": "#94a3b8",
    "--mb-line": "rgba(15, 23, 42, 0.09)",
    "--mb-secondary": "#64748b",
    "--mb-secondary-ink": "#ffffff",
    "--mb-ring": "#ffffff",
    "--mb-focus": "rgba(15, 118, 110, 0.55)",
    "--mb-glow-alpha": 0.62,
    "--mb-spot-alpha": 0.055,
  },
};

const DEFAULT_GLOW: Record<ThemeName, [number, number, number]> = {
  dark: [20, 184, 166],
  light: [15, 118, 110],
};

const MIN_CELL = 148;
const MIN_PAIR = 190;
const STAGGER = 65;
const TILT = 4.5;
const MAGNET = 4.5;

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function parseRgb(value?: string): [number, number, number] | null {
  if (!value) return null;
  const text = String(value).trim();
  const hex = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(text);
  if (hex) {
    const full = hex[1].length === 3 ? hex[1].replace(/./g, (digit) => digit + digit) : hex[1];
    return [0, 2, 4].map((index) => parseInt(full.slice(index, index + 2), 16)) as [
      number,
      number,
      number,
    ];
  }
  const numbers = text.match(/[\d.]+/g);
  if (numbers && numbers.length >= 3 && /^(rgba?\(|[\d.\s,]+$)/i.test(text)) {
    return numbers.slice(0, 3).map((channel) => clamp(Math.round(parseFloat(channel)), 0, 255)) as [
      number,
      number,
      number,
    ];
  }
  return null;
}

function inkFor(rgb: [number, number, number]): string {
  const [r, g, b] = rgb.map((channel) => channel / 255);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.55 ? "#0b1220" : "#ffffff";
}

function curve(values: number[], width: number, height: number) {
  const safeValues = values.length === 1 ? [values[0], values[0]] : values;
  const top = 6;
  const bottom = 2;
  const rawMin = Math.min(...safeValues);
  const rawMax = Math.max(...safeValues);
  const low = rawMin === rawMax ? Math.max(0, rawMin - 1) : rawMin * 0.85;
  const high = rawMin === rawMax ? rawMax + 1 : rawMax;
  const points: Array<[number, number]> = safeValues.map((value, index) => [
    (index / Math.max(1, safeValues.length - 1)) * width,
    top + (1 - (value - low) / Math.max(1e-6, high - low)) * (height - top - bottom),
  ]);
  const count = points.length;
  const slopes: number[] = [];
  for (let i = 0; i < count - 1; i++) {
    slopes.push((points[i + 1][1] - points[i][1]) / Math.max(1e-6, points[i + 1][0] - points[i][0]));
  }
  const tangents = points.map((_, i) => {
    if (i === 0) return slopes[0] ?? 0;
    if (i === count - 1) return slopes[count - 2] ?? 0;
    return slopes[i - 1] * slopes[i] > 0 ? (slopes[i - 1] + slopes[i]) / 2 : 0;
  });
  for (let i = 0; i < count - 1; i++) {
    if (slopes[i] === 0) {
      tangents[i] = 0;
      tangents[i + 1] = 0;
      continue;
    }
    const a = tangents[i] / slopes[i];
    const b = tangents[i + 1] / slopes[i];
    const length = a * a + b * b;
    if (length > 9) {
      const scale = 3 / Math.sqrt(length);
      tangents[i] = scale * a * slopes[i];
      tangents[i + 1] = scale * b * slopes[i];
    }
  }
  let line = `M${points[0][0].toFixed(2)},${points[0][1].toFixed(2)}`;
  const samples: Array<[number, number]> = [];
  for (let i = 0; i < count - 1; i++) {
    const [x0, y0] = points[i];
    const [x1, y1] = points[i + 1];
    const third = (x1 - x0) / 3;
    const c1: [number, number] = [x0 + third, y0 + tangents[i] * third];
    const c2: [number, number] = [x1 - third, y1 - tangents[i + 1] * third];
    line += ` C${c1[0].toFixed(2)},${c1[1].toFixed(2)} ${c2[0].toFixed(2)},${c2[1].toFixed(2)} ${x1.toFixed(2)},${y1.toFixed(2)}`;
    for (let step = 0; step < 12; step++) {
      const t = step / 12;
      const u = 1 - t;
      samples.push([
        u * u * u * x0 + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t * t * t * x1,
        u * u * u * y0 + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t * t * t * y1,
      ]);
    }
  }
  samples.push(points[count - 1]);
  const area = `${line} L${width.toFixed(2)},${height.toFixed(2)} L0,${height.toFixed(2)} Z`;
  return { line, area, samples };
}

function sampleAt(samples: Array<[number, number]>, x: number): number {
  let index = 1;
  while (index < samples.length - 1 && samples[index][0] < x) index++;
  const [x0, y0] = samples[index - 1];
  const [x1, y1] = samples[index];
  const t = x1 === x0 ? 0 : clamp((x - x0) / (x1 - x0), 0, 1);
  return y0 + (y1 - y0) * t;
}

export interface BentoCurveVisualProps {
  values: number[];
  labels?: string[];
  displayValue: string;
  note?: string;
  formatValue?: (val: number) => string;
  valueColor?: string;
  accentColor?: string;
  height?: number;
}

/**
 * Interactive scrubbable curve sparkline driven by real series values.
 */
export function BentoCurveVisual({
  values,
  labels,
  displayValue,
  note,
  formatValue = (v) => String(Math.round(v)),
  valueColor,
  accentColor,
  height = 48,
}: BentoCurveVisualProps) {
  const chartRef = useRef<HTMLDivElement | null>(null);
  const plotRef = useRef<HTMLDivElement | null>(null);
  const scrubRef = useRef<HTMLSpanElement | null>(null);
  const dotRef = useRef<HTMLSpanElement | null>(null);
  const valueRef = useRef<HTMLSpanElement | null>(null);
  const noteRef = useRef<HTMLSpanElement | null>(null);
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);

  useIsomorphicLayoutEffect(() => {
    const plot = plotRef.current;
    if (!plot || typeof ResizeObserver === "undefined") return;
    const update = () => {
      const next = { width: plot.clientWidth, height: plot.clientHeight };
      if (next.width === 0 || next.height === 0) return;
      setSize((prev) => (prev && prev.width === next.width && prev.height === next.height ? prev : next));
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(plot);
    return () => observer.disconnect();
  }, [values.length]);

  const shape = useMemo(
    () => (values.length > 0 && size && size.width > 4 && size.height > 4 ? curve(values, size.width, size.height) : null),
    [values, size]
  );

  const scrub = (event: ReactPointerEvent<HTMLDivElement>) => {
    const plot = plotRef.current;
    const chart = chartRef.current;
    const line = scrubRef.current;
    const dot = dotRef.current;
    const label = valueRef.current;
    const noteEl = noteRef.current;
    if (!shape || !plot || !chart || !line || !dot || !label || values.length === 0) return;
    const rect = plot.getBoundingClientRect();
    const x = clamp(event.clientX - rect.left, 0, rect.width);
    const y = sampleAt(shape.samples, x);
    const position = (x / Math.max(1, rect.width)) * Math.max(0, values.length - 1);
    const idx = Math.round(position);
    chart.dataset.scrub = "";
    line.style.transform = `translateX(${x.toFixed(1)}px)`;
    dot.style.transform = `translateY(${y.toFixed(1)}px)`;
    label.textContent = formatValue(values[idx] ?? 0);
    if (noteEl && labels?.[idx]) {
      noteEl.textContent = labels[idx];
    }
  };

  const rest = () => {
    if (chartRef.current) delete chartRef.current.dataset.scrub;
    if (valueRef.current) valueRef.current.textContent = displayValue;
    if (noteRef.current && note !== undefined) noteRef.current.textContent = note;
  };

  const accentRgb = parseRgb(accentColor);

  return (
    <div
      ref={chartRef}
      className="magic-bento__chart"
      style={accentRgb ? ({ "--mb-accent-rgb": accentRgb.join(", ") } as CSSProperties) : undefined}
      onPointerMove={scrub}
      onPointerDown={scrub}
      onPointerLeave={rest}
    >
      <div className="magic-bento__figure">
        <span
          ref={valueRef}
          className="magic-bento__figure-value"
          style={valueColor ? { color: valueColor } : undefined}
        >
          {displayValue}
        </span>
        {note !== undefined && (
          <span ref={noteRef} className="magic-bento__figure-note">
            {note}
          </span>
        )}
      </div>
      {values.length > 0 && (
        <div ref={plotRef} className="magic-bento__plot" style={{ minHeight: `${height}px` }}>
          {shape && size && (
            <svg viewBox={`0 0 ${size.width} ${size.height}`} aria-hidden="true">
              <path className="magic-bento__chart-area" d={shape.area} />
              <path className="magic-bento__chart-line" d={shape.line} pathLength={1} />
            </svg>
          )}
          <span ref={scrubRef} className="magic-bento__scrub">
            <span ref={dotRef} className="magic-bento__scrub-dot" />
          </span>
        </div>
      )}
    </div>
  );
}

export interface BentoBarsVisualProps {
  items: Array<{ label: string; value: number }>;
  displayValue: string;
  note?: string;
  valueColor?: string;
  accentColor?: string;
  height?: number;
}

/**
 * Interactive mini bar visual driven by real counts.
 */
export function BentoBarsVisual({
  items,
  displayValue,
  note,
  valueColor,
  accentColor,
  height = 44,
}: BentoBarsVisualProps) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const maxVal = Math.max(1, ...items.map((item) => item.value));
  const peakVal = Math.max(...items.map((item) => item.value), 0);
  const active = hoveredIdx !== null ? items[hoveredIdx] : null;
  const accentRgb = parseRgb(accentColor);

  return (
    <div
      className="magic-bento__bars"
      style={accentRgb ? ({ "--mb-accent-rgb": accentRgb.join(", ") } as CSSProperties) : undefined}
      onPointerLeave={() => setHoveredIdx(null)}
    >
      <div className="magic-bento__figure">
        <span
          className="magic-bento__figure-value"
          style={valueColor ? { color: valueColor } : undefined}
        >
          {active ? String(active.value) : displayValue}
        </span>
        {(active?.label || note) && (
          <span className="magic-bento__figure-note">{active ? active.label : note}</span>
        )}
      </div>
      {items.length > 0 && (
        <div className="magic-bento__bars-plot" style={{ minHeight: `${height}px` }}>
          {items.map((item, idx) => {
            const ratio = item.value > 0 ? Math.max(0.14, item.value / maxVal) : 0.08;
            return (
              <span
                key={`${item.label}-${idx}`}
                className="magic-bento__bar"
                title={`${item.label}: ${item.value}`}
                data-peak={item.value === peakVal && peakVal > 0 ? "" : undefined}
                style={{ "--h": ratio, "--i": idx } as CSSProperties}
                onPointerEnter={() => setHoveredIdx(idx)}
              />
            );
          })}
        </div>
      )}
    </div>
  );
}

export interface BentoProgressVisualProps {
  displayValue: string;
  note?: string;
  percent: number;
  valueColor?: string;
  accentColor?: string;
}

/**
 * Clean tabular KPI with animated proportional bar driven by real percentage.
 */
export function BentoProgressVisual({
  displayValue,
  note,
  percent,
  valueColor,
  accentColor,
}: BentoProgressVisualProps) {
  const safePct = clamp(percent, 0, 100);
  const accentRgb = parseRgb(accentColor);

  return (
    <div
      className="magic-bento__progress-wrap"
      style={accentRgb ? ({ "--mb-accent-rgb": accentRgb.join(", ") } as CSSProperties) : undefined}
    >
      <div className="magic-bento__figure">
        <span
          className="magic-bento__figure-value"
          style={valueColor ? { color: valueColor } : undefined}
        >
          {displayValue}
        </span>
        {note && <span className="magic-bento__figure-note">{note}</span>}
      </div>
      <div className="magic-bento__progress-track" aria-hidden="true">
        <span className="magic-bento__progress-fill" style={{ width: `${safePct}%` }} />
      </div>
    </div>
  );
}

export interface MagicBentoItem {
  id?: string;
  label?: string;
  icon?: ReactNode;
  title?: string;
  description?: string;
  visual?: ReactNode;
  content?: ReactNode;
  colSpan?: number;
  rowSpan?: number;
  glowColor?: string;
  onClick?: (event: MouseEvent<HTMLElement>) => void;
  ariaLabel?: string;
  className?: string;
  style?: CSSProperties;
  selectable?: boolean;
}

export interface MagicBentoProps {
  items: MagicBentoItem[];
  columns?: number;
  minCellWidth?: number;
  rowHeight?: number | "auto";
  gap?: number;
  radius?: number;
  theme?: ThemeName;
  glowColor?: string;
  textAutoHide?: boolean;
  enableBorderGlow?: boolean;
  enableSpotlight?: boolean;
  spotlightRadius?: number;
  enableStars?: boolean;
  particleCount?: number;
  enableTilt?: boolean;
  enableMagnetism?: boolean;
  clickEffect?: boolean;
  intro?: boolean;
  disableAnimations?: boolean;
  selectable?: boolean;
  onItemClick?: (item: MagicBentoItem, index: number) => void;
  className?: string;
  style?: CSSProperties;
  ariaLabel?: string;
}

interface CardMotionState {
  hot: number;
  rx: number;
  ry: number;
  tx: number;
  ty: number;
  vrx: number;
  vry: number;
  vtx: number;
  vty: number;
  press: number;
  vpress: number;
  stars: number;
  particles: Array<{
    x: number;
    y: number;
    vx: number;
    vy: number;
    size: number;
    phase: number;
    rate: number;
  }> | null;
  active: boolean;
  drawn: boolean;
  written: Record<string, string>;
}

const REPLAY = new Set([
  "magic-bento-draw",
  "magic-bento-fade",
  "magic-bento-grow",
  "magic-bento-pop",
  "magic-bento-fill-x",
]);

function isFiniteAnim(animation: Animation): boolean {
  const timing = animation.effect?.getTiming?.();
  return timing ? timing.iterations !== Infinity : false;
}

function getAnimName(animation: Animation): string {
  return (animation as CSSAnimation).animationName || "";
}

export function MagicBento({
  items,
  columns = 4,
  minCellWidth = MIN_CELL,
  rowHeight = "auto",
  gap = 12,
  radius = 16,
  theme = "light",
  glowColor,
  textAutoHide = false,
  enableBorderGlow = true,
  enableSpotlight = true,
  spotlightRadius = 260,
  enableStars = false,
  particleCount = 18,
  enableTilt = false,
  enableMagnetism = false,
  clickEffect = true,
  intro = true,
  disableAnimations = false,
  selectable = true,
  onItemClick,
  className = "",
  style,
  ariaLabel,
}: MagicBentoProps) {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const cellRefs = useRef<Array<HTMLDivElement | null>>([]);
  const cardRefs = useRef<Array<HTMLElement | null>>([]);
  const starRefs = useRef<Array<HTMLCanvasElement | null>>([]);
  const engineRef = useRef<{ sync: () => void } | null>(null);
  const [cols, setCols] = useState(Math.max(1, Math.round(columns)));

  const palette: ThemeName = theme === "dark" ? "dark" : "light";
  const glow = parseRgb(glowColor) ?? DEFAULT_GLOW[palette];
  const itemGlows = items.map((item) => parseRgb(item?.glowColor) ?? glow);

  const settingsRef = useRef({
    columns: Math.max(1, Math.round(columns)),
    minCellWidth: Math.max(100, minCellWidth),
    gap: Math.max(0, gap),
    enableBorderGlow,
    enableSpotlight,
    spotlightRadius: Math.max(40, spotlightRadius),
    enableStars,
    particleCount: clamp(Math.round(particleCount), 0, 80),
    enableTilt,
    enableMagnetism,
    clickEffect,
    intro,
    disableAnimations,
    glow,
    itemGlows,
  });

  settingsRef.current = {
    columns: Math.max(1, Math.round(columns)),
    minCellWidth: Math.max(100, minCellWidth),
    gap: Math.max(0, gap),
    enableBorderGlow,
    enableSpotlight,
    spotlightRadius: Math.max(40, spotlightRadius),
    enableStars,
    particleCount: clamp(Math.round(particleCount), 0, 80),
    enableTilt,
    enableMagnetism,
    clickEffect,
    intro,
    disableAnimations,
    glow,
    itemGlows,
  };

  useIsomorphicLayoutEffect(() => {
    const root = rootRef.current;
    if (!root || typeof window === "undefined") return;

    const reduced =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const motion = !settingsRef.current.disableAnimations && !reduced;
    const playIntro = motion && settingsRef.current.intro;

    if (motion) root.dataset.motion = "";
    else delete root.dataset.motion;
    if (playIntro) root.dataset.intro = "";
    else delete root.dataset.intro;

    const pointer = { x: -1e5, y: -1e5, inside: false, down: -1 };
    const light = { x: -1e5, y: -1e5, near: 0, ready: false };
    const states: CardMotionState[] = [];
    const wave = { x: 0, y: 0, t: -1, duration: 1.05, reach: 760 };
    let rects: Array<DOMRect | null> = [];
    let bounds: DOMRect | null = null;
    let dirty = true;
    let raf = 0;
    let last = 0;
    let visible = true;
    let entered = !playIntro;
    let settleTimer = 0;
    let introTimer = 0;

    const stateFor = (index: number): CardMotionState => {
      if (!states[index]) {
        states[index] = {
          hot: 0,
          rx: 0,
          ry: 0,
          tx: 0,
          ty: 0,
          vrx: 0,
          vry: 0,
          vtx: 0,
          vty: 0,
          press: 1,
          vpress: 0,
          stars: 0,
          particles: null,
          active: false,
          drawn: false,
          written: {},
        };
      }
      return states[index];
    };

    const write = (element: HTMLElement, state: CardMotionState, name: string, value: string) => {
      if (state.written[name] === value) return;
      state.written[name] = value;
      element.style.setProperty(name, value);
    };

    const measure = () => {
      dirty = false;
      bounds = root.getBoundingClientRect();
      rects = cellRefs.current.map((cell) => (cell ? cell.getBoundingClientRect() : null));
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      starRefs.current.forEach((canvas, index) => {
        const rect = rects[index];
        if (!canvas || !rect) return;
        const width = Math.max(1, Math.round(rect.width * ratio));
        const height = Math.max(1, Math.round(rect.height * ratio));
        if (canvas.width !== width || canvas.height !== height) {
          canvas.width = width;
          canvas.height = height;
        }
      });
    };

    const seed = (index: number, rect: DOMRect) => {
      const count = settingsRef.current.particleCount;
      const state = stateFor(index);
      if (state.particles && state.particles.length === count) return state.particles;
      state.particles = Array.from({ length: count }, () => ({
        x: Math.random() * rect.width,
        y: Math.random() * rect.height,
        vx: (Math.random() - 0.5) * 6,
        vy: -4 - Math.random() * 10,
        size: 0.7 + Math.random() * 1.15,
        phase: Math.random() * Math.PI * 2,
        rate: 1.2 + Math.random() * 2.4,
      }));
      return state.particles;
    };

    const drawStars = (
      index: number,
      rect: DOMRect,
      state: CardMotionState,
      lx: number,
      ly: number,
      dt: number,
      now: number
    ) => {
      const canvas = starRefs.current[index];
      if (!canvas) return;
      const context = canvas.getContext("2d");
      if (!context) return;
      const ratio = canvas.width / Math.max(1, rect.width);
      context.setTransform(1, 0, 0, 1, 0, 0);
      context.clearRect(0, 0, canvas.width, canvas.height);
      if (state.stars < 0.004) return;
      const s = settingsRef.current;
      const particles = seed(index, rect);
      const reach = s.spotlightRadius * 0.8;
      const [r, g, b] = s.itemGlows[index] ?? s.glow;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      for (const particle of particles) {
        particle.x += particle.vx * dt;
        particle.y += particle.vy * dt;
        if (particle.y < -4) {
          particle.y = rect.height + 4;
          particle.x = Math.random() * rect.width;
        }
        if (particle.x < -4) particle.x = rect.width + 4;
        if (particle.x > rect.width + 4) particle.x = -4;
        const distance = Math.hypot(particle.x - lx, particle.y - ly) / reach;
        if (distance >= 1) continue;
        const falloff = 1 - distance * distance * (3 - 2 * distance);
        const twinkle = 0.55 + 0.45 * Math.sin(now * 0.001 * particle.rate + particle.phase);
        const alpha = state.stars * falloff * twinkle;
        if (alpha < 0.01) continue;
        context.fillStyle = `rgba(${r}, ${g}, ${b}, ${alpha.toFixed(3)})`;
        context.beginPath();
        context.arc(particle.x, particle.y, particle.size, 0, Math.PI * 2);
        context.fill();
      }
    };

    const replay = (card: HTMLElement, filter: Set<string>) => {
      if (!motion || typeof card.getAnimations !== "function") return;
      for (const animation of card.getAnimations({ subtree: true })) {
        if (!filter.has(getAnimName(animation)) || !isFiniteAnim(animation)) continue;
        animation.currentTime = 0;
        animation.play();
      }
    };

    const startWave = (x: number, y: number, duration: number) => {
      if (!motion || !bounds) return;
      wave.x = x;
      wave.y = y;
      wave.t = 0;
      wave.duration = duration;
      wave.reach =
        Math.max(
          Math.hypot(x - bounds.left, y - bounds.top),
          Math.hypot(x - bounds.right, y - bounds.top),
          Math.hypot(x - bounds.left, y - bounds.bottom),
          Math.hypot(x - bounds.right, y - bounds.bottom)
        ) + 140;
    };

    const frame = (now: number) => {
      raf = 0;
      const dt = Math.min(0.05, (now - last) / 1000 || 0);
      last = now;
      if (dirty) measure();
      const s = settingsRef.current;
      const cards = cardRefs.current;
      let busy = false;

      const margin = s.spotlightRadius * 0.5;
      const near =
        pointer.inside &&
        bounds &&
        bounds.width > 0 &&
        bounds.height > 0 &&
        pointer.x > bounds.left - margin &&
        pointer.x < bounds.right + margin &&
        pointer.y > bounds.top - margin &&
        pointer.y < bounds.bottom + margin
          ? 1
          : 0;
      if (!light.ready && near) {
        light.x = pointer.x;
        light.y = pointer.y;
        light.ready = true;
      }
      const follow = 1 - Math.exp(-dt / 0.05);
      light.x += (pointer.x - light.x) * follow;
      light.y += (pointer.y - light.y) * follow;
      const fade = 1 - Math.exp(-dt / (near > light.near ? 0.12 : 0.4));
      light.near += (near - light.near) * fade;
      if (Math.abs(near - light.near) < 0.002) light.near = near;
      else busy = true;
      if (Math.abs(pointer.x - light.x) + Math.abs(pointer.y - light.y) > 0.3) busy = true;

      let waveRadius = 0;
      let waveAlpha = 0;
      if (wave.t >= 0) {
        wave.t += dt;
        const progress = Math.min(1, wave.t / wave.duration);
        waveRadius = wave.reach * (1 - Math.pow(1 - progress, 2.2));
        waveAlpha = Math.pow(1 - progress, 1.3);
        if (progress >= 1) {
          wave.t = -1;
          waveAlpha = 0;
        } else {
          busy = true;
        }
      }

      cards.forEach((card, index) => {
        const rect = rects[index];
        if (!card || !rect || rect.width === 0 || rect.height === 0) return;
        const state = stateFor(index);
        const lx = light.x - rect.left;
        const ly = light.y - rect.top;
        const px = pointer.x - rect.left;
        const py = pointer.y - rect.top;
        const inside =
          pointer.inside && entered && px >= 0 && py >= 0 && px <= rect.width && py <= rect.height;

        if (inside !== state.active) {
          state.active = inside;
          if (inside) card.dataset.active = "";
          else delete card.dataset.active;
        }

        const hotTarget = inside && s.enableSpotlight ? 1 : 0;
        state.hot += (hotTarget - state.hot) * (1 - Math.exp(-dt / (hotTarget > state.hot ? 0.14 : 0.32)));
        if (Math.abs(hotTarget - state.hot) < 0.002) state.hot = hotTarget;
        else busy = true;

        const u = clamp(px / Math.max(1, rect.width), 0, 1) - 0.5;
        const v = clamp(py / Math.max(1, rect.height), 0, 1) - 0.5;
        const tilt = inside && s.enableTilt && motion;
        const magnet = inside && s.enableMagnetism && motion;
        const targets = [
          tilt ? -v * 2 * TILT : 0,
          tilt ? u * 2 * TILT : 0,
          magnet ? u * 2 * MAGNET : 0,
          magnet ? v * 2 * MAGNET : 0,
        ];
        const pairs: Array<["rx" | "ry" | "tx" | "ty", "vrx" | "vry" | "vtx" | "vty"]> = [
          ["rx", "vrx"],
          ["ry", "vry"],
          ["tx", "vtx"],
          ["ty", "vty"],
        ];
        const steps = Math.max(1, Math.ceil(dt / (1 / 240)));
        const h = dt / steps;
        pairs.forEach(([key, velocity], k) => {
          let val = state[key];
          let vel = state[velocity];
          const target = targets[k] ?? 0;
          for (let step = 0; step < steps; step++) {
            vel += (170 * (target - val) - 20 * vel) * h;
            val += vel * h;
          }
          if (Math.abs(target - val) < 0.002 && Math.abs(vel) < 0.01) {
            val = target;
            vel = 0;
          } else {
            busy = true;
          }
          state[key] = val;
          state[velocity] = vel;
        });

        const pressTarget = pointer.down === index && s.clickEffect && motion ? 0.988 : 1;
        for (let step = 0; step < steps; step++) {
          state.vpress += (420 * (pressTarget - state.press) - 28 * state.vpress) * h;
          state.press += state.vpress * h;
        }
        if (Math.abs(pressTarget - state.press) < 0.0002 && Math.abs(state.vpress) < 0.001) {
          state.press = pressTarget;
          state.vpress = 0;
        } else {
          busy = true;
        }

        write(card, state, "--mb-x", `${lx.toFixed(1)}px`);
        write(card, state, "--mb-y", `${ly.toFixed(1)}px`);
        write(card, state, "--mb-near", (s.enableBorderGlow ? light.near : 0).toFixed(3));
        write(card, state, "--mb-hot", state.hot.toFixed(3));
        write(card, state, "--mb-rx", `${state.rx.toFixed(3)}deg`);
        write(card, state, "--mb-ry", `${state.ry.toFixed(3)}deg`);
        write(card, state, "--mb-tx", `${state.tx.toFixed(2)}px`);
        write(card, state, "--mb-ty", `${state.ty.toFixed(2)}px`);
        write(card, state, "--mb-press", state.press.toFixed(4));
        write(card, state, "--mb-wx", `${(wave.x - rect.left).toFixed(1)}px`);
        write(card, state, "--mb-wy", `${(wave.y - rect.top).toFixed(1)}px`);
        write(card, state, "--mb-wr", `${waveRadius.toFixed(1)}px`);
        write(card, state, "--mb-wa", waveAlpha.toFixed(3));

        if (s.enableStars && starRefs.current[index]) {
          const starTarget = inside && motion ? 1 : 0;
          state.stars += (starTarget - state.stars) * (1 - Math.exp(-dt / (starTarget ? 0.3 : 0.5)));
          if (state.stars < 0.004 && !starTarget) state.stars = 0;
          if (state.stars > 0 || starTarget) {
            drawStars(index, rect, state, lx, ly, dt, now);
            state.drawn = true;
            busy = true;
          } else if (state.drawn) {
            drawStars(index, rect, state, lx, ly, dt, now);
            state.drawn = false;
          }
        }
      });

      if (busy && visible) raf = requestAnimationFrame(frame);
    };

    const wake = () => {
      if (raf || !visible) return;
      last = performance.now();
      raf = requestAnimationFrame(frame);
    };

    const cardIndex = (target: EventTarget | null): number => {
      if (!(target instanceof Element)) return -1;
      const card = target.closest(".magic-bento__card");
      return card instanceof HTMLElement ? cardRefs.current.indexOf(card) : -1;
    };

    const onPointerMove = (event: PointerEvent) => {
      pointer.x = event.clientX;
      pointer.y = event.clientY;
      pointer.inside = true;
      wake();
    };

    const onPointerOut = (event: PointerEvent) => {
      if (event.relatedTarget) return;
      pointer.inside = false;
      pointer.down = -1;
      wake();
    };

    const onPointerDown = (event: PointerEvent) => {
      pointer.x = event.clientX;
      pointer.y = event.clientY;
      pointer.inside = true;
      pointer.down = cardIndex(event.target);
      wake();
    };

    const release = () => {
      if (pointer.down < 0) return;
      pointer.down = -1;
      wake();
    };

    const onClick = (event: globalThis.MouseEvent) => {
      const index = cardIndex(event.target);
      const card = cardRefs.current[index];
      if (!card) return;
      if (settingsRef.current.clickEffect) {
        if (dirty) measure();
        if (event.detail === 0) {
          const rect = card.getBoundingClientRect();
          startWave(rect.left + rect.width / 2, rect.top + rect.height / 2, 1.05);
        } else {
          startWave(event.clientX, event.clientY, 1.05);
        }
        replay(card, REPLAY);
      }
      wake();
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      const idx = cardIndex(event.target);
      const card = cardRefs.current[idx];
      if (!card || event.target !== card || card.tagName === "BUTTON" || card.tagName === "A") return;
      event.preventDefault();
      card.click();
    };

    const onScroll = () => {
      dirty = true;
      wake();
    };

    const resizeObserver =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => {
            const s = settingsRef.current;
            const width = root.clientWidth;
            if (width === 0) return;
            const cellWidth = (count: number) => (width - s.gap * (count - 1)) / count;
            const minPair = Math.max(MIN_PAIR, s.minCellWidth);
            const next =
              cellWidth(s.columns) >= s.minCellWidth
                ? s.columns
                : s.columns >= 2 && cellWidth(2) >= minPair
                  ? 2
                  : 1;
            setCols(next);
            dirty = true;
            wake();
          })
        : null;
    resizeObserver?.observe(root);

    const enter = () => {
      if (entered) return;
      entered = true;
      let order = 0;
      cellRefs.current.forEach((cell) => {
        if (!cell) return;
        cell.style.setProperty("--mb-delay", `${order++ * STAGGER}ms`);
        cell.dataset.state = "in";
      });
      if (dirty) measure();
      introTimer = window.setTimeout(() => {
        if (bounds && bounds.width > 0) startWave(bounds.left, bounds.top, 1.55);
        wake();
      }, 220);
      settleTimer = window.setTimeout(() => {
        cellRefs.current.forEach((cell) => cell?.style.setProperty("--mb-delay", "0ms"));
      }, order * STAGGER + 2200);
      wake();
    };

    let gate: IntersectionObserver | null = null;
    let fallbackTimer = 0;
    if (playIntro && typeof IntersectionObserver !== "undefined") {
      gate = new IntersectionObserver(
        (entries, observer) => {
          if (!entries.some((entry) => entry.isIntersecting)) return;
          observer.disconnect();
          window.clearTimeout(fallbackTimer);
          enter();
        },
        { threshold: 0.01 }
      );
      gate.observe(root);
      fallbackTimer = window.setTimeout(() => {
        if (root.offsetParent !== null) {
          gate?.disconnect();
          enter();
        }
      }, 320);
    } else {
      cellRefs.current.forEach((cell) => {
        if (!cell) return;
        cell.style.setProperty("--mb-delay", "0ms");
        cell.dataset.state = "in";
      });
    }

    const visibility =
      typeof IntersectionObserver !== "undefined"
        ? new IntersectionObserver((entries) => {
            visible = entries.some((entry) => entry.isIntersecting);
            if (visible) {
              dirty = true;
              wake();
            }
          })
        : null;
    visibility?.observe(root);

    window.addEventListener("pointermove", onPointerMove, { passive: true });
    window.addEventListener("pointerdown", onPointerDown, { passive: true });
    window.addEventListener("pointerup", release, { passive: true });
    window.addEventListener("pointercancel", release, { passive: true });
    window.addEventListener("scroll", onScroll, { passive: true, capture: true });
    window.addEventListener("resize", onScroll, { passive: true });
    document.addEventListener("pointerout", onPointerOut);
    root.addEventListener("click", onClick);
    root.addEventListener("keydown", onKeyDown);

    engineRef.current = {
      sync: () => {
        cellRefs.current.forEach((cell) => {
          if (!cell || (!entered && playIntro)) return;
          if (cell.dataset.state !== "in") {
            cell.style.setProperty("--mb-delay", "0ms");
            cell.dataset.state = "in";
          }
        });
        dirty = true;
        wake();
      },
    };

    return () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(settleTimer);
      window.clearTimeout(introTimer);
      window.clearTimeout(fallbackTimer);
      gate?.disconnect();
      visibility?.disconnect();
      resizeObserver?.disconnect();
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("pointerup", release);
      window.removeEventListener("pointercancel", release);
      window.removeEventListener("scroll", onScroll, { capture: true });
      window.removeEventListener("resize", onScroll);
      document.removeEventListener("pointerout", onPointerOut);
      root.removeEventListener("click", onClick);
      root.removeEventListener("keydown", onKeyDown);
      engineRef.current = null;
    };
  }, []);

  useIsomorphicLayoutEffect(() => {
    engineRef.current?.sync();
  }, [items, cols, rowHeight, gap, radius, enableStars, enableSpotlight, enableBorderGlow]);

  const corner = Math.max(0, radius);
  const span = Math.max(1, cols);

  cellRefs.current.length = items.length;
  cardRefs.current.length = items.length;
  starRefs.current.length = items.length;

  return (
    <div
      ref={rootRef}
      className={`magic-bento ${className}`.trim()}
      aria-label={ariaLabel}
      data-autohide={textAutoHide ? "" : undefined}
      data-selectable={selectable ? "" : undefined}
      data-motion={disableAnimations ? undefined : ""}
      data-intro={intro && !disableAnimations ? "" : undefined}
      style={{
        ...(THEMES[palette] as CSSProperties),
        "--mb-glow-rgb": glow.join(", "),
        "--mb-accent-rgb": glow.join(", "),
        "--mb-accent-ink": inkFor(glow),
        "--mb-radius": `${corner}px`,
        "--mb-inner-radius": `${Math.round(clamp(corner * 0.5, 6, 10))}px`,
        "--mb-pad": `${Math.round(clamp(corner * 0.9, 14, 18))}px`,
        "--mb-spot-size": `${Math.max(40, spotlightRadius)}px`,
        "--mb-border-size": `${Math.round(Math.max(40, spotlightRadius) * 0.75)}px`,
        gridTemplateColumns: `repeat(${span}, minmax(0, 1fr))`,
        gridAutoRows: rowHeight === "auto" ? "auto" : span === 1 ? `minmax(${rowHeight}px, auto)` : `${rowHeight}px`,
        gap: `${Math.max(0, gap)}px`,
        ...style,
      } as CSSProperties}
    >
      {items.map((item, index) => {
        const clickable = Boolean(item.onClick || onItemClick);
        const cardGlow = itemGlows[index] ?? glow;
        const cardStyle: CSSProperties = {
          ...item.style,
          "--mb-glow-rgb": cardGlow.join(", "),
          "--mb-accent-rgb": cardGlow.join(", "),
          "--mb-accent-ink": inkFor(cardGlow),
        } as CSSProperties;
        const handleClick = (event: MouseEvent<HTMLElement>) => {
          item.onClick?.(event);
          onItemClick?.(item, index);
        };
        const isSelectable = item.selectable ?? selectable;
        const cardProps = {
          ref: (element: HTMLElement | null) => {
            cardRefs.current[index] = element;
          },
          className: `magic-bento__card ${item.className ?? ""}`.trim(),
          "data-clickable": clickable ? "" : undefined,
          "data-selectable": isSelectable ? "" : undefined,
          style: cardStyle,
          onClick: clickable ? handleClick : undefined,
        };

        const body = (
          <>
            {enableSpotlight && <span className="magic-bento__light" aria-hidden="true" />}
            {enableStars && (
              <canvas
                ref={(element) => {
                  starRefs.current[index] = element;
                }}
                className="magic-bento__stars"
                aria-hidden="true"
              />
            )}
            <div className="magic-bento__content">
              {item.content ?? (
                <>
                  {(item.icon || item.label) && (
                    <div className="magic-bento__header">
                      {item.icon && (
                        <span className="magic-bento__icon" aria-hidden="true">
                          {item.icon}
                        </span>
                      )}
                      {item.label && <span className="magic-bento__label">{item.label}</span>}
                    </div>
                  )}
                  {item.visual && <div className="magic-bento__visual">{item.visual}</div>}
                  {(item.title || item.description) && (
                    <div className="magic-bento__text">
                      {item.title && <h3 className="magic-bento__title">{item.title}</h3>}
                      {item.description && <p className="magic-bento__description">{item.description}</p>}
                    </div>
                  )}
                </>
              )}
            </div>
            <span className="magic-bento__rim" aria-hidden="true" />
            <span className="magic-bento__border" aria-hidden="true" />
          </>
        );

        return (
          <div
            key={item.id ?? index}
            ref={(element) => {
              cellRefs.current[index] = element;
            }}
            className="magic-bento__cell"
            style={{
              gridColumn: `span ${Math.min(span, Math.max(1, Math.round(item.colSpan ?? 1)))}`,
              gridRow: `span ${Math.max(1, Math.round(item.rowSpan ?? 1))}`,
            }}
          >
            {clickable ? (
              <div
                {...cardProps}
                role="button"
                tabIndex={0}
                aria-label={item.ariaLabel ?? item.title ?? item.label}
              >
                {body}
              </div>
            ) : (
              <div {...cardProps}>{body}</div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export default MagicBento;
