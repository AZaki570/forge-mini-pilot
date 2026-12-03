import type { CSSProperties } from "react";
import { useSyncExternalStore } from "react";
import type { HlClass } from "./highlight";

export interface CodeTheme {
  id: string;
  label: string;
  dark: boolean;
  background: string;
  foreground: string;
  /** Gutter, captions and other quiet text on the code surface. */
  muted: string;
  border: string;
  /** Button fill on the surface, and its hover. */
  button: string;
  buttonHover: string;
  selection: string;
  colors: Record<Exclude<HlClass, "plain">, string>;
}

const t = (
  id: string,
  label: string,
  dark: boolean,
  background: string,
  foreground: string,
  muted: string,
  selection: string,
  colors: CodeTheme["colors"],
): CodeTheme => ({
  id,
  label,
  dark,
  background,
  foreground,
  muted,
  selection,
  border: dark ? "rgba(255,255,255,0.12)" : "rgba(27,31,36,0.15)",
  button: dark ? "rgba(255,255,255,0.10)" : "rgba(27,31,36,0.07)",
  buttonHover: dark ? "rgba(255,255,255,0.20)" : "rgba(27,31,36,0.14)",
  colors,
});

export const CODE_THEMES: CodeTheme[] = [
  t("dark-plus", "Dark+", true, "#1e1e1e", "#d4d4d4", "#858585", "rgba(38,79,120,0.7)", {
    keyword: "#569cd6", control: "#c586c0", function: "#dcdcaa", type: "#4ec9b0", constant: "#569cd6",
    string: "#ce9178", number: "#b5cea8", comment: "#6a9955", variable: "#9cdcfe", operator: "#d4d4d4",
  }),
  t("github-light", "GitHub Light", false, "#ffffff", "#24292f", "#6e7781", "rgba(180,215,255,0.6)", {
    keyword: "#cf222e", control: "#cf222e", function: "#8250df", type: "#953800", constant: "#0550ae",
    string: "#0a3069", number: "#0550ae", comment: "#6e7781", variable: "#24292f", operator: "#24292f",
  }),
];

export const DEFAULT_THEME_ID = "dark-plus";
const STORAGE_KEY = "securequery.codeTheme";

export function themeById(id: string | null | undefined): CodeTheme {
  return CODE_THEMES.find((th) => th.id === id) ?? CODE_THEMES[0]!;
}

/** Colour for a token class on a theme (plain text uses the foreground). */
export function tokenColor(theme: CodeTheme, cls: HlClass): string {
  return cls === "plain" ? theme.foreground : theme.colors[cls];
}

/** CSS variables a code surface exposes so headers and buttons follow the theme. */
export function surfaceStyle(theme: CodeTheme): CSSProperties {
  return {
    background: theme.background,
    color: theme.foreground,
    ["--code-fg" as string]: theme.foreground,
    ["--code-muted" as string]: theme.muted,
    ["--code-border" as string]: theme.border,
    ["--code-btn" as string]: theme.button,
    ["--code-btn-hover" as string]: theme.buttonHover,
  };
}

// ---- tiny shared store: one choice for every code surface, remembered per browser ----

let current = DEFAULT_THEME_ID;
let loaded = false;
const listeners = new Set<() => void>();

function load() {
  if (loaded || typeof window === "undefined") return;
  loaded = true;
  try {
    current = themeById(window.localStorage.getItem(STORAGE_KEY)).id;
  } catch {
    /* storage unavailable: keep the default */
  }
}

export function setCodeTheme(id: string) {
  current = themeById(id).id;
  try {
    window.localStorage.setItem(STORAGE_KEY, current);
  } catch {
    /* ignore */
  }
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useCodeTheme(): CodeTheme {
  const id = useSyncExternalStore(
    subscribe,
    () => {
      load();
      return current;
    },
    () => DEFAULT_THEME_ID,
  );
  return themeById(id);
}
