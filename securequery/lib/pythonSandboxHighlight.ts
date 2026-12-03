import type { StreamParser } from "@codemirror/language";

const KEYWORDS = new Set(
  "and as assert break continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with".split(" "),
);
const ATOMS = new Set(["True", "False", "None"]);
const PROVIDED = new Set(["patients", "dictionary", "sql", "result", "fig"]);

interface State {
  triple: string | null;
}

function endTriple(stream: Parameters<StreamParser<State>["token"]>[0], state: State): "string" {
  const quote = state.triple!;
  while (!stream.eol()) {
    if (stream.match(quote)) {
      state.triple = null;
      return "string";
    }
    if (stream.peek() === "\\") stream.next();
    stream.next();
  }
  return "string";
}

/** A small tokenizer for the editor. Highlighting only: the server validates everything it runs. */
export const pythonParser: StreamParser<State> = {
  name: "python",
  startState: () => ({ triple: null }),
  languageData: { commentTokens: { line: "#" }, closeBrackets: { brackets: ["(", "[", "{", "'", '"'] } },
  token(stream, state) {
    if (state.triple) return endTriple(stream, state);
    if (stream.eatSpace()) return null;
    if (stream.match("#")) {
      stream.skipToEnd();
      return "comment";
    }
    const opening = stream.match(/^[rRbBfFuU]{0,2}("""|''')/) as RegExpMatchArray | null;
    if (opening) {
      state.triple = opening[1]!;
      return endTriple(stream, state);
    }
    if (stream.match(/^[rRbBfFuU]{0,2}(?:"(?:[^"\\]|\\.)*"?|'(?:[^'\\]|\\.)*'?)/)) return "string";
    if (stream.match(/^(?:0[xX][\da-fA-F_]+|\d[\d_]*\.?[\d_]*(?:[eE][+-]?\d+)?|\.\d+)/)) return "number";
    const word = stream.match(/^[A-Za-z_]\w*/) as RegExpMatchArray | null;
    if (word) {
      const w = word[0];
      if (KEYWORDS.has(w)) return "keyword";
      if (ATOMS.has(w)) return "atom";
      if (PROVIDED.has(w)) return "variableName.special";
      return "variableName";
    }
    if (stream.match(/^(?:\*\*|\/\/|[-+*/%=<>!&|^~@:]+)/)) return "operator";
    stream.next();
    return null;
  },
};
