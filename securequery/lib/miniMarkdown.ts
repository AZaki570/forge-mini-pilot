/**
 * The few Markdown pieces a language model uses in a plain answer: **bold**, *italic*, `code`, bullet and numbered lists
 * (one level of nesting) and paragraphs. Parsed to plain data and drawn as React elements, so no raw HTML is ever inserted.
 */
export type Inline = { kind: "text" | "bold" | "italic" | "code"; text: string };
export type ListItem = { inline: Inline[]; sub: Inline[][] };
export type Block =
  | { type: "p"; inline: Inline[] }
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
  for (const raw of (text ?? "").replace(/\r\n/g, "\n").split("\n")) {
    const line = raw.replace(/\s+$/, "");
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
