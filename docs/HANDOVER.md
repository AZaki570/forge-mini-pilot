# ClinQuery handover

For the next developer or coding agent. This describes the repository as inspected on 7 Dec 2026. Start with this guide, then read [Backend structure](../backend/STRUCTURE.md), [Architecture](architecture.md), [Product notes](../securequery/PRODUCT.md), and [the app README](../securequery/README.md).

## 1. Project summary

ClinQuery is a clinical data workbench for importing a cohort CSV and its data dictionary, asking questions in plain language, reviewing the SQL and assumptions, checking answers independently, and exploring results in charts or a sandbox.

The main stack is Next.js 16, React 19 and Tailwind CSS 4 in **securequery/**; FastAPI, pandas and DuckDB in **backend/**; LangGraph for the SQL writer; ChromaDB and Jina embeddings for notebook and paper search. The app is focused on ICU cohorts, while column meanings and counting rules are intended to come from each imported dictionary rather than fixed names.

The usual question path is:

1. The user imports a cohort and dictionary, reviews data quality suggestions and chooses which suggested fixes to accept.
2. The web app sends the cohort and dictionary to the API. The API keeps a parsed copy in process memory and makes the schema and dictionary available to the answering pipeline.
3. The SQL writer plans the answer, produces read-only SQL, validates and executes it in DuckDB, and returns a table or metric with its SQL and explanation.
4. An independent checker answers the same question from the dataset brief. By default it writes a pandas calculation; an optional mode uses a separate SQL checker.
5. A code referee compares the two answers. Agreement marks the answer checked. If they disagree, the system retries with value-free feedback and normally withholds the answer if the disagreement remains.
6. The visualization agent proposes chart specifications. The browser renders them; it does not run model-generated chart code.

There is also a distinct documentation-answer path for questions about the dataset's preparation notebooks or research paper. It retrieves evidence from Chroma and displays the cited excerpts. Those answers are documentation-based; they are not cross-checked against cohort calculations.

## 2. Start here

### Local development

Requirements: Node.js 22 for the web app, Python 3.13, and **uv** for the backend development script. Start from the repository root:

    cp .env.example .env
    # Fill the Azure settings, or configure a reachable local llama.cpp server.
    cd securequery
    npm install
    npm run dev:all

The web app is at http://localhost:3000; FastAPI listens on http://127.0.0.1:8000. The **dev:all** script starts both services. The backend script loads Python dependencies from the root **requirements.txt** through **uv**.

Use synthetic data while developing. Keep model credentials in the root **.env**, which is git-ignored. Do not print or copy its values into logs, source files, browser code, or this guide.

The app can use Azure OpenAI or a local llama.cpp server. Azure settings are **AZURE_OPENAI_ENDPOINT**, **AZURE_OPENAI_API_KEY**, and **AZURE_OPENAI_DEPLOYMENT**; the provider can be changed in the app. The local option uses **LLAMA_CPP_BASE_URL** and **LLAMA_CPP_MODEL**. Full settings and defaults are in **.env.example**.

### Useful commands

From the repository root:

    PYTHONPATH=backend uv run --with-requirements requirements.txt python -m pytest backend --ignore=backend/py_sandbox

For the Python-sandbox tests, run that package separately when appropriate:

    PYTHONPATH=backend uv run --with-requirements requirements.txt python -m pytest backend/py_sandbox

For the frontend, from **securequery/**:

    npm test
    npx tsc --noEmit
    npm run lint
    npm run build

These are suggested verification commands, not results from this handover task. No tests were run while writing this document.

## 3. Repository map

### Backend

| Path | Responsibility |
|---|---|
| **backend/api/main.py** | FastAPI routes, dataset mounting, query orchestration, streaming, feedback and sandbox endpoints. This is the API entry point. |
| **backend/core/** | Shared runtime: model retries and concurrency, per-question call budgets, answer storage, dataset role lookup, dictionary import, shared prompt contracts and patient summaries. |
| **backend/question/** | Query planning and question meaning: structured query form, pandas twin, splitting, minimum-size relaxation, routing and SQL recipes. |
| **backend/sql_agent/** | SQL writer workflow, prompt, SQLGlot validation and safety checks, repairs, DuckDB execution, result building and verified examples. |
| **backend/forge/** | Pandas writer/checker pipeline, dataset brief, data-preparation checks, restricted execution helpers and plain-code result referee. |
| **backend/llm_checker/** | Optional independent SQL checker, including its generation, review, validation and rewrite logic. |
| **backend/verification/** | Cross-check loop, checker selection, SQL-to-checker result mapping, explanations, feedback and question history. |
| **backend/viz_agent/** | Agent-produced chart specifications and chart usefulness checks. The browser renders the chart. |
| **backend/rag/** | Notebook and research-paper retrieval, Jina embedding setup and Chroma index builders. |
| **backend/py_sandbox/** | Validation and child-process runner for user-written Python in the SQL Sandbox. |

The backend was reorganized into these packages to make ownership clearer. See **backend/STRUCTURE.md** for import conventions, runtime files and the package test layout.

### Web app

| Path | Responsibility |
|---|---|
| **securequery/app/page.tsx** and **components/ClinQueryApp.tsx** | App entry point, top-level frame and navigation between views. |
| **securequery/context/DatasetProvider.tsx** | Shared dataset, active view, conversation and UI state; imports, mounts, switches and removes datasets. |
| **securequery/components/views/** | Analysis Workspace, Datasets, Dataset Insights, Variable Dictionary, SQL Sandbox, Patient Lookup and FAQ screens. |
| **securequery/components/ImportDatasetModal.tsx** | Cohort/dictionary import, import choices, data review and acceptance of suggested fixes. |
| **securequery/lib/agentClient.ts** | Browser-side API client, response mapping, query stream parsing, model controls and feedback requests. |
| **securequery/app/api/agent/** | Next.js server-side proxy routes to FastAPI. They keep the API endpoint on the server and forward requests. |
| **securequery/lib/csv.ts**, **csvFast.ts**, **dataDictionary.ts**, **dictionaryDetect.ts** | CSV parsing and dictionary detection/normalization. |
| **securequery/lib/autoCharts.ts**, **vizSpec.ts**, **echartsOptions.ts**, **plotlyFigure.ts** | Chart recommendations and safe conversion of chart specs into browser charts. |
| **securequery/lib/persist.ts**, **storagePolicy.ts**, **rememberedMerge.ts** | Optional browser persistence and restoration behavior. |
| **securequery/lib/types.ts** | Frontend data and API result types. |

The app currently presents seven views: Analysis Workspace, Datasets, Dataset Insights, Variable Dictionary, SQL Sandbox, Patient Lookup and FAQ. CodeMirror is dynamically loaded only for the Sandbox.

## 4. Features already implemented

### Dataset import and interpretation

- Cohort and dictionary CSVs are parsed in the browser, then sent to FastAPI for mounting.
- Dictionary import supports different layouts and user choices about which columns identify variable names and which descriptions, units or labels the model can use.
- Import checks are implemented as regular code in **backend/forge/prep.py**, not as model agents. The UI asks the user before applying suggested changes.
- The role API in **backend/core/dataset_roles.py** is the canonical way for backend logic to identify entity, stay, day, level, type and identifier roles. Add rules based on question wording and dictionary information, not a hard-coded data column name or observed cell values.
- Patient-scoped analysis filters the mounted dataset on the server. The patient identifier is not included in the question sent to the model.
- Large CSV parsing and dashboard calculations use chunked or single-pass code to avoid unnecessary browser work.

### Question answering and checking

- The default engine is **sql_agent**; **SECUREQUERY_ENGINE=forge** switches to the experimental pandas-writer pipeline.
- The default checker is the pandas checker in **backend/forge/**; **SECUREQUERY_CHECKER=llm** selects the independent SQL checker. Only one checker runs for a question.
- The writer's structured form can compile supported question shapes into SQL in code; unsupported shapes use the free SQL generation, validation, repair and execution workflow.
- Multi-part questions can be split before answering and run in parallel. An agreed empty result can get one retry with the minimum-size rule relaxed.
- **backend/core/call_budget.py** tracks model calls across the writer, checker, retries and split parts. Calls should go through this budget; duplicate per-question work can use its memo.
- The referee compares the answer shape, unit, groups, counts and values. Feedback between agents describes the kind of mismatch without passing the other side's SQL or answer values.
- Repeated verified answers can be reused from **backend/core/answer_store.py**, a local SQLite store. The key includes the dataset fingerprint, normalized question and an answer-affecting pipeline key. Bump its **PIPELINE_VERSION** when changing logic that could change an answer.
- Follow-up turns can carry earlier questions, summaries and SQL. They are context only; they may contain aggregate result values or literal filter values from earlier turns.

### Charts, evidence and sandbox

- The visualization agent proposes up to four chart specifications; the browser uses ECharts or Plotly to draw them. The chart explorer supports switching and adjusting chart choices, including histograms and Sankey-style views.
- The analysis screen includes answer summaries, SQL, how-computed details, cross-check status, chart tabs and an evidence view for documentation answers.
- SQL Sandbox is read-only and executes validated queries against the mounted DuckDB table.
- Python mode is hand-written code only; the model does not generate the code. It runs in a restricted child process with an AST allow-list, bounded time/output/results and a small module allow-list. This is not an OS-level security boundary. Keep Python mode off for deployments with real patient data until it is placed in an OS/container sandbox.
- Documentation search uses the pinned Jina Embeddings v2 Small model and Chroma. **backend/rag/rag_core.py** includes separate notebook and paper ingestion logic; **backend/rag/build_chroma_index.py** builds the notebook portion from exported **notebook_*.json** files. The runtime serves cited evidence through **backend/rag/service.py**.

### API endpoints

FastAPI routes are in **backend/api/main.py**. The current public route set includes:

| Endpoint | Use |
|---|---|
| GET /health | API health. |
| GET /v1/model, POST /v1/model, POST /v1/connection/test | Read/change provider and check model connectivity. |
| POST /v1/datasets/mount, GET /v1/datasets/{dataset_id}/schema | Mount a cohort and inspect its schema. |
| POST /v1/query, POST /v1/query/stream | Answer a question, optionally as progress events. |
| POST /v1/sql/run | Run a SQL Sandbox query. |
| GET /v1/python/info, POST /v1/python/run | Read Python Sandbox limits and run user code. |
| POST /v1/feedback, POST /v1/data-team-report | Record answer feedback or report an issue. |

The web app exposes corresponding same-origin proxy paths under **/api/agent/**. Add or change both the FastAPI route and its proxy/client mapping when adding a browser-facing API operation.

## 5. Data, privacy and deployment limits

These constraints matter when making product or architecture changes:

- The cohort is uploaded to the API and stored in that process's memory while mounted. The API needs the actual rows to execute SQL and pandas calculations.
- The language model does not receive raw cohort rows or cell values as direct prompt input. It receives the question, relevant schema and dictionary content, and conversation context. Follow-up context can contain earlier answer summaries and SQL, which may contain aggregate values and literal filter values.
- SQL generation is read-only and validated before execution. Patient/stay identifiers are blocked from plain result columns by default; aggregate counts over an identifier are allowed.
- Never reveal a result as verified if the checks disagree. The exception is the explicit shared-groups case: rows both methods produced and agreed on may be shown with an explanation. General answers and clarifications are not marked as cross-checked.
- User data, model keys and runtime logs are sensitive. Keep secrets in **.env**; do not check in **.env**, patient data, logs, saved answers or local Chroma contents.
- The browser can keep datasets in tab memory/session storage and offers optional unencrypted IndexedDB storage via “Remember on this device.” Do not enable browser persistence for real data deployments.
- Run one API process, because datasets are held in process memory. A restart loses mounted datasets and the active browser tab must remount them.
- There is no in-app authentication or per-user dataset ownership. A shared API process indexes mounted datasets by dataset ID; do not use one deployment for unrelated users or real patient data until authentication and ownership isolation are added.
- The Python sandbox is not a hardened operating-system jail. Treat it as synthetic-data-only for now.

## 6. Important environment settings

The full list and comments are in the repository-root **.env.example**. Most useful switches:

| Variable | Effect |
|---|---|
| **PROVIDER**, Azure OpenAI settings, local llama.cpp settings | Select/configure the model provider. |
| **SECUREQUERY_ENGINE** | **sql_agent** by default; **forge** selects the experimental pandas pipeline. |
| **SECUREQUERY_CHECKER** | **pandas** by default; **llm** selects the SQL checker. |
| **SECUREQUERY_CROSS_CHECK** | On by default; turning it off returns an explicitly unchecked SQL answer. |
| **SECUREQUERY_MAX_MODEL_CALLS**, **SECUREQUERY_MAX_MODEL_CALLS_SPLIT** | Per-question model-call ceilings; defaults are 24 and 40. |
| **SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS** | Process-wide model-call concurrency limit; default 4. |
| **SECUREQUERY_QUESTION_TIMEOUT_SECONDS** | Maximum streamed-question run time; default 1200 seconds. |
| **SECUREQUERY_ANSWER_STORE** | Turns verified-answer reuse on/off. |
| **SECUREQUERY_RAG** | Turns notebook/paper retrieval on/off. |
| **SECUREQUERY_PYTHON_SANDBOX** | Turns Python Sandbox on/off. |
| **SECUREQUERY_STATE_DIR** | Directory for saved answers and other backend state. |

Model-call code must use the shared budget and runtime in **backend/core/**. Add new environment settings to **.env.example** and keep the README/deployment notes in sync.

## 7. Work already completed

The repository history shows these project milestones:

- Started as a synthetic ICU data-analysis pilot and grew a SQL agent and web interface.
- Added dataset upload, data dictionary handling, Dataset Insights, patient lookup, charting and a SQL Sandbox.
- Reorganized the backend into packages and separated shared core, question planning, writing, checking, visualization and verification responsibilities.
- Added independent answer checking with a plain-code referee, structured disagreement feedback and an honest cannot-verify state.
- Added query splitting, per-question model-call limits, Azure retry/concurrency handling and verified-answer reuse.
- Added a richer analysis workspace, chart selection/exploration, explanations of how answers were computed, guided tour and question history features.
- Added notebook/research-paper RAG with citations and an evidence panel; changed visualization to chart specifications and removed the older Python chart-code execution path.
- On 3 Dec 2026, commit **9307bb9** removed development-only evaluation suites, held-out fixtures and several unused tools from the tracked repository. The old handover's test totals and generalization-contract scan no longer describe the current checkout. Do not assume deleted test modules, **backend/question_bank/** or **backend/generalization/** are present.

The previous handover recorded a historical local run of 2,300 backend tests passed, 25 skipped, 4 expected failures, and 256 frontend tests passed with TypeScript clean. Those numbers predate the 3 Dec removal and have not been rerun against the current checkout. They are historical only, not a current quality claim.

The product-facing name is ClinQuery (it was SecureQuery). Internal setting names, the package name and browser-storage keys still use **SECUREQUERY**/**securequery**; treat those as compatibility-sensitive and do not mass-rename them without a migration plan.

