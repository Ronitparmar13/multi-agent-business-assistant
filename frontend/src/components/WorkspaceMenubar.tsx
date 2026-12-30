import { type KeyboardEvent, type ReactNode } from "react";

export interface WorkspaceMenuItem<T extends string> {
  id: T;
  label: string;
  badge?: string | number;
  badgeTone?: "neutral" | "warn" | "ok" | "accent";
  icon?: ReactNode;
}

interface WorkspaceMenubarProps<T extends string> {
  items: Array<WorkspaceMenuItem<T>>;
  activeId: T;
  onChange: (id: T) => void;
  ariaLabel: string;
  trailing?: ReactNode;
}

/**
 * Shared top menubar dividing agent workspaces into focused views.
 */
export function WorkspaceMenubar<T extends string>({
  items,
  activeId,
  onChange,
  ariaLabel,
  trailing,
}: WorkspaceMenubarProps<T>) {
  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const count = items.length;
    if (count === 0) return;
    let nextIndex = -1;
    if (event.key === "ArrowRight") nextIndex = (index + 1) % count;
    else if (event.key === "ArrowLeft") nextIndex = (index - 1 + count) % count;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = count - 1;
    if (nextIndex === -1) return;
    event.preventDefault();
    const target = items[nextIndex];
    if (target) {
      onChange(target.id);
      const button = event.currentTarget.parentElement?.querySelector<HTMLButtonElement>(
        `[data-menu-id="${target.id}"]`
      );
      button?.focus();
    }
  }

  return (
    <div className="workspace-menubar">
      <div className="workspace-menubar__tabs" role="tablist" aria-label={ariaLabel}>
        {items.map((item, idx) => {
          const isActive = item.id === activeId;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              data-menu-id={item.id}
              aria-selected={isActive}
              tabIndex={isActive ? 0 : -1}
              className={`workspace-menubar__tab ${isActive ? "workspace-menubar__tab--active" : ""}`}
              onClick={() => onChange(item.id)}
              onKeyDown={(event) => handleKeyDown(event, idx)}
            >
              {item.icon && (
                <span className="workspace-menubar__icon" aria-hidden="true">
                  {item.icon}
                </span>
              )}
              <span className="workspace-menubar__label">{item.label}</span>
              {item.badge !== undefined && (
                <span
                  className={`workspace-menubar__badge workspace-menubar__badge--${item.badgeTone ?? "neutral"}`}
                >
                  {item.badge}
                </span>
              )}
            </button>
          );
        })}
      </div>
      {trailing && <div className="workspace-menubar__trailing">{trailing}</div>}
    </div>
  );
}
