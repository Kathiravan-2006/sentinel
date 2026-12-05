import os, time, logging, threading
import psutil
from fastapi import FastAPI

NAME = os.getenv("SERVICE_NAME", "service")
app = FastAPI(title=f"{NAME} service")
logging.basicConfig(level=logging.INFO,
    format=f"%(asctime)s {NAME} %(levelname)s %(message)s")
log = logging.getLogger(NAME)

leak = []
state = {"slow": 0.0, "requests": 0, "errors": 0, "lat": []}
proc = psutil.Process()

@app.get("/")
def home():
    start = time.time()
    state["requests"] += 1
    time.sleep(state["slow"])
    if len(leak) > 30:
        state["errors"] += 1
        log.error("OutOfMemory risk: request slow, memory too high")
    ms = (time.time() - start) * 1000
    state["lat"] = (state["lat"] + [ms])[-50:]
    return {"service": NAME, "ok": True}

@app.get("/health")
def health():
    return {"service": NAME, "status": "ok"}

@app.get("/metrics")
def metrics():
    lat = state["lat"]
    return {
        "service": NAME,
        "cpu_percent": proc.cpu_percent(interval=0.1),
        "memory_mb": round(proc.memory_info().rss / 1e6, 1),
        "latency_ms": round(sum(lat) / len(lat), 1) if lat else 0,
        "requests": state["requests"],
        "errors": state["errors"],
    }

@app.post("/chaos/{kind}")
def chaos(kind: str):
    if kind == "memory":
        def grow():
            for _ in range(50):
                leak.append(bytearray(10_000_000))
                state["slow"] += 0.02
                log.warning(f"Memory growing: {len(leak) * 10} MB held by cache")
                time.sleep(1)
        threading.Thread(target=grow, daemon=True).start()
    elif kind == "cpu":
        def burn():
            end = time.time() + 60
            while time.time() < end:
                pass
        threading.Thread(target=burn, daemon=True).start()
        log.warning("CPU spike started")
    elif kind == "crash":
        log.critical("Fatal error: service crashing")
        os._exit(1)
    return {"chaos": kind, "service": NAME}