## 8. Current priorities and known gaps

1. Re-run the retained backend and frontend checks before behavior changes; the last recorded test counts are stale. Consider restoring a small, synthetic, committed regression set for core generalization and query behavior if future work needs it. Held-out patient-question fixtures were removed from the tracked tree.
2. Continue splitting the largest backend modules without behavior changes, especially **backend/llm_checker/agent.py**, **backend/question/query_spec.py** and **backend/api/main.py**. Check their current line counts before planning a refactor.
3. Run model-quality evaluation only with user authorization and the intended model. The prior benchmark harness and held-out set were removed; do not claim a current Azure or held-out score.
4. Keep the writer/checker independent and ensure all dataset semantics come from the dictionary/roles API. The synthetic data under **data/** is a fixture, not a source of hard-coded production column names.
5. Clarify how the notebook exports, paper markdown and Chroma index are produced and versioned. The Chroma index is not tracked in git; do not delete or overwrite a local copy casually.
6. Before real-data deployment, add authentication and per-user dataset isolation, and move Python execution into an OS-level sandbox or disable it.
7. The non-streaming query route and streaming query route have different timeout/cancellation behavior. Revisit them together if changing long-running query handling.
8. Keep answer-store invalidation correct: bump **PIPELINE_VERSION** for answer-affecting prompt, form, validator or rewrite changes.

## 9. Safe implementation workflow

- Start each session by checking **git status --short** and reading the relevant project guide.
- Do not call Azure or perform live model end-to-end tests from an agent session. The user runs those checks.
- Do not commit or push unless the user asks. Keep local edits reviewable.
- Reproduce logic bugs with a deterministic fake model or fixture first. Add or update a focused regression test, then run the relevant retained tests.
- For a new question behavior, follow the path through **backend/question/**, **backend/sql_agent/**, **backend/forge/** and **backend/verification/**. Test both correct agreement and safe failure/disagreement.
- Resolve columns only through **backend/core/dataset_roles.py** and the imported dictionary. Never hard-code fixture column names or infer their meaning from data values.
- Route new model calls through **backend/core/call_budget.py** and the shared model runtime. Use its memo for repeated work within one question.
- For an API change, update its route in **backend/api/main.py**, the Next.js proxy under **securequery/app/api/agent/**, client types/mapping in **securequery/lib/agentClient.ts**, and relevant tests/docs.
- For a screen change, keep data/API transformations in the existing **securequery/lib/** modules and view components under **securequery/components/views/**. Preserve keyboard focus, visible status labels, reduced motion and contrast rules from **securequery/DESIGN.md**.
- Do not add patient rows, credentials, local logs, answer-store files or generated Chroma data to commits.

## 10. Further reading

- **backend/STRUCTURE.md** — package boundaries, import rules and backend test layout.
- **docs/architecture.md** — project flow and original ownership notes. Some team/status information there is historical; confirm before relying on it.
- **securequery/README.md** — local run, data dictionary, sandboxes, checker and product behavior.
- **securequery/PRODUCT.md** and **securequery/DESIGN.md** — product promises and UI system.
- **.env.example** — model, budget, checker, persistence and RAG settings.
