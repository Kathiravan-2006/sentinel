# AI implementation

Sentinel combines **statistical AI** (fast, cheap, always on) with **generative AI** (deep reasoning when needed)
and a **learning memory** that decides when the expensive model is not needed at all.

## 1. Statistical layer (every 3 seconds, no API cost)

| Technique | File | What it does |
|---|---|---|
| z-score anomaly detection | `detector.py` | Compares CPU, memory and latency with the service's own last 20 healthy readings; alert when z > 3 *and* the jump is meaningful (80 MB, 200 ms, 50 % CPU) |
| Hard limits | `detector.py` | Memory > 300 MB, latency > 500 ms, CPU > 85 %, error rate > 20 %, dependency failures > 20 % |
| Noise filter | `detector.py` | An alert must be seen in 2 readings in a row |
| Linear regression prediction | `predictor.py` | Least-squares line through the last 4-8 readings of memory and latency. Alert when slope is positive and steep, R² ≥ 0.85 and the limit will be crossed within 90 s. Output: "Memory rising 9.3 MB/s (R²=0.96); will hit 300 MB in ~17 s" |
| Alert correlation | `correlator.py` | Walks the dependency graph. A service whose symptoms are only "cascade-type" (dependency failures, latency, errors) while something it depends on is misbehaving is a **victim**; otherwise it is a **root**. Victims join the root's incident |
| Failure classification | `knowledge.py` | crash, memory leak, CPU spike, traffic surge (high CPU/latency + high request rate), bad deploy (errors within 15 min of a deploy), error spike, high latency |
| Prioritisation | `prioritizer.py` | severity (10-40) + business impact (payments 30, orders 25, frontend 20) + blast radius (7 per victim) + duration (2 per minute, max 16) + urgency (+10 if a prediction is < 30 s away) |

## 2. Knowledge base (learning from history)

Table `knowledge(service, failure_type, action, seen, successes, total_recovery_s)`, written by the Verifier after
every verified (or failed) fix. Before calling Gemini, the Investigator looks up the same service + failure type:

- "Never seen before" → ask Gemini.
- A fix that worked **at least 2 times with ≥ 80 % success** → apply it directly, **skip the AI call**,
  confidence = 70 + 25 × success rate. The dashboard shows "Seen N times, restart worked X/N".
- If a known fix starts failing, its success rate drops and Sentinel goes back to asking Gemini.

## 3. Generative AI: Google Gemini

- SDK: `google-genai`. Model from `GEMINI_MODEL` (default `gemini-4-hydrogen`), then fallbacks
  `gemini-2.5-flash` → `gemini-2.5-flash-lite`, 2 tries each, then rule-based diagnosis. The demo never breaks.
- JSON mode (`response_mime_type: application/json`).
- **Prompt input:** suspected root (from correlation), victims, dependency map, rule-based failure type,
  detector signals, prediction, current metrics vs. healthy baseline, recent deployments, knowledge-base history,
  last ~3.5 KB of the root's logs and a few lines from each victim. Logs are filtered first (no `/metrics`,
  `/health` or chaos lines) to reduce tokens.
- **Output schema:** `summary, root_cause, root_cause_service, evidence[], confidence, severity,
  recommended_action, action_reason, alternative_action, risky, jarvis_line`.
- **Ask Sentinel chat:** same model, answers in 2-4 sentences using only a JSON snapshot of live status, open and
  recent incidents, knowledge base and deployments. Falls back to a rules summary.

## 4. Evaluation of AI output (requirement 5.1)

Each diagnosis gets an automatic self-check, shown on the dashboard and in the report:

| Check | How |
|---|---|
| Evidence grounded | Each evidence item's key words must appear in the logs/metrics that were actually sent |
| Agrees with rules | Is the recommended action the standard fix for the classified failure type? (shown, not required) |
| Root inside incident | `root_cause_service` must be one of the incident's services |
| Passed | grounded ≥ 1 and root inside incident |

Plus outcome-based evaluation: the Verifier records whether the AI's fix actually worked, which feeds the knowledge
base. Over time the dashboard shows the real success rate of each fix.

## 5. Guardrails and responsible use

- **Allow-list:** the AI can only choose `restart, recreate, scale, rollback, none`; anything else becomes `none`.
- **Rollback guard:** only if a recorded deploy exists and the service still runs that version; otherwise restart.
- **Scale guard:** only scalable services, at most 3 containers.
- **Confidence cap:** no evidence → confidence ≤ 40; failed self-check → ≤ 60 (forces human approval).
- **Auto-execution rule:** service down, OR (not risky AND confidence ≥ 80 AND self-check passed), OR a proven
  knowledge-base fix. Everything else waits for a human **Approve / Reject**.
- **Root-only healing:** victims are never touched.
- **Fallback chain:** after a failed fix, the next strategy (alternative → restart → recreate), then "human needed".
- **Data handling:** only service logs and metrics are sent to Gemini; the API key stays in `.env` (git-ignored);
  every AI call is logged (model, tokens) in `ai_usage` for cost tracking and audit.

## 6. Cost awareness

`ai_usage` stores tokens per call; the Cost panel estimates spend (prices configurable via `AI_PRICE_IN/OUT`) and
counts calls avoided by the knowledge base and by correlation (one AI call per incident, not per alert).
