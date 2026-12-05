# What changed from v1

| File | Status | Why |
|---|---|---|
| `docker-compose.yml` | changed | services call each other (frontend → orders → payments), orders version via `ORDERS_VERSION`, `orders-replica` for scaling, 450 MB memory limit, fixed project name `sentinel` |
| `demo-app/service/main.py` | changed | downstream calls with load balancing, dependency-error counter, v2 bug, real CPU work per request, async health/metrics, memory leak that really uses RAM |
| `demo-app/service/requirements.txt` | changed | + requests |
| `sentinel-core/monitor.py` | rewritten | now only the API server (`/api/...`) + serves the React build. Same run command |
| `sentinel-core/ai.py` | rewritten | richer prompt (victims, deployments, history), guardrails, self-check, token logging, Ask Sentinel |
| `sentinel-core/healer.py` | rewritten | restart / recreate / rollback / scale, version-aware |
| `sentinel-core/agents.py` | new | Watcher, Investigator, Healer, Verifier + traffic generator |
| `sentinel-core/detector.py` | new | anomaly detection (was inside monitor.py) + error rates |
| `sentinel-core/predictor.py` | new | linear-regression prediction |
| `sentinel-core/correlator.py` | new | dependency map, root vs victims |
| `sentinel-core/knowledge.py` | new | failure classification + knowledge base |
| `sentinel-core/prioritizer.py` | new | priority score |
| `sentinel-core/reports.py` | new | Markdown reports, cost advice |
| `sentinel-core/db.py` | new | SQLite |
| `sentinel-core/config.py` | new | all settings |
| `sentinel-core/requirements.txt` | new | Python packages for Sentinel |
| `sentinel-core/tests/test_logic.py` | new | 16 unit tests |
| `dashboard/` | replaced | `index.html` single page → React + Vite app (`src/`), pre-built in `dist/` |
| `deploy/` | new | Google Cloud VM setup script + systemd service |
| `docs/` | new | architecture, AI implementation, cloud guide, demo script |
| `.env.example`, `.gitignore`, `README.md` | new/changed | setup help; `.env` stays secret |

## Update 2: Adaption Labs

| File | Status | Why |
|---|---|---|
| `sentinel-core/adaption_export.py` | new | incidents → prompt/completion dataset, train/test split, Adaption upload / augment / invent / download |
| `sentinel-core/adaption_eval.py` | new | accuracy table: rules vs Gemini vs Sentinel-RCA |
| `sentinel-core/ai.py` | changed | optional Sentinel-RCA step (OpenAI-compatible, Adaption by default), `AI_ORDER`, robust JSON parsing, prompt builder shared with the export |
| `sentinel-core/config.py` | changed | Adaption settings; Gemini default + fallback `gemini-3.5-flash-lite` |
| `sentinel-core/monitor.py` | changed | `GET /api/adaption/dataset.jsonl`; header shows the AI chain |
| `sentinel-core/agents.py`, `reports.py` | changed | wording only |
| `sentinel-core/requirements.txt` | changed | + adaption |
| `sentinel-core/tests/test_logic.py` | changed | 19 tests |
| `docs/ADAPTION.md` | new | click-by-click guide + pitch |
| `README.md`, `.env.example`, `.gitignore`, `CHANGES.md` | changed | docs and settings |

## Cloud deployment update

| File | Status | Why |
|---|---|---|
| `deploy/setup-vm.sh` | rewritten | one command on a fresh VM; asks for the Gemini key, adds 2 GB swap, serves on port 80 (no extra firewall rule), works from any folder, safe to re-run for updates, prints the public links |
| `deploy/sentinel.service` | changed | template filled in by the script; allowed to use port 80 |
| `docs/CLOUD_DEPLOYMENT.md` | rewritten | beginner step-by-step guide (Google Cloud free trial) |

# Render cloud mode (always-on link)

Set `SENTINEL_MODE=cloud` (the root `Dockerfile` does this) to run everything in one container on Render.
Local docker mode is unchanged: every new setting is off unless cloud mode is on. See `docs/RENDER_DEPLOY.md`.

| File | Status | Why |
|---|---|---|
| `Dockerfile`, `.dockerignore` | new | one-container image for Render, listens on `$PORT` |
| `render.yaml` | new | optional Render Blueprint (free plan, Docker, health check `/healthz`) |
| `sentinel-core/procman.py` | new | runs frontend / orders / payments as processes; restart, rolling deploy / rollback, scale out |
| `sentinel-core/svcboot.py` | new | pre-loaded fork server, so a restart takes ~1 s on 0.1 CPU |
| `sentinel-core/config.py` | changed | `SENTINEL_MODE`; smaller traffic, memory and latency limits in cloud mode |
| `sentinel-core/healer.py` | changed | uses procman instead of docker compose in cloud mode |
| `sentinel-core/ai.py` | changed | reads service logs from procman in cloud mode |
| `sentinel-core/monitor.py` | changed | starts the demo services in cloud mode, `/healthz` |
| `sentinel-core/agents.py` | changed | metrics poll timeout is a setting (5 s in cloud mode) |
| `demo-app/service/main.py` | changed | optional cloud settings: orders pool file, per-copy capacity, leak size, OOM limit, CPU as % of quota |
| `docs/RENDER_DEPLOY.md` | new | how cloud mode works and how to deploy |
