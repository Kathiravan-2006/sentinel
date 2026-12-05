# SENTINEL: AI Autonomous Operations

> Don't just monitor systems. Make them resilient.

Sentinel watches a set of microservices, **predicts** failures before they happen, **correlates** alerts across
dependent services to find the real root cause, asks **Gemini** (or its own **knowledge base**) what is wrong,
**heals** the root service with an allow-listed action, and **verifies** that everything recovered. Every incident,
action and lesson is stored in **SQLite**, so Sentinel gets faster and cheaper each time it sees a repeat problem.

Built for TRIVORA 2026 "Project Sentinel".

## Who can use Sentinel?

Sentinel isn't tied to one product. It protects **any application built from connected services**, which is how most modern platforms work:

| Industry | Example apps (type of app) | What Sentinel protects |
|---|---|---|
| E-commerce | Amazon, Flipkart, Myntra | cart, orders, payments |
| Quick commerce & food delivery | Zepto, Blinkit, Swiggy, Zomato | inventory, order routing, delivery tracking |
| Fintech & banking | UPI apps, wallets, banks | payment gateways, transactions |
| Travel & ticketing | IRCTC, MakeMyTrip, BookMyShow | booking flow during Tatkal or sale spikes |
| Streaming & social | OTT, chat apps | high-load media and messaging services |
| SaaS / enterprise | any company's microservices | internal APIs and tools |

**How to connect a new app:** each service exposes `/health` and `/metrics`, you list it with its dependencies in `sentinel-core/config.py`, and Sentinel starts monitoring, predicting, finding root causes and self-healing. A company runs Sentinel inside its own cloud, because healing needs access to its own servers. Our demo store **ShopEase** shows this on a real checkout flow (frontend → orders → payments).

> Example apps show the *type* of system Sentinel fits; they are not users of Sentinel.

```mermaid
flowchart LR
  U[ShopEase customers + synthetic users] --> F[frontend] --> O[orders x1..3] --> P[payments]
  W[Watcher] -- metrics every 3s --> F & O & P
  W --> I[Investigator] --> KB[(SQLite knowledge base)]
  I --> G[Gemini]
  I --> R[Sentinel-RCA on Adaption]
  I --> H[Healer] -- docker compose --> O
  H --> V[Verifier] --> KB
  D[React dashboard] <--> API[FastAPI :9000]
```

## What it does

| Capability (from the problem statement) | How Sentinel does it |
|---|---|
| Monitoring (3.1) | Watcher agent polls CPU, memory, latency, request rate, error rate and dependency-failure rate of every service every 3 s |
| Anomaly detection (3.2) | z-score against each service's own healthy baseline + hard limits + error-rate limit + 2-reading noise filter |
| **Predictive failure** | Linear regression on memory and latency: "Memory will hit 300 MB in ~13 s" opens a *predicted* incident and fixes it before the OOM crash |
| Root cause analysis (3.3) | Gemini reads filtered logs, metrics, baseline, deployments, dependency map and past incidents, and returns JSON with evidence |
| **Alert correlation + dependency map** | Services really call each other (frontend → orders → payments). A payments crash creates 3 alerts; Sentinel merges them into 1 incident, marks payments as root and the others as victims, and heals only the root |
| Autonomous response (3.4) | Restart, recreate, **rollback** (deploy previous version) and **scale out** (extra containers). Auto when safe and confident, otherwise human Approve/Reject |
| Verification (3.5) | Verifier agent requires 2 healthy readings in a row on the root **and every victim**; if not, it tries the next strategy |
| **Multi-agent** | Watcher, Investigator, Healer, Verifier, each with live status and an activity feed on the dashboard |
| **Knowledge base** | SQLite table of (service, failure type, fix) → seen / worked / avg recovery. After 2 successes the AI call is skipped |
| **Prioritisation** | Score 0-100 = severity + business impact + blast radius + duration + urgency; incidents are ranked |
| **Bad deploy + rollback** | Deploy buggy orders v2 → error spike right after deploy → classified as bad deploy → rollback to v1 |
| **Scaling** | Traffic surge overloads orders → scale to 3 containers (load-balanced) → cost advisor suggests scaling back afterwards |
| Reports (3.6) | Per-incident Markdown report and "Save as PDF", plus a full operations report |
| **Cost optimisation** | AI calls, tokens and estimated spend; calls saved by knowledge base and correlation; idle-resource and scale-in tips |
| AI safety (5.1) | Allow-listed actions only, rollback/scale guardrails, AI self-check (evidence grounded? agrees with rules?), confidence threshold, human approval |
| **Adaption Labs** | Verified incidents exported as a prompt/completion dataset and improved with Adaptive Data; Sentinel-RCA (Adaption-hosted model) runs as a backup AI next to Gemini; 3 models compared in an evaluation table (see [docs/ADAPTION.md](docs/ADAPTION.md)) |
| **ShopEase demo store** | Real checkout page at http://localhost:8001/shop (frontend → orders → payments). Customers see "Payment failed" during an incident and green again after Sentinel heals it |
| Extras | JARVIS voice, Ask Sentinel chat (Gemini on live data) with voice input |

