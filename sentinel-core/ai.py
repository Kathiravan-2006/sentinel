"""Gemini integration: root cause analysis, Ask Sentinel chat.
Every AI answer goes through guardrails and a self-check before Sentinel trusts it.
If Gemini is unavailable, rule-based logic keeps the demo working."""
import json, re, subprocess, time
import config, db
from knowledge import DEFAULT_ACTION

ALLOWED_ACTIONS = ["restart", "recreate", "scale", "rollback", "none"]
_client = None


def client():
    global _client
    if _client is None and config.GEMINI_API_KEY:
        try:
            from google import genai
            _client = genai.Client(api_key=config.GEMINI_API_KEY)
        except Exception as e:
            print("Gemini client not available:", e)
    return _client


def get_logs(service, n=40):
    """Recent container logs, with noise removed (saves tokens = saves money)."""
    try:
        out = subprocess.run(["docker", "compose", "logs", service, "--tail", str(n), "--no-color"],
                             cwd=config.ROOT, capture_output=True, text=True, timeout=15)
        lines = out.stdout.splitlines()
        keep = [l for l in lines if "/chaos" not in l and '"GET /metrics' not in l and '"GET /health' not in l]
        return "\n".join(keep)[-3500:], len(lines) - len(keep)
    except Exception as e:
        return f"(could not read logs: {e})", 0


