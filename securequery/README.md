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
