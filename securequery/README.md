# SecureQuery

## Run the full stack locally

From this directory, install the web dependencies and start both services:

```bash
npm install
npm run dev:all
```

Before starting, copy the repository-root `.env.example` to `.env` and set `PROVIDER=azure`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, and `AZURE_OPENAI_DEPLOYMENT`. The local llama.cpp option defaults to `http://127.0.0.1:9931/v1` and `ggml-org/gemma-4-E2B-it-GGUF:Q8_0`; override these with `LLAMA_CPP_BASE_URL` and `LLAMA_CPP_MODEL` if needed. The Azure API version can be set with `AZURE_OPENAI_API_VERSION`; older `AZURE_ENDPOINT`, `AZURE_API_VERSION`, `API_KEY`, and `MODEL` settings remain supported. Keep connection values in the backend environment, not the browser. The backend launch script requires `uv`.

The web app runs in Next.js. The FastAPI service calls the existing LangGraph SQL agent and reads model settings from the repository-root `.env` file. The agent classifies each request before generating SQL, validates the SQL, executes it on the mounted dataset, and returns result rows with chart-ready metadata when requested. It can request bar, line, pie, scatter, area, stacked bar, horizontal bar, heatmap, Kaplan–Meier, and forest-plot views; the analysis view renders them with Apache ECharts or Plotly React, with Plotly loaded only when selected. Use the model selector in the sidebar to switch between Azure OpenAI and local llama.cpp Gemma 4 E2B. **Test connection** sends a short structured request without dataset data. The selection applies to the running API process and resets to `PROVIDER` when the API restarts.

The API holds mounted datasets in memory while it runs; refreshing the web app re-mounts the selected dataset from the browser session. Datasets stay in the tab's session by default. Turn on **Remember on this device** for a dataset (Datasets page) to keep it, its conversation and its pinned questions in this browser's IndexedDB across visits. They are stored unencrypted on this device only, and turning the switch off, or removing the dataset, deletes them. The `dev:api` script installs the Python requirements through `uv` when it starts.

Use synthetic data for local development. Real patient data must use the approved Azure model configuration described in the repository guidance.

## Python mode (SQL Sandbox)

The SQL Sandbox page has a **SQL | Python** switch. Python mode runs code you write by hand; no model is involved. Your code gets a `patients` DataFrame (a per-run copy of the mounted cohort), a `dictionary` DataFrame, and `sql("SELECT ...")`, which runs the same validated read-only DuckDB path as SQL mode and returns a DataFrame (at most 1,000 rows). Assign a DataFrame, Series or value to `result` to see a table, build a Plotly figure in `fig` or draw with Matplotlib/seaborn to get an image, and use `print` for text. Nothing you do changes the dataset or later runs.

- **Allowed modules** are listed once, in `backend/py_sandbox/policy.py` (`ALLOWED_MODULES`); the page reads them from `GET /v1/python/info`. File reading and writing helpers (`pd.read_*`, `to_csv`, `np.load`, `savefig`, ...), `eval`/`query`, `open`, dunder access, classes, generators and async code are rejected.
- **Switch it off** with `SECUREQUERY_PYTHON_SANDBOX=0` in the backend environment (checked on every request). The endpoint then returns 404 and the Python tab is hidden.
- **Limits**: 20 s wall clock, 15 s CPU, about 1.5 GB resident memory, 64 KB of printed output, 1,000 result rows, 100 columns, 8 MB image, two runs at a time (a third gets 429).

How it is restricted: static validation of the code (an AST allow-list), then a separate `python -I` child process with a minimal environment (no API keys) and a throwaway directory, restricted builtins and imports, resource limits, and an audit hook that refuses file writes, reads outside the Python installation, sockets, subprocesses and `ctypes`. Plotly figures are rendered by the server from checked JSON.

Honest limits: this is not an OS-level sandbox, and audit hooks are not a security boundary. An unknown CPython, pandas, NumPy or Matplotlib trick could bypass it and would run with the server's OS privileges. There is no filesystem or network jail (for example, `os.stat` and reads of the Python installation still work), and memory is capped by polling rather than by the kernel on macOS. **Use Python mode with synthetic data only** until an OS-level jail (a container, seccomp or a separate unprivileged user around the child process) is added. Turn it off on any deployment that holds real patient data.

## Cross-check switch

Every answer is normally checked by a second, independent method (a pandas calculation) before it is shown. To skip that
check on your machine, set `SECUREQUERY_CROSS_CHECK=off` in the repository-root `.env` and restart the API. Answers then
come straight from the SQL agent (one model call per question) and carry a "Not cross-checked" label; they cannot be
rated. Unset it, or set it to `on`, to check again.

