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
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse

NAME = os.getenv("SERVICE_NAME", "service")
VERSION = os.getenv("APP_VERSION", "v1")
DOWNSTREAM = os.getenv("DOWNSTREAM", "")      # e.g. http://orders-pool:8000
WORK_MS = float(os.getenv("WORK_MS", "4"))      # CPU work per request (makes traffic matter)
HOST = os.getenv("INSTANCE_NAME") or socket.gethostname()
PAYMENTS_URL = os.getenv("PAYMENTS_URL", "")    # frontend only: used by the ShopEase status banner
# Cloud mode only (one Render container, see sentinel-core/procman.py). Unset in docker mode = old behaviour.
POOL_FILE = os.getenv("POOL_FILE", "")            # list of orders copies to load-balance over (scale out)
CAPACITY_SLOTS = int(os.getenv("CAPACITY_SLOTS", "0"))  # >0: each copy serves this many requests at a time
SLOT_MS = float(os.getenv("SLOT_MS", "0"))        # time one request holds a slot
SLOT_DEADLINE_S = float(os.getenv("SLOT_DEADLINE_S", "2.5"))  # caller gave up by then: skip the work
LAT_WINDOW_S = float(os.getenv("LAT_WINDOW_S", "0"))  # >0: latency = requests of the last N seconds only
CHAOS_LEAK_MB = int(os.getenv("CHAOS_LEAK_MB", "10"))   # memory leaked per second by the memory chaos
MEM_CAP_MB = float(os.getenv("MEM_CAP_MB", "0"))  # >0: act like a container memory limit (OOM-kill)
CPU_CORES = float(os.getenv("CPU_CORES", "0"))    # >0: report CPU as % of this many cores
SHOP_HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shop.html")

app = FastAPI(title=f"{NAME} service")
logging.basicConfig(level=logging.INFO, format=f"%(asctime)s {NAME} %(levelname)s %(message)s")
log = logging.getLogger(NAME)
logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

leak = []
state = {"slow": 0.0, "requests": 0, "errors": 0, "dep_errors": 0, "lat": []}
lock = threading.Lock()
proc = psutil.Process()
proc.cpu_percent(None)
slots = threading.BoundedSemaphore(CAPACITY_SLOTS) if CAPACITY_SLOTS > 0 else None
_pool = {"mtime": None, "urls": []}


def busy_work(ms):
    """Real CPU work, so a traffic surge really overloads one container."""
    end = time.perf_counter() + ms / 1000
    x = b"sentinel"
    while time.perf_counter() < end:
        x = hashlib.sha256(x).digest()


def pool_urls():
    """Cloud mode: Sentinel writes the running orders copies to POOL_FILE when it scales."""
    try:
        m = os.path.getmtime(POOL_FILE)
        if m != _pool["mtime"]:
            with open(POOL_FILE) as f:
                _pool["urls"] = [l.strip() for l in f if l.strip()]
            _pool["mtime"] = m
    except OSError:
        pass
    return _pool["urls"]


def capacity_wait():
    """Cloud mode: a copy can serve only CAPACITY_SLOTS requests at once (like a fixed
    worker / connection pool). Extra requests queue up, so a surge really slows this copy
    down and scaling out really adds capacity, without needing a lot of CPU."""
    if slots:
        queued = time.time()
        with slots:
            if time.time() - queued < SLOT_DEADLINE_S:   # the caller timed out already: don't do the work
                time.sleep(SLOT_MS / 1000)


def pick_downstream():
    """Client-side load balancing: if a service is scaled to several
    containers, Docker DNS returns several IPs. We pick one at random."""
    if POOL_FILE:
        urls = pool_urls()
        if urls:
            return random.choice(urls)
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
        if LAT_WINDOW_S:
            state["lat_ts"] = (state.get("lat_ts", []) + [time.time()])[-30:]


