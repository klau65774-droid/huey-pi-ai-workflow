import { useCallback, useEffect, useState } from "react";

type ResolvedScheme = "light" | "dark";
type StoredScheme = "light" | "dark" | null;

const STORAGE_KEY = "color-scheme";

function readStoredScheme(): StoredScheme {
  try {
    const val = localStorage.getItem(STORAGE_KEY);
    return val === "light" || val === "dark" ? val : null;
  } catch {
    return null;
  }
}

function readSystemScheme(): ResolvedScheme {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return "light";
  }
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function syncMetaTag(stored: StoredScheme): void {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) {
    meta.setAttribute("content", stored ?? "light dark");
  }
}

export function useTheme(): { resolved: ResolvedScheme; toggle: () => void } {
  const [stored, setStored] = useState<StoredScheme>(() => readStoredScheme());
  const [system, setSystem] = useState<ResolvedScheme>(() => readSystemScheme());

  const resolved: ResolvedScheme = stored ?? system;

  useEffect(() => {
    syncMetaTag(stored);
  }, [stored]);

  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    // Never remove a stored override when system changes to match it (dark-mode-toggle rule)
    const onChange = (event: MediaQueryListEvent) => {
      setSystem(event.matches ? "dark" : "light");
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key !== STORAGE_KEY && event.key !== null) return;
      try {
        if (event.storageArea === window.localStorage) setStored(readStoredScheme());
      } catch {
        // The active theme is still reflected in the meta element.
      }
    };
    mq?.addEventListener("change", onChange);
    setSystem(readSystemScheme());
    window.addEventListener("storage", onStorage);
    return () => {
      mq?.removeEventListener("change", onChange);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  const toggle = useCallback(() => {
    const currentSystem = readSystemScheme();
    const currentRendered: ResolvedScheme = stored ?? currentSystem;
    const target: ResolvedScheme = currentRendered === "dark" ? "light" : "dark";
    // Check divergence ONLY at storage time
    const nextStored: StoredScheme = target === currentSystem ? null : target;
    setStored(nextStored);
    syncMetaTag(nextStored);
    try {
      if (nextStored === null) {
        localStorage.removeItem(STORAGE_KEY);
      } else {
        localStorage.setItem(STORAGE_KEY, nextStored);
      }
    } catch {
      /* theme still applied via <meta> even if storage is blocked */
    }
  }, [stored]);

  return { resolved, toggle };
}
