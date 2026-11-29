/** What the data dictionary leaves unsaid (no patient identifier described, a column without a level, ...). The agents read
 *  every column's meaning from the dictionary only, so a gap here means a check is skipped, not guessed. */
const SHOWN = 8;

export function DictionaryNotes({ notes }: { notes: string[] }) {
  if (notes.length === 0) return null;
  const shown = notes.slice(0, SHOWN);
  const more = notes.length - shown.length;
  return (
    <section
      aria-label="Data dictionary notes"
      className="rounded-lg border border-[#e6e4eb] bg-[#f7f6fa] px-3.5 py-3"
    >
      <h3 className="text-[13px] font-semibold text-[#1c1a22]">What the dictionary does not say</h3>
      <p className="mt-1 text-[13px] leading-relaxed text-[#55525e]">
        The agents read what each column means from the dictionary only. Where it is silent they skip the related
        checks instead of guessing. Adding the missing description or level makes them more reliable.
      </p>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-[13px] leading-relaxed text-[#3d3a45]">
        {shown.map((note) => (
          <li key={note}>{note}</li>
        ))}
      </ul>
      {more > 0 && <p className="mt-1.5 text-[13px] text-[#6b6875]">and {more} more</p>}
    </section>
  );
}
