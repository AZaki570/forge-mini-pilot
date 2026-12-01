/**
 * The few Markdown pieces a language model uses in a plain answer: **bold**, *italic*, `code`, bullet and numbered lists
 * (one level of nesting) and paragraphs. Parsed to plain data and drawn as React elements, so no raw HTML is ever inserted.
 */
export type Inline = { kind: "text" | "bold" | "italic" | "code"; text: string };
export type ListItem = { inline: Inline[]; sub: Inline[][] };
export type Align = "left" | "right" | "center";
export type Block =
  | { type: "p"; inline: Inline[] }
  | { type: "table"; header: Inline[][]; rows: Inline[][][]; align: Align[] }
  | { type: "ul" | "ol"; items: ListItem[] };

const INLINE = /(\*\*[^*]+?\*\*|`[^`]+?`|(?<![*\w])\*[^*\s][^*]*?\*(?![*\w]))/g;

export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    const token = match[0];
    const at = match.index ?? 0;
    if (at > last) out.push({ kind: "text", text: text.slice(last, at) });
    if (token.startsWith("**")) {
      // "**`code`**": bold around code reads as code
      const inner = token.slice(2, -2);
      out.push(inner.startsWith("`") && inner.endsWith("`") ? { kind: "code", text: inner.slice(1, -1) } : { kind: "bold", text: inner });
    } else if (token.startsWith("`")) out.push({ kind: "code", text: token.slice(1, -1) });
    else out.push({ kind: "italic", text: token.slice(1, -1) });
    last = at + token.length;
  }
  if (last < text.length) out.push({ kind: "text", text: text.slice(last) });
  return out.length ? out : [{ kind: "text", text }];
}

const BULLET = /^(\s*)[*\-•]\s+(.*)$/;
const NUMBERED = /^(\s*)\d+[.)]\s+(.*)$/;

const SEPARATOR_CELL = /^\s*:?-{2,}:?\s*$/;

function splitRow(line: string): string[] {
  const body = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return body.split(/(?<!\\)\|/).map((cell) => cell.replace(/\\\|/g, "|").trim());
}

/** A pipe table: a header row, a separator row (---, :---:) and the body rows; null when the lines are not a table. */
function parseTable(lines: string[]): Block | null {
  if (lines.length < 2) return null;
  const header = splitRow(lines[0]!);
  const separator = splitRow(lines[1]!);
  if (header.length < 2 || separator.length !== header.length || !separator.every((cell) => SEPARATOR_CELL.test(cell))) return null;
  const align: Align[] = separator.map((cell) =>
    cell.startsWith(":") && cell.endsWith(":") ? "center" : cell.endsWith(":") ? "right" : "left",
  );
  const rows = lines.slice(2).map((line) => {
    const cells = splitRow(line);
    while (cells.length < header.length) cells.push("");
    return cells.slice(0, header.length).map(parseInline);
  });
  return { type: "table", header: header.map(parseInline), rows, align };
}

export function parseBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length) blocks.push({ type: "p", inline: parseInline(paragraph.join(" ")) });
    paragraph = [];
  };
  let list: { type: "ul" | "ol"; items: ListItem[] } | null = null;
  const close = () => {
    if (list) blocks.push(list);
    list = null;
  };
  const lines = (text ?? "").replace(/\r\n/g, "\n").split("\n");
  for (let n = 0; n < lines.length; n++) {
    const line = lines[n]!.replace(/\s+$/, "");
    if (line.trimStart().startsWith("|")) {
      const rows: string[] = [];
      let end = n;
      while (end < lines.length && lines[end]!.trimStart().startsWith("|")) rows.push(lines[end++]!);
      const table = parseTable(rows);
      if (table) {
        flush();
        close();
        blocks.push(table);
        n = end - 1;
        continue;
      }
    }
    if (!line.trim()) {
      flush();
      close();
      continue;
    }
    const heading = /^#{1,6}\s+(.*)$/.exec(line);
    if (heading) {
      flush();
      close();
      blocks.push({ type: "p", inline: [{ kind: "bold", text: heading[1]! }] });
      continue;
    }
    const numbered = NUMBERED.exec(line);
    const bullet = numbered ? null : BULLET.exec(line);
    if (numbered || bullet) {
      flush();
      const match = (numbered ?? bullet)!;
      const indented = match[1]!.length >= 2;
      const inline = parseInline(match[2]!);
      if (indented && list && list.items.length > 0) {
        list.items[list.items.length - 1]!.sub.push(inline); // a nested bullet belongs to the item above it
        continue;
      }
      const type = numbered ? "ol" : "ul";
      if (!list || list.type !== type) {
        close();
        list = { type, items: [] };
      }
      list.items.push({ inline, sub: [] });
      continue;
    }
    close();
    paragraph.push(line.trim());
  }
  flush();
  close();
  return blocks;
}
