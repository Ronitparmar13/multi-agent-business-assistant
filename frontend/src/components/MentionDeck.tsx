import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import "./MentionDeck.css";

export type MentionItemType = "agent" | "document" | "dataset" | "person";

export interface MentionItem {
  id: string;
  name: string;
  type: MentionItemType;
  color?: string;
  subtitle?: string;
}

interface MentionDeckProps {
  items: MentionItem[];
  value: string[];
  onChange: (ids: string[], selectedItems: MentionItem[]) => void;
  placeholder?: string;
  ariaLabel?: string;
  maxItems?: number;
  side?: "top" | "bottom";
  showType?: boolean;
  disabled?: boolean;
  className?: string;
  accent?: string;
}

const KIND_LABELS: Record<MentionItemType, string> = {
  agent: "Agent",
  document: "RAG PDF",
  dataset: "Dataset",
  person: "Person",
};

function MentionIcon({ type }: { type: MentionItemType }): ReactNode {
  if (type === "agent") {
    return (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <rect x="4" y="8" width="16" height="11" rx="3" stroke="currentColor" strokeWidth="1.9" />
        <path d="M12 4v4M9 13h.01M15 13h.01M9.5 16h5" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" />
      </svg>
    );
  }
  if (type === "dataset") {
    return (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M4 19h16M7 15v-4M12 15V7M17 15v-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      </svg>
    );
  }
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6Z" stroke="currentColor" strokeWidth="1.9" strokeLinejoin="round" />
      <path d="M14 2v6h6M8 13h8M8 17h5" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" />
    </svg>
  );
}

