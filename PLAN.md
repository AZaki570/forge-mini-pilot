# Forge task breakdown (after the pipeline skeleton)

How to read this
- **Who**: a role, not a name. Map names at the Sunday meeting. Roles come from the Team Audit (full-stack dev, product/PM, data + viz, UI/UX, newer member).
- **Agent?**: 🤖 = Claude (or another coding agent) can draft it, a human reviews. 👤 = needs a human (credentials, clinicians, judgment).
- **Size**: S under 2 hours, M half a day to a day, L 2-3 days.
- **Done when**: the check that proves it works. A task is not done without it.
- Deadline: final deliverable early December. Real clinician testing starts in November.

## 0. Pipeline skeleton (the starting point, not in this list)
Interfaces for prep, writer, checker, sandbox and referee, plus fake versions, so the whole chain runs end to end on synthetic data.

## A. Data prep
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| A1 | Test and wire `forge/prep.py` (dictionary parsing, odd-value flags, apply confirmed fixes) | Data + viz | 🤖 | M | 0 | Unit tests pass on synthetic data and on a copy with injected 999 ages and "former"/"Former" values |
| A2 | Test and wire `forge/brief.py` (dataset brief with counting rules, ranges, sizes) | Data + viz | 🤖 | S | A1 | Brief for the ICU dictionary reads correctly and has no patient rows |
| A3 | Change log of every applied fix, saved per dataset | Full-stack | 🤖 | S | A1 | Log file lists each fix with row counts |
| A4 | Map the real CarpeDiem columns to the dictionary format | Data + viz | 👤 | M | Credentialing | Real file loads with zero unmapped columns (done on the secure side only) |

## B. Writer (SQL)
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| B1 | Port the existing SQL agent's prompt flow to the shared LLM client and DuckDB, with the ICU schema in the prompt | Full-stack | 🤖 | M | 0 | Writer returns SQL for all 12 benchmark questions |
| B2 | SQL safety gate with SQLGlot: one statement, read-only, known tables and columns, no DDL or file access | Full-stack | 🤖 | M | B1 | Tests reject DROP, multiple statements, unknown columns, file reads |
| B3 | Python path for questions SQL can't answer (clustering, PCA, plots) and a router that picks SQL or Python | Product/PM + data | 🤖 | L | B1 | Router sends 10 sample questions to the right path |
| B4 | Verified examples file (question + correct code) that the writer prompt pulls from | Data + viz | 🤖 | S | E1 | Prompt includes 3 relevant examples per question |

## C. Checker and referee
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| C1 | Checker agent: same question and brief, independent solve, different instructions | Product/PM | 🤖 | M | 0 | Checker returns a structured reply on all benchmark questions |
| C2 | Structured reply model (Pydantic): answer, unit, columns used, assumptions, ambiguous flag | Full-stack | 🤖 | S | 0 | Bad replies are rejected with a clear error |
| C3 | Referee in plain code: answers agree, units agree, columns agree, sanity ranges, ambiguity | Full-stack | 🤖 | M | C1, C2 | Injected double-counting bug is caught (writer 210 vs checker 14) |
| C4 | Retry loop (max 2) with feedback, then a plain-English "can't verify" message and clarify options | UI/UX + full-stack | 🤖 | M | C3 | Disagreement ends in "can't verify", never a wrong number |

## D. Execution
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| D1 | Run SQL on a read-only DuckDB connection with a timeout | Full-stack | 🤖 | S | B2 | Long or write queries are stopped |
| D2 | Sandbox for generated Python (code check, separate process, timeout, no network) | Full-stack | 🤖 | L | B3 | Code that opens files or imports os is blocked |
| D3 | Return a data summary with each result (rows used, value ranges) | Data + viz | 🤖 | S | D1 | Referee can read the summary |

## E. Benchmark and evaluation (most important for accuracy)
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| E1 | Grow the benchmark from 12 to 30+ questions: blanks, people vs days, negation, ambiguous, unanswerable | Data + viz, checked by Product/PM | 🤖 drafts, 👤 verifies | M | 0 | Every gold answer is confirmed by independent pandas code |
| E2 | Scoring that reports pass, wrong, and can't-verify separately. Key number: wrong-but-confident rate | Data + viz | 🤖 | S | E1 | `python score.py` prints all three rates |
| E3 | Experiment: writer alone vs full pipeline | Product/PM | 🤖 | S | C3, E2 | A one-table comparison for the slides |
| E4 | Run the benchmark automatically on every change (pytest + GitHub Actions) | Full-stack | 🤖 | M | E2 | A drop in score blocks the merge |
| E5 | Trace every AI call (tokens, cost, time) | Full-stack | 🤖 | M | 0 | Cost per question is visible. Confirm first that traces can't hold patient data (see H4) |

