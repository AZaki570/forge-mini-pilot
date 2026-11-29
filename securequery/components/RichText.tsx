import { Fragment } from "react";
import { parseBlocks, type Inline } from "@/lib/miniMarkdown";

function Inlines({ parts }: { parts: Inline[] }) {
  return (
    <>
      {parts.map((part, i) =>
        part.kind === "bold" ? (
          <strong key={i} className="font-semibold text-[#1c1a22]">{part.text}</strong>
        ) : part.kind === "italic" ? (
          <em key={i}>{part.text}</em>
        ) : part.kind === "code" ? (
          <code key={i} className="rounded bg-[#f1ecf8] px-1 py-0.5 font-mono text-[12.5px] text-[#3d2a63]">{part.text}</code>
        ) : (
          <Fragment key={i}>{part.text}</Fragment>
        ),
      )}
    </>
  );
}

/** A model's plain-language answer, with its bold, code and lists drawn instead of shown as * and ` characters. */
export function RichText({ text, className = "" }: { text: string; className?: string }) {
  return (
    <div className={`space-y-2.5 text-[14px] leading-relaxed text-[#3d3a45] ${className}`}>
      {parseBlocks(text).map((block, i) =>
        block.type === "p" ? (
          <p key={i}><Inlines parts={block.inline} /></p>
        ) : (
          (() => {
            const List = block.type === "ol" ? "ol" : "ul";
            return (
              <List key={i} className={`space-y-1.5 pl-5 ${block.type === "ol" ? "list-decimal" : "list-disc"} marker:text-[#8a8794]`}>
                {block.items.map((item, j) => (
                  <li key={j}>
                    <Inlines parts={item.inline} />
                    {item.sub.length > 0 && (
                      <ul className="mt-1 list-disc space-y-1 pl-5 marker:text-[#8a8794]">
                        {item.sub.map((sub, k) => <li key={k}><Inlines parts={sub} /></li>)}
                      </ul>
                    )}
                  </li>
                ))}
              </List>
            );
          })()
        ),
      )}
    </div>
  );
}