## AI evaluation (13 held-out incidents)

| Model | Valid JSON | Correct action | Correct root service | Evidence grounded | Avg latency |
|---|---|---|---|---|---|
| Rules only (no AI) | 100% | 92% | 100% | n/a | 0 ms |
| Gemini (gemini-3.5-flash-lite) | 100% | 85% | 100% | 100% | 2424 ms |
| Sentinel-RCA on Adaption (deepseek-v4-flash) | 77% | 69% | 77% | 77% | 5416 ms |

We tested three Adaption-hosted models on 5 incidents (DeepSeek, GLM 60%, Qwen 40% valid) and kept the best.
**AI order:** Gemini first, Sentinel-RCA as backup, rules as the final safety net. Rules see the same failure-type
guess that is in the prompt, so on these templated rows they are an upper bound; the AI adds grounded explanations
and handles cases the rules get wrong. Run it yourself: `python adaption_eval.py` in `sentinel-core`.

## Project layout

```
sentinel/
├─ docker-compose.yml        demo services (frontend, orders, payments, orders-replica for scaling)
├─ demo-app/service/         one FastAPI service; behaviour set by env vars (calls downstream, v2 bug, chaos)
│  └─ shop.html              ShopEase storefront (served by frontend at /shop)
├─ sentinel-core/            the Sentinel brain (Python, runs on your machine or the VM)
│  ├─ monitor.py             API server + serves the React dashboard   ← you run this
│  ├─ agents.py              Watcher, Investigator, Healer, Verifier + synthetic traffic
│  ├─ detector.py            anomaly detection (z-score, limits, error rates, noise filter)
│  ├─ predictor.py           linear-regression failure prediction
│  ├─ correlator.py          dependency graph, root vs victims
│  ├─ knowledge.py           failure classification + knowledge base
│  ├─ prioritizer.py         incident priority score
│  ├─ ai.py                  Gemini + Sentinel-RCA prompts, guardrails, self-check, Ask Sentinel
│  ├─ healer.py              allow-listed docker compose actions (restart/recreate/rollback/scale)
│  ├─ reports.py             Markdown reports + cost advice
│  ├─ adaption_export.py     incidents -> Adaption dataset (upload / adapt / download)
│  ├─ adaption_eval.py       Gemini vs Sentinel-RCA vs rules on held-out incidents
│  ├─ db.py                  SQLite storage (sentinel.db)
│  ├─ config.py              all settings
│  └─ tests/test_logic.py    unit tests
├─ dashboard/                React + Vite dashboard (dist/ is pre-built)
├─ deploy/                   cloud VM setup script + systemd service
└─ docs/                     architecture, AI implementation, cloud guide, demo script, Adaption
```

## Run it on Windows (step by step)

You need: Docker Desktop (running), Python 3.12, and Node.js 18+ (only if you change the dashboard).

**1. Get the code and set your keys:**

```powershell
git clone https://github.com/Kathiravan-2006/sentinel.git
cd sentinel
copy .env.example .env
```

Open `.env` and paste your `GEMINI_API_KEY` (and optionally `ADAPTION_API_KEY`).

**2. Start the demo services:**

```powershell
docker compose up -d --build
docker compose ps
```

You should see `sentinel-frontend-1`, `sentinel-orders-1`, `sentinel-payments-1` running on ports 8001-8003.

**3. Start Sentinel** (new PowerShell window):

