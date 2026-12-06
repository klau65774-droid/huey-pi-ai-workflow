import { Activity, Cpu, GitBranch, Moon, ShieldCheck, Sun } from "lucide-react";
import { useCallback, useLayoutEffect, useRef, useState } from "react";

export type ConsoleTabId = "inspector" | "lab" | "security" | "benchmarks";

interface HeaderNavProps {
  activeTab: ConsoleTabId;
  onSelectTab: (tab: ConsoleTabId) => void;
  resolvedTheme: "light" | "dark";
  onToggleTheme: () => void;
}

const TABS: Array<{ id: ConsoleTabId; label: string; icon: typeof GitBranch }> = [
  { id: "inspector", label: "Inspector", icon: GitBranch },
  { id: "lab", label: "Lab", icon: Cpu },
  { id: "security", label: "Security", icon: ShieldCheck },
  { id: "benchmarks", label: "Benchmarks", icon: Activity },
];

export function HeaderNav({ activeTab, onSelectTab, resolvedTheme, onToggleTheme }: HeaderNavProps) {
  const tablistRef = useRef<HTMLDivElement | null>(null);
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const [glider, setGlider] = useState<{ left: number; width: number; ready: boolean }>({
    left: 0,
    width: 0,
    ready: false,
  });

  const syncGlider = useCallback(() => {
    const activeEl = tabRefs.current[activeTab];
    if (!activeEl) return;
    setGlider({
      left: activeEl.offsetLeft,
      width: activeEl.offsetWidth,
      ready: activeEl.offsetWidth > 0,
    });
  }, [activeTab]);

  useLayoutEffect(() => {
    syncGlider();
    const listEl = tablistRef.current;
    if (!listEl || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => syncGlider());
    ro.observe(listEl);
    return () => ro.disconnect();
  }, [syncGlider]);

  const selectAndScroll = (next: ConsoleTabId, focus = false) => {
    onSelectTab(next);
    const el = tabRefs.current[next];
    if (el) {
      if (focus) el.focus();
      if (typeof el.scrollIntoView === "function") {
        el.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const idx = TABS.findIndex((t) => t.id === activeTab);
    if (idx < 0) return;
    if (event.key === "ArrowRight") {
      event.preventDefault();
      selectAndScroll(TABS[(idx + 1) % TABS.length].id, true);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      selectAndScroll(TABS[(idx - 1 + TABS.length) % TABS.length].id, true);
    } else if (event.key === "Home") {
      event.preventDefault();
      selectAndScroll(TABS[0].id, true);
    } else if (event.key === "End") {
      event.preventDefault();
      selectAndScroll(TABS[TABS.length - 1].id, true);
    }
  };

  return (
    <header className="top-header">
      <div className="top-header-inner">
        <div className="brand-group">
          <span className="brand-emblem" aria-hidden="true">
            <Cpu size={16} strokeWidth={2.1} />
          </span>
          <div className="brand-stack">
            <h1 className="brand-title">Huey Pi</h1>
            <span className="brand-subtitle">Pi 4B · 4 GB RAM</span>
          </div>
        </div>

        <div className="nav-center">
          <div
            ref={tablistRef}
            role="tablist"
            aria-label="Console views"
            className="tablist"
            data-glider={glider.ready ? "ready" : undefined}
            onKeyDown={handleKeyDown}
          >
            {glider.ready && (
              <span
                className="tab-glider"
                aria-hidden="true"
                style={{
                  transform: `translate3d(${glider.left}px, 0, 0)`,
                  width: `${glider.width}px`,
                }}
              />
            )}
            {TABS.map((tab) => {
              const Icon = tab.icon;
              const selected = activeTab === tab.id;
              return (
                <button
                  key={`nav-tab-${tab.id}`}
                  ref={(node) => {
                    tabRefs.current[tab.id] = node;
                  }}
                  id={`tab-${tab.id}`}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  tabIndex={selected ? 0 : -1}
                  className="tab-btn"
                  onClick={() => selectAndScroll(tab.id)}
                >
                  <Icon size={14} strokeWidth={2} className="tab-icon" aria-hidden="true" />
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="header-end">
          <button
            type="button"
            className="theme-toggle"
            onClick={onToggleTheme}
            aria-label={resolvedTheme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            title={resolvedTheme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
          >
            <span className="theme-icon-slot" aria-hidden="true">
              {resolvedTheme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
            </span>
          </button>
        </div>
      </div>
    </header>
  );
}
