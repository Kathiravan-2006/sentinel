"""Demo microservice used by Sentinel.

The same code runs as frontend, orders and payments (set by SERVICE_NAME).
Each service calls the next one (DOWNSTREAM), so a failure in payments
really breaks orders and frontend too. That is what lets Sentinel show
cascading failures and find the root cause.
"""
import os, time, random, socket, logging, threading, hashlib
from urllib.parse import urlparse

import psutil
import requests
from fastapi import FastAPI
from fastapi.responses import JSONResponse

NAME = os.getenv("SERVICE_NAME", "service")
VERSION = os.getenv("APP_VERSION", "v1")
DOWNSTREAM = os.getenv("DOWNSTREAM", "")      # e.g. http://orders-pool:8000
WORK_MS = float(os.getenv("WORK_MS", "4"))      # CPU work per request (makes traffic matter)
HOST = socket.gethostname()

app = FastAPI(title=f"{NAME} service")
logging.basicConfig(level=logging.INFO, format=f"%(asctime)s {NAME} %(levelname)s %(message)s")
log = logging.getLogger(NAME)
logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

leak = []
state = {"slow": 0.0, "requests": 0, "errors": 0, "dep_errors": 0, "lat": []}
lock = threading.Lock()
proc = psutil.Process()
proc.cpu_percent(None)


def busy_work(ms):
    """Real CPU work, so a traffic surge really overloads one container."""
    end = time.perf_counter() + ms / 1000
    x = b"sentinel"
    while time.perf_counter() < end:
        x = hashlib.sha256(x).digest()


def pick_downstream():
    """Client-side load balancing: if a service is scaled to several
    containers, Docker DNS returns several IPs. We pick one at random."""
    u = urlparse(DOWNSTREAM)
    try:
        ips = sorted({a[4][0] for a in socket.getaddrinfo(u.hostname, u.port or 80, proto=socket.IPPROTO_TCP)})
        return f"{u.scheme}://{random.choice(ips)}:{u.port or 80}"
    except Exception:
        return DOWNSTREAM


def record(start, ok_own=True, dep_fail=False):
    ms = (time.time() - start) * 1000
    with lock:
        state["requests"] += 1
        if not ok_own:
            state["errors"] += 1
        if dep_fail:
            state["dep_errors"] += 1
        state["lat"] = (state["lat"] + [ms])[-30:]


@app.get("/")
def home():
    start = time.time()
    time.sleep(state["slow"])
    busy_work(WORK_MS)

    # Bad deploy: version v2 has a bug in the "new discount code"
    if VERSION == "v2" and random.random() < 0.45:
        log.error("TypeError: 'NoneType' object is not subscriptable in apply_discount() [release v2]")
        record(start, ok_own=False)
        return JSONResponse({"service": NAME, "ok": False, "error": "internal error (v2 bug)"}, status_code=500)

    if len(leak) > 30:
        log.error("OutOfMemory risk: request slow, memory too high")

    if DOWNSTREAM:
        target = urlparse(DOWNSTREAM).hostname
        try:
            r = requests.get(pick_downstream() + "/", timeout=2.5)
            if r.status_code >= 500:
                raise RuntimeError(f"{target} returned HTTP {r.status_code}")
        except Exception as e:
            log.error(f"Upstream call failed: dependency '{target}' error: {str(e)[:120]}")
            record(start, dep_fail=True)
            return JSONResponse({"service": NAME, "ok": False, "error": f"dependency {target} failed"},
                                status_code=502)

    record(start)
    return {"service": NAME, "version": VERSION, "host": HOST, "ok": True}


@app.get("/health")
async def health():   # async = answers even when worker threads are busy
    return {"service": NAME, "status": "ok", "version": VERSION}


@app.get("/metrics")
async def metrics():
    lat = state["lat"]
    return {
        "service": NAME,
        "version": VERSION,
        "host": HOST,
        "cpu_percent": proc.cpu_percent(None),
        "memory_mb": round(proc.memory_info().rss / 1e6, 1),
        "latency_ms": round(sum(lat) / len(lat), 1) if lat else 0,
        "requests": state["requests"],
        "errors": state["errors"],
        "dep_errors": state["dep_errors"],
    }


@app.post("/chaos/{kind}")
def chaos(kind: str):
    if kind == "memory":
        def grow():
            for _ in range(50):
                leak.append(bytearray(b"x" * 10_000_000))   # really touches the memory
                state["slow"] += 0.02
                log.warning(f"Memory growing: {len(leak) * 10} MB held by in-process cache (never evicted)")
                time.sleep(1)
        threading.Thread(target=grow, daemon=True).start()
    elif kind == "cpu":
        def burn():
            end = time.time() + 90
            log.warning("CPU spike started: runaway report-generation loop")
            while time.time() < end:
                hashlib.sha256(b"burn").digest()
        threading.Thread(target=burn, daemon=True).start()
    elif kind == "crash":
        log.critical("Fatal error: segmentation fault in payment gateway driver, service crashing")
        os._exit(1)
    else:
        return JSONResponse({"error": f"unknown chaos '{kind}'"}, status_code=400)
    return {"chaos": kind, "service": NAME}