```powershell
cd sentinel-core
python -m venv ..\.venv
..\.venv\Scripts\python.exe -m pip install -r requirements.txt
..\.venv\Scripts\python.exe -m uvicorn monitor:app --port 9000 --no-access-log
```

**4. Open the dashboard:** http://localhost:9000 and the store: http://localhost:8001/shop

The header shows `Gemini · <model>` when your key works, or `Rules mode` when it doesn't. Sentinel still works in rules mode, but
risky fixes wait for your approval.

**5. (Optional) run the unit tests:**

```powershell
cd sentinel-core
..\.venv\Scripts\python.exe -m pytest -q
```

**6. (Optional) change the dashboard:**

```powershell
cd dashboard
npm install
npm run dev      # live-reload at http://localhost:5173 (talks to the backend on 9000)
npm run build    # writes dashboard/dist, which the backend serves on port 9000
```

## Test every feature

Use the **Demo scenarios** panel on the right of the dashboard. Wait about 30 s after starting Sentinel so it learns
the normal baseline first.

| # | Click | What you should see (about 5-20 s) |
|---|---|---|
| 1 | **Crash payments** | Payments card turns red, then frontend and orders show "DEP FAIL". The dependency map shows payments as **ROOT CAUSE** and the other two as **VICTIM**. One incident with "🔗 +2 correlated". Auto-restart of payments only, Verifier checks all 3, ✅ resolved |
| 2 | **Crash payments** two more times | The third time the incident says "📚 Knowledge base: Seen 2 time(s) before… → AI call skipped" and "AI calls saved" goes up |
| 3 | **Memory leak in orders** | Orders card shows "🔮 Memory hits 300MB in ~15s". Incident tagged **PREDICTED** and fixed before the container hits its 450 MB limit and crashes |
| 4 | **Deploy buggy orders v2** | Orders shows version v2 and about 45 % errors. Incident type **bad deploy**, action **rollback** (back to v1). Approve if asked. Orders returns to v1 |
| 5 | **Traffic surge** | 30 requests/s for 60 s. Orders CPU spikes → **traffic surge** → **scale** to 3 containers; orders req/s per container drops. After the surge, Cost panel shows "Scale orders back to 1 container" with an **Apply** button |
| 6 | **CPU spike in orders** | Runaway loop → restart |
| 7 | Incident detail → **⬇ Report (Markdown)** / **🖨 Save as PDF**; header **⬇ Full report** | Downloadable reports |
| 8 | **Ask Sentinel**: "What is broken right now?" | Gemini answers from live data; the answer is spoken |
| 9 | Stop Sentinel (Ctrl+C) and start it again | All incidents, timelines and knowledge base are still there (SQLite) |
| 10 | Open http://localhost:8001/shop, tick **Keep ordering every 2 s**, then **Crash payments** | Store turns red ("Payment failed"), Sentinel heals payments, store turns green again |

To start the demo with an empty history, stop Sentinel and delete `sentinel-core\sentinel.db`.

## API (for the curious)

`GET /api/status`, `/api/incidents`, `/api/incidents/{id}`, `/api/series`, `/api/agents`, `/api/knowledge`,
`/api/cost`, `/api/deployments`, `/api/incidents/{id}/report.md`, `/api/report.md`, `/api/adaption/dataset.jsonl`;
`POST /api/incidents/{id}/approve|reject`, `/api/chaos/{service}/{memory|cpu|crash|traffic}`,
`/api/deploy/orders/{v1|v2}`, `/api/scale/orders/{extra}`, `/api/ask`. Interactive docs at http://localhost:9000/docs.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [AI implementation](docs/AI_IMPLEMENTATION.md)
- [Cloud deployment (Google Cloud)](docs/CLOUD_DEPLOYMENT.md)
- [3-minute demo script, slides and video](docs/DEMO_SCRIPT.md)
- [Adaption Labs: dataset, Sentinel-RCA model, evaluation](docs/ADAPTION.md)

## Third-party components (disclosure)

FastAPI, Uvicorn, Requests, psutil, python-dotenv, Google Gen AI SDK (Gemini), Adaption Labs SDK/API, SQLite, Docker / Docker Compose,
React, Vite, Recharts, browser Web Speech API. AI coding assistants were used during development.
