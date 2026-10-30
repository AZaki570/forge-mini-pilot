# Forge

Plain-English questions about ICU patient data -> two independent agents write code -> strict plain-code checks -> a verified answer. Users are clinicians who do not code. Accuracy matters more than speed or cost; when unsure, ask or say "can't verify" rather than guess.

## Safety (always)
- Claude Code sessions use ONLY the synthetic data in `data/`. Never paste, upload or open real SCRIPT/CarpeDiem patient data here.
- Real patient data may only go through the lab's HIPAA Azure project (Azure OpenAI GPT models). Never send it to Claude, the OpenAI API or any other service.
- Never commit `.env` or API keys.

## Local vs Azure
- Local (our laptops, Claude Code): build and test with the synthetic data only. Any LLM provider may be used here (`PROVIDER=openai|anthropic|azure` in `.env`).
- Azure (the lab's HIPAA project, "2026-hackathon", $500 budget): where the real SCRIPT/CarpeDiem data and the deployed app live. Use `PROVIDER=azure` with GPT-family models only for patient data (hospital agreement). Real data is treated as level-2 sensitive: stays inside Azure or lab servers, never on laptops, public GitHub or commercial LLM APIs.
- Code must run unchanged in both places: only `.env` (provider, endpoint, key, data path) differs. Never hardcode a provider, key or file path.
- Heavier compute: the lab's SSH server (`fsmpulmutil1`, conda only, IT installs packages). Azure access for our team is not working yet (invite issue), so assume local-only until Cathy confirms.

## Design (decided in team chats, see Drive "Project Outline")
- Flow: upload data + dictionary -> prep (code profiles columns, clinician confirms fixes) -> dataset brief -> writer agent + checker agent solve independently -> sandbox runs both -> referee (plain code) -> pass / ask to clarify / retry (max 2) / "can't verify".
- LLMs never read raw rows. Code counts; agents reason over the brief.
- Benchmark questions with known answers must pass before any prompt or agent change ships (`python score.py`).

## Status: what already exists (do not rebuild)
- The SQL agent (plain English -> SQL) is MADE, by Vincent: https://github.com/VinnyT456/CareCompass-Development- . Treat it as the writer. Integrate it; do not write a new text-to-SQL agent.
- Ahmed's mini pilot (https://github.com/AZaki570/forge-mini-pilot) is the benchmark harness (12 questions, `score.py`) and a pandas baseline.
- Checked 2026-10-30: the existing SQL agent targets the public CMS hospital-quality data (not the ICU data), uses Supabase + Google Gemini, executes the SQL through a Supabase `exec_sql` RPC with no validation, and has no charts. Not drop-in: Gemini and Supabase are not allowed for patient data. Port its prompt flow (schema + context -> SQL -> format) onto the pluggable LLM client and DuckDB, and gate the SQL with SQLGlot read-only checks.
- Still to build around the SQL agent: data prep + confirm fixes, checker agent, referee, sandbox/DuckDB execution, backend, frontend, charts.

## Skills: use them without being asked
Before writing or reviewing code in an area below, invoke the matching skill with the Skill tool. Do not wait for the user to name it.

| When the work involves | Invoke |
|---|---|
| FastAPI routes, dependencies, streaming | `fastapi` |
| Pydantic models, structured LLM output, validation | `pydantic` |
| LangGraph agent graphs, state, nodes, edges | `langgraph-fundamentals` |
| Pausing for the clinician to confirm fixes or clarify | `langgraph-human-in-the-loop` |
| Any SQL the agents generate, DuckDB queries, SQL safety rules | `sql-code-review` |
| Charts and plots shown to the clinician | `data-visualization` |
| React or Next.js pages, components, data fetching | `vercel-react-best-practices` |
| shadcn/ui components | `shadcn` |
| Tailwind styling and design tokens | `tailwind-design-system` |
| Azure AI services (OpenAI, Search, Document Intelligence) | `azure-ai` |
| Running tests or raising coverage | `pytest-coverage` |

Also use the superpowers skills as usual (brainstorming before new features, systematic-debugging for failures, verification-before-completion before claiming done).

## Working style
- Do the work, then report. Keep replies short and plain-English (the user prefers the adhd-learn format).
- Prefer small, tested steps. Add a benchmark question whenever a bug is found.
