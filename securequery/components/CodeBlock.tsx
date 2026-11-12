"use client";

import { useMemo } from "react";
import { CODE_THEMES, setCodeTheme, tokenColor, useCodeTheme } from "@/lib/codeThemes";
import { highlightPython, highlightSql } from "@/lib/highlight";

export type CodeLanguage = "sql" | "python";

/** Syntax-coloured, read-only code surface (IDE-style theme from `lib/highlight`). */
export function CodeBlock({
  language,
  code,
  ariaLabel,
  className = "max-h-[480px]",
  numbered = false,
}: {
  language: CodeLanguage;
  code: string;
  ariaLabel: string;
  className?: string;
  numbered?: boolean;
}) {
  const theme = useCodeTheme();
  const lines = useMemo(() => (language === "python" ? highlightPython(code) : highlightSql(code)), [language, code]);

  return (
    <pre
      translate="no"
      tabIndex={0}
      aria-label={`${ariaLabel} (${language})`}
      style={{ background: theme.background, color: theme.foreground }}
      className={`overflow-auto p-4 font-mono text-[12.5px] leading-[1.65] ${className}`}
    >
      <code>
        {lines.map((line, i) => (
          <div key={i} className="flex">
            {numbered && (
              <span aria-hidden style={{ color: theme.muted }} className="mr-4 w-6 shrink-0 select-none text-right tabular-nums">
                {i + 1}
              </span>
            )}
            <span className="whitespace-pre">
              {line.length === 0
                ? " "
                : line.map((t, j) => (
                    <span key={j} style={{ color: tokenColor(theme, t.cls), fontStyle: t.cls === "comment" ? "italic" : undefined }}>
                      {t.text}
                    </span>
                  ))}
            </span>
          </div>
        ))}
      </code>
    </pre>
  );
}

/**
 * Theme dropdown. The choice is shared by every code surface and remembered in this browser.
 * `onSurface` styles it for a themed header; otherwise it matches the light app chrome.
 */
export function ThemePicker({ onSurface = false }: { onSurface?: boolean }) {
  const theme = useCodeTheme();
  return (
    <label className={`inline-flex items-center gap-1.5 text-[12px] ${onSurface ? "text-[var(--code-muted)]" : "text-[#6b6875]"}`}>
      <span>Theme</span>
      <select
        value={theme.id}
        onChange={(e) => setCodeTheme(e.target.value)}
        className={
          onSurface
            ? "rounded-md border border-[var(--code-border)] bg-[var(--code-btn)] px-1.5 py-1 text-[12px] font-semibold text-[var(--code-fg)]"
            : "rounded-md border border-[#d4d0dd] bg-white px-1.5 py-1 text-[12px] font-semibold text-[#3d3a45]"
        }
      >
        {CODE_THEMES.map((th) => (
          <option key={th.id} value={th.id} className="text-[#1c1a22]">
            {th.label}
          </option>
        ))}
      </select>
    </label>
  );
}
