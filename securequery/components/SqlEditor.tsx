"use client";

import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap, type Completion } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { PostgreSQL, sql } from "@codemirror/lang-sql";
import { bracketMatching, HighlightStyle, StreamLanguage, syntaxHighlighting } from "@codemirror/language";
import { Compartment, EditorState, Prec } from "@codemirror/state";
import { drawSelection, EditorView, highlightActiveLine, keymap, lineNumbers, placeholder } from "@codemirror/view";
import { tags as t } from "@lezer/highlight";
import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import { useCodeTheme, type CodeTheme } from "@/lib/codeThemes";
import { pythonParser } from "@/lib/pythonSandboxHighlight";
import type { SandboxSchema } from "@/lib/sandbox";

export interface SqlEditorHandle {
  /** Inserts text at the cursor (replacing any selection) and refocuses the editor. */
  insert: (text: string) => void;
  focus: () => void;
}

const SIMPLE_IDENT = /^[a-z_][a-z0-9_]*$/;
/** DuckDB folds unquoted names to case-insensitive, so only unusual names need quotes. */
export function quoteIdentifier(name: string): string {
  return SIMPLE_IDENT.test(name) ? name : `"${name.replace(/"/g, '""')}"`;
}

export type EditorLanguage = "sql" | "python";

function languageFor(schema: SandboxSchema | null, language: EditorLanguage) {
  if (language === "python") return StreamLanguage.define(pythonParser);
  const columns: Completion[] = (schema?.columns ?? []).map((c) => ({
    label: c.name,
    apply: quoteIdentifier(c.name),
    type: "property",
    detail: c.type.toLowerCase(),
    info: c.description ?? undefined,
  }));
  return sql({
    dialect: PostgreSQL,
    upperCaseKeywords: true,
    schema: schema ? { [schema.table_name]: columns } : undefined,
    defaultTable: schema?.table_name,
  });
}

/** CodeMirror extensions (chrome + syntax colours) for one theme. */
function themeExtensions(th: CodeTheme) {
  const c = th.colors;
  const chrome = EditorView.theme(
    {
      "&": { backgroundColor: th.background, color: th.foreground, fontSize: "13px", height: "100%" },
      "&.cm-focused": { outline: "2px solid #007fd4", outlineOffset: "-2px" },
      ".cm-scroller": { fontFamily: "var(--font-plex-mono), ui-monospace, monospace", lineHeight: "1.7" },
      ".cm-content": { caretColor: th.foreground, padding: "10px 0" },
      ".cm-gutters": { backgroundColor: th.background, color: th.muted, border: "none" },
      ".cm-activeLine": { backgroundColor: th.dark ? "rgba(255,255,255,0.05)" : "rgba(27,31,36,0.05)" },
      ".cm-activeLineGutter": { backgroundColor: "transparent", color: th.foreground },
      ".cm-cursor": { borderLeftColor: th.foreground },
      "&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection": {
        backgroundColor: th.selection,
      },
      ".cm-placeholder": { color: th.muted },
      ".cm-matchingBracket": { backgroundColor: th.selection, outline: `1px solid ${th.muted}`, color: "inherit" },
      ".cm-tooltip": {
        backgroundColor: th.background,
        color: th.foreground,
        border: `1px solid ${th.border}`,
        borderRadius: "6px",
        overflow: "hidden",
      },
      ".cm-tooltip.cm-tooltip-autocomplete > ul": {
        fontFamily: "var(--font-plex-mono), ui-monospace, monospace",
        fontSize: "12.5px",
      },
      ".cm-tooltip-autocomplete ul li[aria-selected]": { backgroundColor: th.selection, color: th.foreground },
      ".cm-completionDetail": { color: th.muted, fontStyle: "normal", marginLeft: "0.8em" },
      ".cm-completionInfo": { backgroundColor: th.background, color: th.foreground, border: `1px solid ${th.border}` },
    },
    { dark: th.dark },
  );
  const syntax = syntaxHighlighting(
    HighlightStyle.define([
      { tag: [t.keyword, t.modifier], color: c.keyword },
      { tag: [t.operatorKeyword, t.controlKeyword], color: c.control },
      { tag: [t.string, t.special(t.string)], color: c.string },
      { tag: [t.number], color: c.number },
      { tag: [t.bool, t.null, t.atom], color: c.constant },
      { tag: [t.comment, t.lineComment, t.blockComment], color: c.comment, fontStyle: "italic" },
      { tag: [t.typeName, t.className], color: c.type },
      { tag: [t.standard(t.name), t.function(t.variableName), t.function(t.propertyName)], color: c.function },
      { tag: [t.name, t.variableName, t.propertyName, t.special(t.name)], color: c.variable },
      { tag: [t.punctuation, t.operator, t.separator, t.paren, t.squareBracket], color: c.operator },
    ]),
  );
  return [chrome, syntax];
}