export function MentionDeck({
  items,
  value,
  onChange,
  placeholder = "Add @context",
  ariaLabel = "Mention agents, datasets, or RAG documents",
  maxItems = 5,
  side = "top",
  showType = true,
  disabled = false,
  className = "",
  accent = "#0f766e",
}: MentionDeckProps) {
  const id = useId();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [index, setIndex] = useState(0);
  const [feedback, setFeedback] = useState("");

  const full = value.length >= maxItems;
  const open = expanded && !disabled && !full;

  const findItems = (ids: string[]) =>
    ids
      .map((key) => items.find((row) => row.id === key))
      .filter((row): row is MentionItem => Boolean(row));

  const term = query.trim().replace(/^@/, "").toLowerCase();
  const matches = items.filter(
    (item) =>
      !value.includes(item.id) &&
      `${item.name} ${item.type} ${item.subtitle ?? ""}`.toLowerCase().includes(term)
  );
  const active = Math.min(index, Math.max(0, matches.length - 1));
  const optionId = (i: number) => `${id}-option-${i}`;

  useEffect(() => {
    if (!open) return;
    const panel = listRef.current;
    const row = panel?.children[active] as HTMLElement | undefined;
    if (!panel || !row) return;
    if (row.offsetTop < panel.scrollTop) {
      panel.scrollTop = row.offsetTop;
    } else if (row.offsetTop + row.offsetHeight > panel.scrollTop + panel.clientHeight) {
      panel.scrollTop = row.offsetTop + row.offsetHeight - panel.clientHeight;
    }
  }, [open, active, term]);

  useEffect(() => {
    if (disabled) setExpanded(false);
  }, [disabled]);

  function edit(text: string) {
    setQuery(text);
    setIndex(0);
    setFeedback("");
  }

  function update(item: MentionItem, remove = false) {
    if (disabled || (!remove && (full || value.includes(item.id)))) return;
    const next = remove ? value.filter((k) => k !== item.id) : [...value, item.id];
    onChange(next, findItems(next));
    edit("");
    setFeedback(`${item.name} ${remove ? "removed" : "added"}`);
    inputRef.current?.focus({ preventScroll: true });
    setExpanded(false);
  }

  function renderBadge(item: MentionItem, compact: boolean) {
    const tint = item.color ?? accent;
    return (
      <span
        className="mention-deck__badge"
        aria-hidden="true"
        style={{
          width: compact ? 22 : 28,
          height: compact ? 22 : 28,
          borderRadius: item.type === "person" ? 99 : compact ? 6 : 8,
          color: tint,
          background: `${tint}1a`,
        }}
      >
        {item.type === "person"
          ? item.name
              .trim()
              .split(/\s+/)
              .slice(0, 2)
              .map((s) => s[0])
              .join("")
              .toUpperCase()
          : <MentionIcon type={item.type} />}
      </span>
    );
  }

  return (
    <div
      className={`mention-deck${className ? ` ${className}` : ""}`}
      data-disabled={disabled}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          setExpanded(false);
        }
      }}
    >
      <div
        className="mention-deck__field"
        onClick={(e) => {
          if (!(e.target as HTMLElement).closest("button")) {
            inputRef.current?.focus();
            setExpanded(true);
          }
        }}
      >
        {findItems(value).map((item) => (
          <button
            type="button"
            className="mention-deck__chip"
            key={item.id}
            disabled={disabled}
            aria-label={`Remove ${item.name}`}
            onClick={() => update(item, true)}
          >
            {renderBadge(item, true)}
            <span className="mention-deck__name" title={item.name}>
              {item.name}
            </span>
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M18 6 6 18M6 6l12 12" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
            </svg>
          </button>
        ))}

        <div className="mention-deck__query">
          {!query && !full && (
            <span className="mention-deck__at" aria-hidden="true">
              @
            </span>
          )}
          <input
            ref={inputRef}
            className="mention-deck__input"
            role="combobox"
            aria-label={ariaLabel}
            disabled={disabled}
            readOnly={full}
            aria-expanded={open}
            aria-controls={open ? id : undefined}
            aria-activedescendant={open && matches.length ? optionId(active) : undefined}
            aria-autocomplete="list"
            autoComplete="off"
            placeholder={full ? "Limit reached" : placeholder}
            value={query}
            onChange={(e) => {
              edit(e.target.value);
              setExpanded(true);
            }}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return;
              if (e.key === "Escape" && open) {
                e.preventDefault();
                e.stopPropagation();
                setExpanded(false);
                return;
              }
              if (e.key === "Backspace" && !query && value.length > 0) {
                const prior = findItems(value).at(-1);
                if (prior) {
                  e.preventDefault();
                  update(prior, true);
                }
                return;
              }
              if (full) return;
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                setExpanded(true);
                const n = matches.length;
                if (n > 0) {
                  setIndex(
                    open
                      ? (active + n + (e.key === "ArrowDown" ? 1 : -1)) % n
                      : e.key === "ArrowDown"
                        ? 0
                        : n - 1
                  );
                }
              }
              if (e.key === "Enter" && open) {
                e.preventDefault();
                if (matches[active]) update(matches[active]);
              }
            }}
          />
          {!full && (
            <button
              type="button"
              className="mention-deck__toggle"
              disabled={disabled}
              aria-label={open ? "Close context menu" : "Show context menu"}
              aria-expanded={open}
              onClick={() => {
                inputRef.current?.focus();
                setExpanded((prev) => !prev);
              }}
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                aria-hidden="true"
                className={`mention-deck__chevron ${open ? "mention-deck__chevron-open" : ""}`}
              >
                <path d="m6 9 6 6 6-6" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          )}
        </div>
      </div>

      {open && (
        <div
          ref={listRef}
          id={id}
          role="listbox"
          aria-label="Available mentions"
          className={`mention-deck__menu ${side === "top" ? "mention-deck__menu-top" : "mention-deck__menu-bottom"}`}
          onMouseDown={(e) => e.preventDefault()}
        >
          {matches.map((item, i) => {
            const isActive = i === active;
            return (
              <div
                key={item.id}
                role="option"
                aria-selected={isActive}
                id={optionId(i)}
                className={`mention-deck__option ${isActive ? "mention-deck__option-active" : ""}`}
                onPointerMove={(e) => {
                  if (e.pointerType === "mouse") setIndex(i);
                }}
                onClick={() => update(item)}
              >
                {renderBadge(item, false)}
                <span className="mention-deck__option-copy">
                  <span className="mention-deck__option-name">{item.name}</span>
                  {item.subtitle && (
                    <span className="mention-deck__option-sub">{item.subtitle}</span>
                  )}
                </span>
                {showType && (
                  <span className="mention-deck__type">{KIND_LABELS[item.type]}</span>
                )}
              </div>
            );
          })}
          {matches.length === 0 && (
            <div className="mention-deck__empty">No matching agents, datasets, or PDFs</div>
          )}
        </div>
      )}

      <span className="mention-deck__sr" role="status">
        {feedback || (open ? `${matches.length} suggestions` : "")}
      </span>
    </div>
  );
}
