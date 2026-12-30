import { useEffect, useId, useRef, useState } from "react";

import "./SourceStack.css";

export interface SourceStackItem {
  publisher: string;
  title: string;
  excerpt?: string;
  meta?: string;
  color?: string;
  href?: string;
}

interface SourceStackProps {
  sources: SourceStackItem[];
  defaultOpen?: boolean;
  label?: string;
  iconSize?: number;
  overlap?: number;
}

const SOURCE_COLORS = ["#0f766e", "#0e7490", "#1d4ed8", "#047857", "#b45309", "#334155"];

export function SourceStack({
  sources,
  defaultOpen = false,
  label = "Sources",
  iconSize = 28,
  overlap = 9,
}: SourceStackProps) {
  const [open, setOpen] = useState(defaultOpen);
  const [active, setActive] = useState(0);
  const [direction, setDirection] = useState<1 | -1>(1);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const id = useId();

  const count = sources.length;
  const index = Math.max(0, Math.min(active, Math.max(0, count - 1)));
  const selected = sources[index];
  const limit = Math.min(3, count);
  const first = Math.max(0, Math.min(index - 1, count - limit));
  const size = Math.max(22, Math.min(iconSize, 36));
  const step = size - Math.min(size * 0.6, Math.max(0, overlap));
  const closedBadgesWidth = size + step * Math.max(0, limit - 1);

  useEffect(() => {
    if (!open) return;
    const node = rootRef.current;
    if (!node) return;
    function onPointerDown(e: PointerEvent) {
      if (!node?.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    node.ownerDocument.addEventListener("pointerdown", onPointerDown);
    return () => node.ownerDocument.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  if (!selected) return null;

  function select(next: number, dir: 1 | -1, focus = false) {
    const target = (count + next) % count;
    if (target === index) return;
    setDirection(dir);
    setActive(target);
    if (focus) {
      requestAnimationFrame(() => {
        const el = rootRef.current?.querySelector(`[data-source-idx="${target}"]`) as HTMLElement | null;
        el?.focus({ preventScroll: true });
      });
    }
  }

  const safeHref =
    selected.href && /^(?:https?:\/\/|\/(?!\/)|#|\.\.?\/)/i.test(selected.href.trim())
      ? selected.href
      : undefined;

  return (
    <div
      ref={rootRef}
      className={`source-stack ${open ? "source-stack--open" : ""}`}
      style={
        {
          "--ss-size": `${size}px`,
        } as React.CSSProperties
      }
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.preventDefault();
          setOpen(false);
          triggerRef.current?.focus();
          return;
        }
        if (!open || !["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
        e.preventDefault();
        const dir: 1 | -1 = e.key === "ArrowRight" || e.key === "End" ? 1 : -1;
        const target = e.key === "Home" ? 0 : e.key === "End" ? count - 1 : index + dir;
        select(target, dir, (e.target as HTMLElement).hasAttribute("data-source-idx"));
      }}
    >
      <div className={`source-stack__panel ${open ? "source-stack__panel--open" : ""}`}>
        <div className="source-stack__bar">
          <button
            ref={triggerRef}
            type="button"
            className="source-stack__tap source-stack__toggle"
            aria-expanded={open}
            aria-controls={id}
            aria-label={open ? "Collapse sources" : `${count} ${label}`}
            onClick={() => setOpen((v) => !v)}
          >
            <span
              className={`source-stack__label ${open ? "source-stack__label--hidden" : ""}`}
              style={{ paddingLeft: closedBadgesWidth + 12 }}
              aria-hidden={open}
            >
              {count} {label}
            </span>
            <span className={`source-stack__collapse ${open ? "source-stack__collapse--open" : ""}`}>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path d="m6 9 6 6 6-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
          </button>

          {sources.slice(first, first + limit).map((src, i) => {
            const n = first + i;
            const chosen = n === index;
            const badgeBg = src.color ?? SOURCE_COLORS[n % SOURCE_COLORS.length];
            const tx = i * (open ? size + 8 : step);
            return (
              <button
                type="button"
                key={`${src.publisher}-${n}`}
                data-source-idx={n}
                className={`source-stack__tap source-stack__mark ${
                  open && !chosen ? "source-stack__mark--dim" : ""
                }`}
                aria-label={src.publisher}
                aria-hidden={!open}
                disabled={!open}
                tabIndex={chosen && open ? 0 : -1}
                aria-pressed={chosen}
                style={{
                  zIndex: limit - i,
                  transform: `translateX(${tx}px) scale(${open && !chosen ? 0.9 : 1})`,
                  pointerEvents: open ? "auto" : "none",
                }}
                onClick={() => select(n, n > index ? 1 : -1)}
              >
                <span className="source-stack__icon" style={{ background: badgeBg }} aria-hidden="true">
                  {src.publisher.slice(0, 1).toUpperCase()}
                </span>
                <span
                  className="source-stack__active"
                  style={{ transform: `scaleX(${open && chosen ? 1 : 0})` }}
                  aria-hidden="true"
                />
              </button>
            );
          })}

          <div
            className={`source-stack__navigation ${open && count > 1 ? "source-stack__navigation--visible" : ""}`}
            aria-hidden={!open || count <= 1}
          >
            <button
              type="button"
              className="source-stack__tap source-stack__arrow"
              aria-label="Previous source"
              tabIndex={open && count > 1 ? 0 : -1}
              onClick={() => select(index - 1, -1)}
            >
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path d="m15 18-6-6 6-6" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
            <button
              type="button"
              className="source-stack__tap source-stack__arrow"
              aria-label="Next source"
              tabIndex={open && count > 1 ? 0 : -1}
              onClick={() => select(index + 1, 1)}
            >
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path d="m9 18 6-6-6-6" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
        </div>

        <div id={id} className={`source-stack__clip ${open ? "source-stack__clip--open" : ""}`} aria-hidden={!open}>
          <div className="source-stack__body">
            <div className="source-stack__page">
              {safeHref ? (
                <a
                  href={safeHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="source-stack__card"
                  aria-live="polite"
                >
                  <div
                    key={index}
                    className={`source-stack__slide ${direction > 0 ? "source-stack__slide--next" : "source-stack__slide--prev"}`}
                  >
                    <div className="source-stack__meta">
                      <span>{selected.publisher}</span>
                      <span>
                        {index + 1} / {count}
                      </span>
                    </div>
                    <div className="source-stack__headline">
                      <span>{selected.title}</span>
                      {selected.meta && <span className="source-stack__page-pill">{selected.meta}</span>}
                    </div>
                    {selected.excerpt && <p className="source-stack__excerpt">{selected.excerpt}</p>}
                  </div>
                </a>
              ) : (
                <div className="source-stack__card" aria-live="polite">
                  <div
                    key={index}
                    className={`source-stack__slide ${direction > 0 ? "source-stack__slide--next" : "source-stack__slide--prev"}`}
                  >
                    <div className="source-stack__meta">
                      <span>{selected.publisher}</span>
                      <span>
                        {index + 1} / {count}
                      </span>
                    </div>
                    <div className="source-stack__headline">
                      <span>{selected.title}</span>
                      {selected.meta && <span className="source-stack__page-pill">{selected.meta}</span>}
                    </div>
                    {selected.excerpt && <p className="source-stack__excerpt">{selected.excerpt}</p>}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