@app.get("/")
def home(request: Request):
    # A person opening http://localhost:8001 in a browser gets the ShopEase store.
    # Sentinel's synthetic users (python requests) still get the JSON below, unchanged.
    if NAME == "frontend" and "text/html" in request.headers.get("accept", ""):
        return RedirectResponse("/shop")
    start = time.time()
    time.sleep(state["slow"])
    busy_work(WORK_MS)
    capacity_wait()

    # Bad deploy: version v2 has a bug in the "new discount code"
    if VERSION == "v2" and random.random() < 0.45:
        log.error("TypeError: 'NoneType' object is not subscriptable in apply_discount() [release v2]")
        record(start, ok_own=False)
        return JSONResponse({"service": NAME, "ok": False, "error": "internal error (v2 bug)"}, status_code=500)

    if len(leak) > 30:
        log.error("OutOfMemory risk: request slow, memory too high")

    if DOWNSTREAM:
        target = os.getenv("DOWNSTREAM_NAME") or urlparse(DOWNSTREAM).hostname   # name shown in logs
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


# ------------------------------------------------------------------ ShopEase storefront (frontend only)
PRODUCTS = [
    {"id": 1, "name": "AuraBeat Wireless Headphones", "price": 2499, "mrp": 4999, "emoji": "🎧", "cat": "Electronics", "rating": 4.6, "reviews": 2381, "tag": "Bestseller", "hue": 250},
    {"id": 2, "name": "Pulse Smart Watch S2", "price": 3999, "mrp": 6499, "emoji": "⌚", "cat": "Electronics", "rating": 4.4, "reviews": 1204, "tag": "New", "hue": 200},
    {"id": 3, "name": "Stride Air Running Shoes", "price": 1899, "mrp": 2999, "emoji": "👟", "cat": "Fashion", "rating": 4.5, "reviews": 876, "tag": "-37%", "hue": 190},
    {"id": 4, "name": "BrewMaster Coffee Maker", "price": 2999, "mrp": 3999, "emoji": "☕", "cat": "Home", "rating": 4.3, "reviews": 512, "tag": "", "hue": 30},
    {"id": 5, "name": "Voyager Travel Backpack", "price": 1299, "mrp": 2199, "emoji": "🎒", "cat": "Fashion", "rating": 4.7, "reviews": 1930, "tag": "Top rated", "hue": 10},
    {"id": 6, "name": "Farm Fresh Fruit Box", "price": 349, "mrp": 449, "emoji": "🍎", "cat": "Grocery", "rating": 4.8, "reviews": 4410, "tag": "10-min delivery", "hue": 140},
    {"id": 7, "name": "Nova 5G Smartphone", "price": 18999, "mrp": 24999, "emoji": "📱", "cat": "Electronics", "rating": 4.5, "reviews": 3120, "tag": "Deal of the day", "hue": 270},
    {"id": 8, "name": "Classic Aviator Sunglasses", "price": 899, "mrp": 1599, "emoji": "🕶️", "cat": "Fashion", "rating": 4.2, "reviews": 640, "tag": "", "hue": 45},
    {"id": 9, "name": "Zen Indoor Plant", "price": 499, "mrp": 699, "emoji": "🪴", "cat": "Home", "rating": 4.6, "reviews": 388, "tag": "", "hue": 120},
    {"id": 10, "name": "Organic Milk 1L", "price": 72, "mrp": 80, "emoji": "🥛", "cat": "Grocery", "rating": 4.7, "reviews": 9012, "tag": "10-min delivery", "hue": 210},
    {"id": 11, "name": "ProCam Mirrorless Camera", "price": 45999, "mrp": 52999, "emoji": "📷", "cat": "Electronics", "rating": 4.8, "reviews": 702, "tag": "Premium", "hue": 0},
    {"id": 12, "name": "Artisan Chocolate Box", "price": 599, "mrp": 799, "emoji": "🍫", "cat": "Grocery", "rating": 4.9, "reviews": 1544, "tag": "Gift pick", "hue": 20},
]