## Forge pipeline engine (experimental)

Set `SECUREQUERY_ENGINE=forge` in the repository-root `.env` and restart the API to answer questions with the forge pipeline
(`backend/forge/pipeline.py`) instead of the LangGraph SQL agent: a pandas writer and an independent pandas checker, both written by
the selected model provider and compared by the plain-code referee. Results use the same screens, including the
cannot-verify explanation. It is not complete: follow-up questions do not see earlier conversation, answers cannot be rated
or saved as examples, and the code tab shows pandas code (as comments) rather than SQL. Unset it, or set `sql_agent`, to go
back to the default.

## Choosing the checker

The second method that checks the SQL agent's answer is one of two, never both at once (the project's architecture notes say
"one checker, not two"). Set `SECUREQUERY_CHECKER` in the repository-root `.env` and restart the API:

- `pandas` (default): a model writes a pandas calculation, run in a restricted sandbox (`backend/forge/`).
- `llm`: the separate SQL checker in `backend/llm_checker`, which writes its own SQL with its own counting rules, a
  deterministic grain check and a self-review, then runs it read-only on the same cohort. By default it uses the model provider
  selected in the app; set `CHECKER_PROVIDER` (see `.env.example`) to use a different model, which makes the two methods more independent.

Either way the checker never sees the SQL agent's answer: it is told only the expected answer shape (single value or table) and,
on a retry, the kind of disagreement. The plain-code referee compares the two results. Notes on the SQL checker: it makes two
model calls per round (a candidate and a self-review) instead of one, it declares its group and count columns like the pandas
checker does, and it assumes the ICU patient-day layout (`patients` table, `patient_id`). The cannot-verify card names whichever
checker ran.

## Large datasets

Cohort files of several hundred thousand rows load in the browser: the file is read in slices with a progress
percentage, numbers are parsed straight into typed columns, and the summary statistics make single passes.
Rough timings on a laptop: 100,000 rows (8 MB) parse in under a second and 500,000 rows (41 MB) in about three;
the dataset overview takes about 1 s and 6 s. Datasets over about a million cells are not copied into session
storage, so they do not survive a page refresh. Re-import them (or use "Remember on this device").

The browser keeps every row in memory (about 0.9 KB per row for 30 columns), so the practical ceiling is a few
million rows. The backend accepts uploads up to 300 MB by default; set `SECUREQUERY_MAX_CSV_MB` to change that.

## Data dictionary format

When you add a dictionary the dialog first asks how the model should get it: **Use columns from my file**, or **Write the
descriptions myself** (optional: you can also mount with variable names only). The choice is preselected when the column names
make it obvious, left open otherwise, and writing is the only option when the file has no columns at all or cannot be read. A dictionary with just one column can still be used: click **Names** if it lists the variables, or tick **Include** if it holds text, in which case each line that starts with a variable name is attached to that variable. In write mode the
model gets only what you write, and the write page never opens unless you ask for it.

In columns mode you choose which columns of your data dictionary the model gets, and the model uses exactly those. In the import dialog the
dictionary is shown as a table: click **Names** under the column that lists the variable names, and tick **Include** under every
other column you want the model to use as the data dictionary (descriptions, units, allowed values, anything). Greyed columns
are not given to the model, and a "What the model will see" box shows the result for the first variables. With one included
column its text is passed as written; with several, each value is labelled by its column ("Meaning: Age in whole years · Units: years").

The dialog suggests the choice from the column **names** only (variable, variable name, field, name ... for the names; description,
definition, meaning, notes ... or label for what to include), never from what the cells contain. If it cannot tell, it shows an
"Action needed" box and mounting waits until you choose, write the descriptions yourself, use variable names only, or continue
without the dictionary. 

**Write descriptions** gives you a field for each cohort column with your dictionary open beside it: the row for the variable
you are typing is highlighted, each field shows what the dictionary says about it, Enter moves to the next field, you can filter,
show only blanks, and copy a dictionary column into all blank fields. What you write replaces the dictionary's text for that variable.

Any common separator (comma, semicolon, tab, pipe), a title line above the header and UTF-16 files are handled. The cohort file has no required columns: any dataset can be mounted. Datasets with a `patient_id` column get the ICU patient-level counting rules; for other datasets each row is treated as one record unless the dictionary says otherwise, and identifier-like columns (for example `subject_id` or `MRN`) are never profiled for the model.
