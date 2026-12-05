# Sentinel architecture

## Components

```mermaid
flowchart TB
  subgraph Docker["Docker Compose (demo infrastructure)"]
    FE["frontend :8001"] -->|HTTP| POOL{{"orders-pool (DNS load balancing)"}}
    POOL --> OR["orders :8002 (v1 or v2)"]
    POOL --> RP["orders-replica x0..2 (scale profile)"]
    OR -->|HTTP| PA["payments :8003"]
    RP -->|HTTP| PA
  end

  subgraph Core["sentinel-core (Python, FastAPI :9000)"]
    TR["Synthetic traffic\n2 req/s, surge 30 req/s"]
    WA["👁 Watcher\ndetector + predictor + correlator"]
    IN["🧠 Investigator\nknowledge base → Gemini → guardrails → self-check"]
    HE["🔧 Healer\nallow-listed docker compose actions"]
    VE["✅ Verifier\n2 healthy readings on root + victims"]
    DB[("SQLite\nincidents · timeline · actions\nknowledge · deployments · ai_usage")]
    API["REST API /api/*"]
  end

  GEM["Google Gemini API"]
  UI["React dashboard\n(served from dashboard/dist)"]
  OP["Operator\napprove / reject / ask"]

  TR --> FE
  WA -->|"/metrics every 3 s"| FE & OR & PA
  WA -->|new incident| IN
  IN -->|lookup / record| DB
  IN -->|"prompt (filtered logs + metrics)"| GEM
  IN -->|safe & confident| HE
  IN -->|risky or unsure| API
  OP --> UI --> API
  API -->|approve| HE
  HE -->|restart / recreate / rollback / scale| Docker
  HE --> VE
  VE -->|outcome| DB
  WA & IN & HE & VE --> DB
```

## Incident lifecycle

```mermaid
sequenceDiagram
  participant W as Watcher
  participant I as Investigator
  participant K as Knowledge base
  participant G as Gemini
  participant H as Healer
  participant V as Verifier
  participant O as Operator
  W->>W: poll metrics, z-score, limits, error rates, trend prediction
  W->>W: correlate alerts on the dependency map (root vs victims)
  W->>I: open incident (root service, victims, failure type, priority)
  I->>K: same service + same failure type before?
  alt known fix worked ≥ 2 times (≥ 80 %)
    K-->>I: use that fix, skip AI call
  else
    I->>G: logs + metrics + baseline + deployments + history
    G-->>I: JSON root cause, evidence, action, confidence
    I->>I: guardrails + self-check
  end
  alt service down OR (safe AND confidence ≥ 80 AND self-check passed)
    I->>H: auto-approved action
  else
    I->>O: awaiting approval
    O->>H: approve
  end
  H->>H: run allow-listed command on ROOT only
  H->>V: verify
  V->>V: root + all victims healthy twice in a row?
  alt healthy
    V->>K: record success + time to recover
  else
    V->>H: try next strategy (recreate...)
  end
```

## Data flow and design decisions

| Decision | Why |
|---|---|
| Metrics pulled over HTTP (`/metrics`) every 3 s | Simple, no agent installation; works the same on a laptop and a VM |
| Synthetic traffic generator inside Sentinel | Real requests flow through the dependency chain, so latency, error rate and cascades are real, not faked |
| z-score + limits + 2-strike filter | Catches both "unusual for this service" and "dangerous in absolute terms" while ignoring one-off spikes |
| Linear regression over the last 4-8 readings | Cheap, explainable prediction with R² as a quality gate; good enough to beat a memory leak to its OOM crash |
| Correlation on a declared dependency graph | Deterministic, explainable root-vs-victim decision; Gemini can confirm or override within the incident's services |
| SQLite | Zero setup, single file, survives restarts, perfect for one node; swap for Postgres when multi-node |
| Docker Compose as the control plane | Real restarts, real rollbacks (env-versioned image), real horizontal scaling with DNS load balancing |
| Extra replicas as a separate profile service without host ports | `--scale` never collides on fixed ports; primary keeps port 8002 for monitoring |
| Allow-listed commands only | The AI can never run arbitrary shell; it can only pick from restart/recreate/rollback/scale/none |

## Reliability and scalability

- Every agent step is wrapped in error handling; if Gemini fails Sentinel uses the next model, then rules.
- Open incidents are closed cleanly on restart; history and knowledge stay.
- Monitoring is parallel (one thread per service), so a hung service cannot block the others.
- Health endpoints are `async`, so they answer even when worker threads are saturated.
- To scale Sentinel itself: move SQLite to Cloud SQL/Postgres, run the Watcher per cluster, and replace Docker
  Compose actions with the Kubernetes API (`kubectl rollout undo`, HPA) — the agent design stays the same.
