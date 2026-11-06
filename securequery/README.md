# SecureQuery

## Run the full stack locally

From this directory, install the web dependencies and start both services:

```bash
npm install
npm run dev:all
```

The web app runs in Next.js. The FastAPI service loads the existing Forge pipeline and reads model settings from the repository-root `.env` file. The API keeps mounted datasets in memory while it runs; refreshing the web app re-mounts the selected dataset from the browser session.

Use synthetic data for local development. Real patient data must use the approved Azure model configuration described in the repository guidance.
