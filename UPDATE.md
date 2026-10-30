# Forge pipeline skeleton

Tyrone · 30 Oct 2026 · try it: `python3 score.py --fake`

## What I did

- Built the full flow: question → two AI agents → sandbox → referee → answer.
- The referee (plain code) only shows a number if both agents agree and it makes sense. Otherwise it asks to clarify or says "can't verify".
- Wired in Ahmed's 12 benchmark questions: 12/12 verified, 0 wrong (using known-correct code, no AI yet).
- 136 tests pass. A separate AI reviewer checked everything, and I fixed the 7 problems it found.

## Why this way

- A wrong number is worse than no number, so two agents must agree before we show anything.
- Each stage is swappable. Vincent's SQL agent can replace my writer without changing the rest.
- The AI never sees patient rows, only a summary of the columns. Error messages are scrubbed too.
- Only `.env` changes for Azure. No code changes needed.

## Watch out for

- Not tested with a real AI yet. That needs Azure access.
- The SQL agent needs a SQL runner. The sandbox only runs pandas code today.
- The sandbox is not a locked container. It can still create empty files. Real isolation comes from Azure.
- Stricter than the plan: some valid AI code may be rejected and retried. This fails safe.
- Small values must agree within 5%. Some rounding differences will end as "can't verify".
- This branch doesn't share history with `main`. Merging it needs `--allow-unrelated-histories`, so let's agree how before merging.

Small known gaps: the "can't verify" text always says the checks differed, even after a crash. Only the writer's answer gets the sanity check. An ambiguous reply with no options shows an empty question.