export const SqlEditor = forwardRef<
  SqlEditorHandle,
  {
    value: string;
    onChange: (value: string) => void;
    onRun: (text: string) => void;
    onFormat: (text: string) => void;
    schema: SandboxSchema | null;
    /** Fixed for the life of the component: remount (change `key`) to switch language. */
    language?: EditorLanguage;
  }
>(function SqlEditor({ value, onChange, onRun, onFormat, schema, language = "sql" }, ref) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const languageSlot = useRef(new Compartment());
  const look = useRef(new Compartment());
  const codeTheme = useCodeTheme();
  // Latest callbacks, read from inside editor keybindings so the editor is created once.
  const cb = useRef({ onChange, onRun, onFormat });
  useEffect(() => {
    cb.current = { onChange, onRun, onFormat };
  });
  const initial = useRef({ value, schema, theme: codeTheme, language });

  useEffect(() => {
    if (!host.current) return;
    const editor = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: initial.current.value,
        extensions: [
          lineNumbers(),
          history(),
          drawSelection(),
          EditorView.lineWrapping,
          highlightActiveLine(),
          bracketMatching(),
          closeBrackets(),
          autocompletion({ icons: false }),
          languageSlot.current.of(languageFor(initial.current.schema, initial.current.language)),
          placeholder(initial.current.language === "python" ? "result = patients.describe()" : "SELECT … FROM patients"),
          look.current.of(themeExtensions(initial.current.theme)),
          Prec.highest(
            keymap.of([
              { key: "Mod-Enter", run: (v) => (cb.current.onRun(v.state.doc.toString()), true) },
              { key: "Shift-Alt-f", run: (v) => (cb.current.onFormat(v.state.doc.toString()), true) },
            ]),
          ),
          keymap.of([...closeBracketsKeymap, ...completionKeymap, ...historyKeymap, ...defaultKeymap]),
          EditorView.contentAttributes.of({
            "aria-label": `${initial.current.language === "python" ? "Python" : "SQL"} editor. Press Command or Control plus Enter to run.`,
            spellcheck: "false",
            autocapitalize: "off",
            autocorrect: "off",
          }),
          EditorView.updateListener.of((u) => {
            if (u.docChanged) cb.current.onChange(u.state.doc.toString());
          }),
        ],
      }),
    });
    view.current = editor;
    return () => {
      editor.destroy();
      view.current = null;
    };
  }, []);

  // Parent-driven changes (history click, format, handoff). Typing echoes back equal, so skipped.
  useEffect(() => {
    const editor = view.current;
    if (editor && editor.state.doc.toString() !== value) {
      editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: value } });
    }
  }, [value]);

  useEffect(() => {
    view.current?.dispatch({ effects: languageSlot.current.reconfigure(languageFor(schema, initial.current.language)) });
  }, [schema]);

  useEffect(() => {
    view.current?.dispatch({ effects: look.current.reconfigure(themeExtensions(codeTheme)) });
  }, [codeTheme]);

  useImperativeHandle(ref, () => ({
    insert(text) {
      const editor = view.current;
      if (!editor) return;
      const { from, to } = editor.state.selection.main;
      editor.dispatch({
        changes: { from, to, insert: text },
        selection: { anchor: from + text.length },
        scrollIntoView: true,
      });
      editor.focus();
    },
    focus() {
      view.current?.focus();
    },
  }));

  return <div ref={host} className="h-full min-h-0 overflow-hidden [&_.cm-editor]:h-full" />;
});
