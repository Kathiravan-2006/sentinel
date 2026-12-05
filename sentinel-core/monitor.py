import time, threading, statistics, requests
import os
from fastapi.responses import FileResponse
from datetime import datetime
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from ai import diagnose
from healer import execute, plan_for

SERVICES = {
    "frontend": "http://localhost:8001",
    "orders":   "http://localhost:8002",
    "payments": "http://localhost:8003",
}
AUTO_CONFIDENCE = 80     # AI must be this sure to fix without asking
history = {s: [] for s in SERVICES}
latest, incidents, open_incident = {}, [], {}
MIN_JUMP = {"mem": 80, "lat": 200, "cpu": 50}
strikes = {s: 0 for s in SERVICES}
series = {s: [] for s in SERVICES}   # every reading, for charts

def now():
    return datetime.now().strftime("%H:%M:%S")

def log(inc, text):
    inc.setdefault("timeline", []).append({"time": now(), "event": text})
    print(f"[{now()}] #{inc['id']} {text}")

def check(base):
    try:
        requests.get(base + "/", timeout=3)
        m = requests.get(base + "/metrics", timeout=3).json()
        return {"up": True, "cpu": m["cpu_percent"], "mem": m["memory_mb"],
                "lat": m["latency_ms"], "errors": m["errors"]}
    except Exception:
        return {"up": False, "cpu": 0, "mem": 0, "lat": 0, "errors": 0}

def detect(name, cur):
    if not cur["up"]:
        return ["Service is DOWN (not responding)"]
    reasons = []
    h = history[name][-20:]
    if len(h) >= 5:
        for key, label in [("mem", "Memory"), ("lat", "Latency"), ("cpu", "CPU")]:
            vals = [x[key] for x in h]
            mean = statistics.mean(vals)
            sd = statistics.pstdev(vals) or 1
            z = (cur[key] - mean) / sd
            if z > 3 and cur[key] - mean > MIN_JUMP[key]:
                reasons.append(f"{label} anomaly: {cur[key]} vs normal {mean:.1f} (z-score {z:.1f})")
    if cur["mem"] > 300:
        reasons.append(f"Memory {cur['mem']} MB is above the 300 MB safe limit")
    if cur["lat"] > 500:
        reasons.append(f"Response time {cur['lat']} ms is above 500 ms")
    strikes[name] = strikes[name] + 1 if reasons else 0
    return reasons if strikes[name] >= 2 else []

def run_ai(inc, name):
    log(inc, "🧠 AI investigating logs and metrics...")
    d = diagnose(inc, history[name][-5:])
    inc["diagnosis"] = d
    log(inc, f"🧠 Root cause: {d.get('root_cause')}")
    log(inc, f"🤖 {d.get('jarvis_line')}")
    action = d.get("recommended_action", "none")
    is_down = any("DOWN" in r for r in inc["reasons"])
    safe = (not d.get("risky")) and int(d.get("confidence", 0)) >= AUTO_CONFIDENCE
    if action == "none" and not is_down:
        log(inc, "AI recommends no action. Watching.")
    elif is_down or safe:
        log(inc, f"⚡ Auto-approved '{action}' (safe, confidence {d.get('confidence')}%)")
        heal(inc, name, action)
    else:
        inc["status"] = "awaiting_approval"
        log(inc, f"⏸ Waiting for human approval to '{action}'")

def heal(inc, name, first_action):
    inc["status"] = "healing"
    for action in plan_for(first_action):
        log(inc, f"🔧 Executing: {action} {name}")
        ok, out = execute(action, name)
        inc.setdefault("actions", []).append({"time": now(), "action": action, "success": ok, "output": out})
        if not ok:
            log(inc, f"❌ {action} command failed, trying next fix")
            continue
        inc["status"] = "verifying"
        log(inc, "🔍 Verifying recovery...")
        for _ in range(12):                      # up to ~36 seconds
            time.sleep(3)
            if inc["status"] == "resolved":
                log(inc, f"✅ Verified healthy after '{action}'")
                return
        log(inc, f"⚠️ '{action}' did not fix it, trying next strategy")
    inc["status"] = "failed"
    log(inc, "🛑 All fixes failed. Human engineer needed.")

def loop():
    while True:
        for name, base in SERVICES.items():
            cur = check(base)
            reasons = detect(name, cur)
            cur["healthy"] = not reasons
            cur["time"] = now()
            latest[name] = cur
            series[name] = (series[name] + [{"t": cur["time"], "mem": cur["mem"], "lat": cur["lat"], "cpu": cur["cpu"]}])[-60:]
            if not reasons:
                history[name].append(cur)
                if name in open_incident:
                    inc = open_incident.pop(name)
                    inc["status"] = "resolved"
                    inc["resolved_at"] = now()
                    log(inc, f"✅ RESOLVED {name}")
            elif name not in open_incident:
                inc = {"id": len(incidents) + 1, "service": name, "status": "open",
                       "started_at": now(), "reasons": reasons, "metrics": cur}
                incidents.append(inc)
                open_incident[name] = inc
                log(inc, f"🚨 INCIDENT on {name}: {reasons}")
                threading.Thread(target=run_ai, args=(inc, name), daemon=True).start()
            else:
                open_incident[name]["reasons"] = reasons
                open_incident[name]["metrics"] = cur
        time.sleep(3)

threading.Thread(target=loop, daemon=True).start()

app = FastAPI(title="Sentinel")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

def find(inc_id):
    for inc in incidents:
        if inc["id"] == inc_id:
            return inc
    raise HTTPException(404, "Incident not found")

@app.get("/status")
def status():
    return latest

@app.get("/incidents")
def get_incidents():
    return incidents[::-1]

@app.get("/history/{service}")
def get_history(service: str):
    return history.get(service, [])[-60:]

@app.post("/incidents/{inc_id}/approve")
def approve(inc_id: int):
    inc = find(inc_id)
    if inc["status"] != "awaiting_approval":
        return {"message": f"Incident is {inc['status']}, nothing to approve"}
    action = inc.get("diagnosis", {}).get("recommended_action", "restart")
    log(inc, f"👤 Human APPROVED '{action}'")
    threading.Thread(target=heal, args=(inc, inc["service"], action), daemon=True).start()
    return {"message": "Approved, healing started"}

@app.post("/incidents/{inc_id}/reject")
def reject(inc_id: int):
    inc = find(inc_id)
    inc["status"] = "rejected"
    log(inc, "👤 Human REJECTED the fix")
    return {"message": "Rejected"}

@app.get("/series")
def get_series():
    return series

@app.post("/chaos/{service}/{kind}")
def chaos(service: str, kind: str):
    try:
        requests.post(f"{SERVICES[service]}/chaos/{kind}", timeout=2)
    except Exception:
        pass   # a crash closes the connection, which is expected
    return {"message": f"Chaos '{kind}' injected into {service}"}

@app.get("/")
def dashboard():
    return FileResponse(os.path.join(os.path.dirname(__file__), "..", "dashboard", "index.html"))    