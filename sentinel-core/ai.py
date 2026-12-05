import os, json, subprocess, time
from dotenv import load_dotenv
from google import genai

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
load_dotenv(os.path.join(ROOT, ".env"))
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
MODEL = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
ALLOWED_ACTIONS = ["restart", "scale", "rollback", "none"]

def get_logs(service, n=30):
    try:
        out = subprocess.run(["docker", "compose", "logs", service, "--tail", str(n), "--no-color"],
                             cwd=ROOT, capture_output=True, text=True, timeout=15)
        lines = [l for l in out.stdout.splitlines() if "/chaos" not in l]
        return "\n".join(lines)[-4000:]
    except Exception as e:
        return f"(could not read logs: {e})"

PROMPT = """You are Sentinel, a JARVIS-style AI site reliability engineer.
An incident was detected. Use ONLY the evidence below to find the root cause.

Service: {service}
Detector reasons: {reasons}
Current metrics: {metrics}
Normal baseline (recent healthy readings): {baseline}
Service dependencies: frontend -> orders -> payments
Recent logs:
{logs}

Reply ONLY with JSON in this exact shape:
{{"summary": "one line", "root_cause": "clear explanation",
 "evidence": ["exact log line or metric that proves it"],
 "confidence": 0-100, "severity": "low|medium|high|critical",
 "recommended_action": "restart|scale|rollback|none",
 "action_reason": "why this fix", "risky": true or false,
 "jarvis_line": "Sir, ... (one short spoken sentence)"}}"""

def rule_based(inc):
    # backup if the AI fails, so the demo never breaks
    down = any("DOWN" in r for r in inc["reasons"])
    return {"summary": f"{inc['service']} unhealthy", "root_cause": "; ".join(inc["reasons"]),
            "evidence": inc["reasons"], "confidence": 50, "severity": "high",
            "recommended_action": "restart", "action_reason": "Restart clears crashed or leaking process",
            "risky": not down, "jarvis_line": f"Sir, {inc['service']} needs attention.", "source": "rules"}

def diagnose(inc, baseline):
    logs = get_logs(inc["service"])
    prompt = PROMPT.format(service=inc["service"], reasons=inc["reasons"],
                           metrics=inc["metrics"], baseline=baseline, logs=logs)
    result = None
    for model in [MODEL, "gemini-2.5-flash", "gemini-2.5-flash-lite"]:
        for attempt in range(2):
            try:
                r = client.models.generate_content(model=model, contents=prompt,
                                                   config={"response_mime_type": "application/json"})
                result = json.loads(r.text)
                result["source"] = f"gemini ({model})"
                break
            except Exception as e:
                print(f"AI error on {model} (try {attempt + 1}):", str(e)[:120])
                time.sleep(2)
        if result:
            break
    if not result:
        result = rule_based(inc)
    # guardrails: check what the AI says before we trust it
    if result.get("recommended_action") not in ALLOWED_ACTIONS:
        result["recommended_action"] = "none"
    if not result.get("evidence"):
        result["confidence"] = min(int(result.get("confidence", 0)), 40)
    result["logs_used"] = logs[-1500:]
    return result