@app.get("/shop")
def shop():
    with open(SHOP_HTML, encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/api/products")
def products():
    return PRODUCTS


@app.post("/api/checkout")
def checkout(body: dict):
    """A real customer order: goes frontend -> orders -> payments, the same chain
    Sentinel watches. It is counted in this service's metrics, so Sentinel sees
    failed checkouts as real errors."""
    start = time.time()
    items = body.get("items") or []
    total = sum(p["price"] * int(i.get("qty", 1)) for i in items for p in PRODUCTS if p["id"] == i.get("id"))
    if not items or total <= 0:
        return JSONResponse({"ok": False, "reason": "Your cart is empty"}, status_code=400)
    time.sleep(state["slow"])
    if not DOWNSTREAM:
        return JSONResponse({"ok": False, "reason": "Checkout is only available on the frontend service"},
                            status_code=400)
    try:
        r = requests.get(pick_downstream() + "/", timeout=8)
    except requests.Timeout:
        log.error("Checkout failed: dependency 'orders' timed out")
        record(start, dep_fail=True)
        return JSONResponse({"ok": False, "reason": "Payment failed. The order/payment chain is not responding (timed out).", "failed_at": "payments",
                             "ms": round((time.time() - start) * 1000)}, status_code=504)
    except Exception as e:
        log.error(f"Checkout failed: dependency 'orders' unreachable: {str(e)[:120]}")
        record(start, dep_fail=True)
        return JSONResponse({"ok": False, "reason": "Order service is down. Please try again.", "failed_at": "orders",
                             "ms": round((time.time() - start) * 1000)}, status_code=502)
    ms = round((time.time() - start) * 1000)
    if r.status_code >= 500:
        try:
            err = r.json().get("error", "")
        except Exception:
            err = ""
        failed_at = "orders"
        if r.status_code == 502 or "dependency" in err:   # orders could not reach payments
            reason, failed_at = "Payment failed. The payment service is not responding.", "payments"
        elif "v2 bug" in err:
            reason = "Order could not be placed (error in the new orders release)."
        else:
            reason = "Order could not be placed. Please try again."
        log.error(f"Checkout failed: dependency 'orders' returned HTTP {r.status_code} ({err})")
        record(start, dep_fail=True)
        return JSONResponse({"ok": False, "reason": reason, "ms": ms, "failed_at": failed_at}, status_code=502)
    record(start)
    order_id = f"SE-{int(time.time()) % 1000000:06d}{random.randint(10, 99)}"
    log.info(f"Checkout OK: order {order_id}, total Rs {total}, {ms} ms")
    return {"ok": True, "order_id": order_id, "total": total, "ms": ms, "slow": ms > 800,
            "items": sum(int(i.get("qty", 1)) for i in items)}


@app.get("/api/status")
def shop_status():
    """Small health view for the ShopEase banner: is each service in the chain up?"""
    targets = {"orders": DOWNSTREAM, "payments": PAYMENTS_URL}
    out = {"frontend": True}
    for name, url in targets.items():
        if not url:
            continue
        try:
            out[name] = requests.get(url + "/health", timeout=1.5).status_code == 200
        except Exception:
            out[name] = False
    return out


@app.get("/health")
async def health():   # async = answers even when worker threads are busy
    return {"service": NAME, "status": "ok", "version": VERSION}


@app.get("/metrics")
async def metrics():
    lat = state["lat"]
    if LAT_WINDOW_S:
        with lock:
            cut = time.time() - LAT_WINDOW_S
            lat = [l for l, t in zip(state["lat"], state.get("lat_ts", [])) if t >= cut] or lat[-1:]
    return {
        "service": NAME,
        "version": VERSION,
        "host": HOST,
        "cpu_percent": min(100.0, round(proc.cpu_percent(None) / CPU_CORES, 1)) if CPU_CORES > 0
                       else proc.cpu_percent(None),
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
                leak.append(bytearray(b"x" * (CHAOS_LEAK_MB * 1_000_000)))   # really touches the memory
                state["slow"] += 0.02
                log.warning(f"Memory growing: {len(leak) * CHAOS_LEAK_MB} MB held by in-process cache (never evicted)")
                if MEM_CAP_MB and proc.memory_info().rss / 1e6 > MEM_CAP_MB:
                    log.critical(f"OOMKilled: memory above the {MEM_CAP_MB:.0f} MB limit, process killed")
                    os._exit(137)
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