def _call(prompt, purpose, json_mode=True):
    """Try the configured model, then cheaper fallbacks. Returns (text, model) or (None, None)."""
    c = client()
    if not c:
        return None, None
    for model in [config.GEMINI_MODEL] + [m for m in config.FALLBACK_MODELS if m != config.GEMINI_MODEL]:
        for attempt in range(2):
            try:
                cfg = {"response_mime_type": "application/json"} if json_mode else None
                r = c.models.generate_content(model=model, contents=prompt, config=cfg)
                u = getattr(r, "usage_metadata", None)
                db.add_ai_usage(purpose, model,
                                getattr(u, "prompt_token_count", None) or len(prompt) // 4,
                                getattr(u, "candidates_token_count", None) or len(r.text or "") // 4)
                return r.text, model
            except Exception as e:
                print(f"AI error on {model} (try {attempt + 1}):", str(e)[:150])
                time.sleep(1.5)
    return None, None


PROMPT = """You are Sentinel, a JARVIS-style AI site reliability engineer.
An incident was detected. Use ONLY the evidence below.

Suspected root service (from dependency correlation): {service}
Affected upstream services (victims): {victims}
Dependency map: frontend -> orders -> payments (arrow = "calls")
Failure type guess from rules: {failure_type}
Detector signals: {signals}
Prediction (trend analysis): {prediction}
Current metrics: {metrics}
Normal baseline (recent healthy readings): {baseline}
Recent deployments: {deploys}
Past incidents of this kind (knowledge base): {kb}
Logs of {service}:
{logs}
Logs of victims (short):
{victim_logs}

Allowed actions: restart (restart container), recreate (fresh container),
scale (add replicas, only for traffic/CPU overload on orders),
rollback (return to the previous version, only after a bad deploy), none.

Reply ONLY with JSON in this exact shape:
{{"summary": "one line", "root_cause": "clear explanation",
 "root_cause_service": "frontend|orders|payments",
 "evidence": ["exact log line or metric copied from above that proves it"],
 "confidence": 0-100, "severity": "low|medium|high|critical",
 "recommended_action": "restart|recreate|scale|rollback|none",
 "action_reason": "why this fix", "alternative_action": "next fix if the first fails",
 "risky": true or false,
 "jarvis_line": "Sir, ... (one short spoken sentence)"}}"""


def rule_based(ctx):
    ft = ctx["failure_type"]
    action = DEFAULT_ACTION.get(ft, "restart")
    down = ft == "crash"
    texts = [s["text"] for s in ctx["signals"]]
    causes = {
        "crash": "The process exited and stopped answering health checks.",
        "memory_leak": "Memory grows steadily, typical of a cache or leak that never frees memory.",
        "cpu_spike": "A runaway loop is using the CPU and slowing every request.",
        "traffic_surge": "Request volume is far above normal and one container cannot keep up.",
        "bad_deploy": "Errors started right after a new version was deployed.",
        "high_latency": "Responses became slow compared with the normal baseline.",
        "error_spike": "The service is returning server errors.",
    }
    return {"summary": f"{ctx['service']}: {ft.replace('_', ' ')}",
            "root_cause": causes.get(ft, "; ".join(texts)),
            "root_cause_service": ctx["service"], "evidence": texts,
            "confidence": 70 if down or ft in ("bad_deploy", "traffic_surge") else 55,
            "severity": "critical" if down else "high", "recommended_action": action,
            "action_reason": f"Standard fix for {ft.replace('_', ' ')}", "alternative_action": "recreate",
            "risky": not down and action not in ("rollback", "scale"),
            "jarvis_line": f"Sir, {ctx['service']} has a {ft.replace('_', ' ')}. I recommend {action}.",
            "source": "rules (AI unavailable)"}


def evaluate(result, ctx, logs):
    """Self-check of the AI answer, shown on the dashboard (AI evaluation)."""
    haystack = (logs + json.dumps(ctx["metrics"]) + " ".join(s["text"] for s in ctx["signals"])).lower()
    grounded = 0
    ev = result.get("evidence") or []
    for e in ev:
        words = [w for w in re.findall(r"[a-z0-9_.%]{4,}", str(e).lower())][:8]
        if words and sum(w in haystack for w in words) >= max(1, len(words) // 2):
            grounded += 1
    agrees = result.get("recommended_action") == DEFAULT_ACTION.get(ctx["failure_type"])
    root_ok = result.get("root_cause_service") in ([ctx["service"]] + ctx["victims"])
    passed = (grounded >= 1) and root_ok
    return {"evidence_grounded": f"{grounded}/{len(ev)}", "agrees_with_rules": agrees,
            "root_in_incident": root_ok, "passed": passed}


def diagnose(ctx):
    """ctx: service, victims, failure_type, signals, metrics, baseline, prediction, deploys, kb."""
    logs, dropped = get_logs(ctx["service"])
    victim_logs = "\n".join(get_logs(v, 6)[0][-400:] for v in ctx["victims"]) or "(none)"
    prompt = PROMPT.format(service=ctx["service"], victims=ctx["victims"] or "none",
                           failure_type=ctx["failure_type"], signals=[s["text"] for s in ctx["signals"]],
                           prediction=(ctx.get("prediction") or {}).get("text", "none"),
                           metrics=ctx["metrics"], baseline=ctx["baseline"], deploys=ctx["deploys"],
                           kb=ctx["kb"]["text"], logs=logs, victim_logs=victim_logs)
    text, model = _call(prompt, "diagnosis")
    result = None
    if text:
        try:
            result = json.loads(text)
            if isinstance(result, list):
                result = result[0]
            result["source"] = f"gemini ({model})"
        except Exception as e:
            print("AI returned bad JSON:", e)
    if not result:
        result = rule_based(ctx)

    # ---- guardrails: never trust the AI blindly ----
    notes = []
    if result.get("recommended_action") not in ALLOWED_ACTIONS:
        notes.append(f"action '{result.get('recommended_action')}' not allowed -> none")
        result["recommended_action"] = "none"
    if result.get("recommended_action") == "rollback" and not ctx.get("can_rollback"):
        notes.append("no previous version to roll back to -> restart")
        result["recommended_action"] = "restart"
    if result.get("recommended_action") == "scale" and not ctx.get("can_scale"):
        notes.append(f"{ctx['service']} cannot be scaled further -> restart")
        result["recommended_action"] = "restart"
    if result.get("root_cause_service") not in [ctx["service"]] + ctx["victims"]:
        result["root_cause_service"] = ctx["service"]
    try:
        result["confidence"] = max(0, min(100, int(result.get("confidence", 0))))
    except Exception:
        result["confidence"] = 0
    if not result.get("evidence"):
        result["confidence"] = min(result["confidence"], 40)
        notes.append("no evidence given -> confidence capped at 40")
    result["evaluation"] = evaluate(result, ctx, logs)
    if not result["evaluation"]["passed"]:
        result["confidence"] = min(result["confidence"], 60)
        notes.append("self-check failed -> needs human approval")
    result["guardrail_notes"] = notes
    result["logs_used"] = logs[-1500:]
    result["log_lines_filtered"] = dropped
    result["prompt_chars"] = len(prompt)
    return result


ASK_PROMPT = """You are Sentinel, a calm JARVIS-style AI operations assistant.
Answer the operator's question in 2-4 short sentences using ONLY this live data.
Address them as "Sir". If the data does not contain the answer, say so.

Live data (JSON):
{context}

Question: {question}"""


def ask(question, context):
    text, model = _call(ASK_PROMPT.format(context=json.dumps(context, default=str)[:6000], question=question),
                        "chat", json_mode=False)
    if text:
        return {"answer": text.strip(), "source": f"gemini ({model})"}
    # fallback answer without AI
    bad = [s for s, v in context.get("services", {}).items() if not v.get("healthy")]
    open_inc = context.get("open_incidents", [])
    if not bad and not open_inc:
        ans = "Sir, all systems are nominal. Every service is healthy."
    else:
        ans = (f"Sir, {len(open_inc)} incident(s) are open. Unhealthy: {', '.join(bad) or 'none'}. "
               + " ".join(f"#{i['id']} {i['service']}: {i.get('failure_type')} ({i.get('status')})." for i in open_inc[:3]))
    return {"answer": ans, "source": "rules (AI unavailable)"}
