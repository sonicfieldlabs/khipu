/** Light, Dark or System (DESIGN.md §2, §11). System is the absence of a stored choice. */
import { useSyncExternalStore } from "react";
export type ThemePreference = "light" | "dark" | "system";

const KEY = "khipu.theme";
const EVENT = "khipu-theme";
let applied: ThemePreference | null = null;
let observers = 0;
let stopObserving: (() => void) | null = null;

function storedTheme(): ThemePreference {
  try {
    const stored = localStorage.getItem(KEY);
    return stored === "light" || stored === "dark" ? stored : "system";
  } catch {
    return applied ?? "system";
  }
}

export const readTheme = () => applied ?? storedTheme();

/** The theme in effect, after System is resolved against the operating system. */
export function effectiveTheme(): "light" | "dark" {
  const chosen = readTheme();
  if (chosen !== "system") return chosen;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(preference: ThemePreference) {
  applied = preference;
  const root = document.documentElement;
  if (preference === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", preference);
  const meta = document.querySelector<HTMLMetaElement>(
    'meta[name="theme-color"]',
  );
  if (meta)
    meta.content = getComputedStyle(root).getPropertyValue("--bg").trim();
  window.dispatchEvent(new Event(EVENT));
}

export function storeTheme(preference: ThemePreference) {
  try {
    if (preference === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, preference);
  } catch {
    // The choice still applies to this page when storage is blocked.
  }
  applyTheme(preference);
}

/** Calls back whenever the effective theme may have changed: a choice, another tab, the system. */
export function subscribeTheme(callback: () => void) {
  if (observers++ === 0) {
    const media = matchMedia("(prefers-color-scheme: dark)");
    const system = () => applyTheme(readTheme());
    const storage = (event: StorageEvent) => {
      if (event.key === KEY || event.key === null) applyTheme(storedTheme());
    };
    window.addEventListener("storage", storage);
    media.addEventListener("change", system);
    stopObserving = () => {
      window.removeEventListener("storage", storage);
      media.removeEventListener("change", system);
    };
  }
  window.addEventListener(EVENT, callback);
  return () => {
    window.removeEventListener(EVENT, callback);
    if (--observers === 0) {
      stopObserving?.();
      stopObserving = null;
    }
  };
}

export function useThemePreference() {
  return useSyncExternalStore(subscribeTheme, readTheme, () => "system");
}

/** A token's current value, for canvas and SVG code that cannot read var() itself. */
export function token(name: string) {
  return getComputedStyle(document.documentElement)
    .getPropertyValue(`--${name}`)
    .trim();
}