## F. Backend
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| F1 | FastAPI endpoints: upload data + dictionary, list fixes, confirm fixes, ask, get history | Full-stack | 🤖 | L | A1, C4 | All calls work from a test script |
| F2 | Request and response models, error messages in plain English | Full-stack | 🤖 | S | F1 | No stack traces reach the user |
| F3 | Pause-and-resume for "confirm fixes" and "clarify" (LangGraph, or a plain state machine first) | Full-stack | 🤖 | M | F1 | A paused question resumes with the clinician's answer |
| F4 | Verified-answer library: thumbs-up saves the pair, thumbs-down goes to a team fix list | Product/PM | 🤖 | M | F1 | Saved examples appear in B4's prompt |
| F5 | Question log (what people ask, how they phrase it) | Full-stack | 🤖 | S | F1 | Weekly summary can be generated |

## G. Frontend
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| G1 | Wireframes: upload, confirm fixes, ask, answer, "can't verify", history | UI/UX | 👤 | M | 0 | Team signs off in the Sunday meeting |
| G2 | Next.js pages with shadcn components for G1 | Full-stack | 🤖 | L | G1, F1 | A clinician can finish the whole flow in a browser |
| G3 | Charts (Plotly) and the rule for when a chart helps | Data + viz | 🤖 | M | G2 | Chart appears for a trend question, not for a single count |
| G4 | Show-code toggle, thumbs up/down, "send to data team" | UI/UX + newer member | 🤖 | S | G2, F4 | All three work |
| G5 | Plain-language copy for every message and error | UI/UX | 👤 | S | G1 | A non-coder reads every screen without help |

## H. Azure and security
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| H1 | Get every teammate Azure access and the GPT models deployed | Product/PM | 👤 | S | Lab admin | Each person can sign in and see `2026-hackathon` |
| H2 | Switch the provider to Azure and re-run the benchmark | Full-stack | 🤖 | S | H1 | Same score within noise as local |
| H3 | Deploy backend + frontend on Azure, secrets outside the code | Full-stack + lab data scientist | 👤 | L | F1, G2, H1 | The URL works for a lab member on the network |
| H4 | Check what leaves the app: logs, traces, error reports. Ask the lab whether tracing is allowed to see patient data | Product/PM | 👤 | S | E5 | Written yes/no from the lab |
| H5 | Budget watch: spend per question, alerts at 50% and 80% of the $500 | Product/PM | 👤 | S | E5, H1 | Alerts are reaching the team |

## I. Users and research
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| I1 | Interview with the clinician using the question list in the Project Outline | Product/PM | 👤 | M | 0 | Notes and 2-3 real questions with known answers |
| I2 | Add those real questions to the benchmark | Data + viz | 🤖 | S | I1, E1 | Benchmark includes them |
| I3 | User test sessions: lab leads first, then clinicians less used to technology. Observe, don't coach | Product/PM + UI/UX | 👤 | L | G2 | List of where each person got stuck |
| I4 | Turn test findings into fixes, ranked by how often they happened | Whole team | 👤 | M | I3 | Top 5 fixes done |

## J. Docs and handoff
| # | Task | Who | Agent? | Size | Depends on | Done when |
|---|---|---|---|---|---|---|
| J1 | README and setup guide (local and Azure) | Full-stack | 🤖 | S | H2 | A new person runs it in under 30 minutes |
| J2 | Architecture page and design decisions (why two agents, why code checks) | Product/PM | 🤖 | S | C3 | One page, reviewed |
| J3 | Handoff document for the incoming lab data scientist | Whole team | 👤 | M | H3 | They confirm they can run and update it |
| J4 | Final slides and recorded demo | Whole team | 👤 | M | I3 | Rehearsed once |
| J5 | Weekly status note (what's done, blocked, next) | Product/PM | 🤖 | S | none | Posted every week |

## Critical path (what blocks the rest)
1. Pipeline skeleton with interfaces.
2. B1 writer on DuckDB, then C1-C3 checker and referee.
3. E1-E2 benchmark and scoring (needed before anything counts as "accurate").
4. F1 backend, then G2 frontend, then I3 user tests.
5. H1 Azure access runs in parallel and can slip everything else if not started now.

## Suggested weekly order
- Nov 2-8: 0, A1, A2, B1, C2, E1, G1, H1.
- Nov 9-15: B2, C1, C3, C4, D1, E2, E3, I1.
- Nov 16-22: F1-F3, G2-G3, E4, H2, I3 (first session).
- Nov 23 - Dec 5: F4-F5, G4-G5, H3-H5, I3-I4, J1-J5.
