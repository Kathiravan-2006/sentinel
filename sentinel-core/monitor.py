import time, threading, statistics, requests
from ai import diagnose
from datetime import datetime
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

SERVICES = {
    "frontend": "http://localhost:8001",
    "orders":   "http://localhost:8002",
    "payments": "http://localhost:8003",
}
history = {s: [] for s in SERVICES}   # healthy readings only
latest = {}
incidents = []
open_incident = {}
MIN_JUMP = {"mem": 80, "lat": 200, "cpu": 50}   # ignore small changes
strikes = {s: 0 for s in SERVICES}

def now():
    return datetime.now().strftime("%H:%M:%S")

def check(base):
    try:
        requests.get(base + "/", timeout=3)          # fake user traffic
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
    # need 2 bad readings in a row before alerting (filters noise)
    strikes[name] = strikes[name] + 1 if reasons else 0
    return reasons if strikes[name] >= 2 else []

def run_ai(inc, name):
    print(f"[{now()}] 🧠 Asking AI to investigate incident #{inc['id']}...")
    inc["diagnosis"] = diagnose(inc, history[name][-5:])
    d = inc["diagnosis"]
    print(f"[{now()}] 🧠 ROOT CAUSE: {d.get('root_cause')}")
    print(f"           FIX: {d.get('recommended_action')} | confidence {d.get('confidence')}%")
    print(f"           🤖 {d.get('jarvis_line')}")

def loop():
    while True:
        for name, base in SERVICES.items():
            cur = check(base)
            reasons = detect(name, cur)
            cur["healthy"] = not reasons
            cur["time"] = now()
            latest[name] = cur
            if not reasons:
                history[name].append(cur)
                if name in open_incident:
                    inc = open_incident.pop(name)
                    inc["status"] = "resolved"
                    inc["resolved_at"] = now()
                    print(f"[{now()}] ✅ RESOLVED {name}")
            elif name not in open_incident:
                inc = {"id": len(incidents) + 1, "service": name, "status": "open",
                       "started_at": now(), "reasons": reasons, "metrics": cur}
                incidents.append(inc)
                open_incident[name] = inc
                print(f"[{now()}] 🚨 INCIDENT #{inc['id']} on {name}: {reasons}")
                threading.Thread(target=run_ai, args=(inc, name), daemon=True).start()
            else:
                open_incident[name]["reasons"] = reasons
                open_incident[name]["metrics"] = cur
        time.sleep(3)

threading.Thread(target=loop, daemon=True).start()

app = FastAPI(title="Sentinel Monitor")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

@app.get("/status")
def status():
    return latest

@app.get("/incidents")
def get_incidents():
    return incidents[::-1]

@app.get("/history/{service}")
def get_history(service: str):
    return history.get(service, [])[-60:]