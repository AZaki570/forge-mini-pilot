# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
Clinical researchers and analysts working on a patient cohort (for example ICU data). They import a cohort CSV with its data dictionary, ask questions in plain language, check the SQL behind each answer, and chart or export the result.

## Product Purpose
SecureQuery is a clinical data workbench. A language-model agent turns a question into read-only SQL, the SQL is validated and run on the mounted cohort, and the result comes back as a table, metric or chart. Success means the analyst gets a correct, inspectable answer without patient rows leaving their data.

## Positioning
The model receives the question, relevant schema and dictionary details, and follow-up context; it does not receive raw patient rows directly. Follow-up context can include earlier answer summaries and SQL, which may contain values from previous results. Data answers show their SQL and verification status so results can be audited.

## Operating Context
Used at a desk in a research or hospital setting. Datasets are imported per browser session and held in memory by the API; a dataset can optionally be remembered on this device (browser IndexedDB, unencrypted, off by default) with its conversation and pinned questions. Surfaces: analysis workspace, dataset overview and insights, variable dictionary, patient lookup (with a patient-scoped analysis), and a read-only SQL sandbox. Azure OpenAI is the only model available in the app; its deployment is configured on the agent API.

## Capabilities and Constraints
- Agent SQL is validated and read-only; the sandbox is SELECT-only (UNION/CTE allowed there).
- Python mode in the SQL Sandbox runs user-written code (allow-listed modules, restricted child process, `SECUREQUERY_PYTHON_SANDBOX` flag; the model is never involved). It is not an OS-level sandbox: use it with synthetic data only until a container or similar jail is added.
- Raw patient rows are not sent directly to the model. Follow-up prompts can include previous questions, answer summaries, and SQL, which may contain values from earlier results.
- Use synthetic data for local development. The app uses the approved Azure OpenAI deployment configured on the agent API.
- Charts: bar, line, pie, scatter, area, stacked bar, horizontal bar, heatmap, Kaplan–Meier, forest, rendered with ECharts or Plotly; Python (Plotly/Seaborn) scripts are deterministic templates, not model-written.
- Stack: Next.js 16, React, Tailwind v4 on the front end; FastAPI and LangGraph on the back end.

## Brand Commitments
Product name SecureQuery. Purple `#4e2a84` is the brand accent. IBM Plex Sans and Plex Mono are the typefaces.

## Evidence on Hand
Synthetic ICU cohort data only. No real patient data, customers, benchmarks or testimonials exist in the repository; none may be invented.

## Product Principles
1. Privacy is visible: say plainly what the model can and cannot see.
2. Show the working: SQL, assumptions and verification status stay one click away.
3. Read-only and verified by default; never imply a result was checked when it was not.
4. Operate-first: dense, scannable, calm screens for repeated analysis; no decoration that competes with data.
5. Fail honestly: errors name the problem and the recovery.

## Accessibility & Inclusion
WCAG AA target: 4.5:1 text contrast, visible keyboard focus (purple 2px outline), keyboard-operable controls, reduced-motion respected.
