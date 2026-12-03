"use client";

import { useId, useRef, useState } from "react";
import { ChevronDown, Search } from "lucide-react";

/**
 * Text field with a dropdown of matching IDs (ARIA combobox). Typing narrows the list,
 * arrow keys move through it, Enter picks the highlighted ID or submits the typed text.
 */
export function IdCombobox({
  label,
  hint,
  value,
  onChange,
  onCommit,
  options,
  totalMatches,
}: {
  label: string;
  hint?: string;
  value: string;
  onChange: (value: string) => void;
  onCommit: (value: string) => void;
  options: string[];
  /** How many IDs match in all; options may be a capped slice. */
  totalMatches: number;
}) {
  const uid = useId();
  const listId = `${uid}-list`;
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const input = useRef<HTMLInputElement>(null);

  const optionId = (i: number) => `${uid}-opt-${i}`;
  const choose = (id: string) => {
    onChange(id);
    onCommit(id);
    setOpen(false);
    setActive(-1);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (!open) setOpen(true);
      setActive((i) => (options.length ? (i + 1) % options.length : -1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) setOpen(true);
      setActive((i) => (options.length ? (i <= 0 ? options.length - 1 : i - 1) : -1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (open && active >= 0 && options[active] !== undefined) choose(options[active]!);
      else {
        onCommit(value);
        setOpen(false);
      }
    } else if (e.key === "Escape") {
      if (open) {
        e.preventDefault();
        setOpen(false);
        setActive(-1);
      }
    }
  };

  return (
    <div className="relative min-w-[240px] flex-1">
      <label htmlFor={`${uid}-input`} className="text-[13px] font-semibold text-[#1c1a22]">
        {label}
        {hint && <span className="ml-1 font-normal text-[#6b6875]">· {hint}</span>}
      </label>
      <div className="relative mt-1">
        <Search className="pointer-events-none absolute left-3 top-3.5 h-4 w-4 text-[#8a8794]" aria-hidden />
        <input
          id={`${uid}-input`}
          ref={input}
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && active >= 0 ? optionId(active) : undefined}
          value={value}
          onChange={(e) => {
            onChange(e.target.value);
            setOpen(true);
            setActive(-1);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => {
            setOpen(false);
            setActive(-1);
          }}
          onKeyDown={onKeyDown}
          autoComplete="off"
          spellCheck={false}
          placeholder={options[0] ? `Type or pick, e.g. ${options[0]}` : "Enter an ID"}
          className="h-11 w-full rounded-lg border border-[#d4d0dd] bg-white py-0 pl-9 pr-10 font-mono text-[14px] text-[#1c1a22] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84]"
        />
        <button
          type="button"
          tabIndex={-1}
          aria-label="Show patient IDs"
          // Keep focus in the input so the list does not close before the click lands.
          onMouseDown={(e) => {
            e.preventDefault();
            input.current?.focus();
            setOpen((o) => !o);
          }}
          className="absolute right-1 top-1.5 flex h-8 w-8 items-center justify-center rounded-md text-[#6b6875] hover:bg-[#f3effa]"
        >
          <ChevronDown className="h-4 w-4" aria-hidden />
        </button>
      </div>

      {open && (
        <ul
          id={listId}
          role="listbox"
          aria-label={label}
          className="absolute z-30 mt-1 max-h-64 w-full overflow-y-auto rounded-lg border border-[#d4d0dd] bg-white py-1 shadow-[0_8px_24px_rgba(28,26,34,0.12)]"
        >
          {options.length === 0 ? (
            <li role="presentation" className="px-3 py-2 text-[13px] text-[#6b6875]">
              No ID matches “{value}”.
            </li>
          ) : (
            options.map((id, i) => (
              <li
                key={id}
                id={optionId(i)}
                role="option"
                aria-selected={i === active}
                onMouseDown={(e) => {
                  e.preventDefault();
                  choose(id);
                }}
                onMouseEnter={() => setActive(i)}
                className={`cursor-pointer px-3 py-1.5 font-mono text-[13px] ${
                  i === active ? "bg-[#f3effa] text-[#4e2a84]" : "text-[#1c1a22]"
                }`}
                translate="no"
              >
                {id}
              </li>
            ))
          )}
          {totalMatches > options.length && (
            <li role="presentation" className="border-t border-[#eeebf3] px-3 py-1.5 text-[12px] text-[#6b6875]">
              Showing {options.length} of {totalMatches.toLocaleString()}. Keep typing to narrow.
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
