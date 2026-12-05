"""Sentinel API server.  Run:  uvicorn monitor:app --port 9000 --no-access-log
Serves the React dashboard (dashboard/dist) at http://localhost:9000"""
import copy, os, threading, time
import requests
from fastapi import FastAPI, HTTPException, Body, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

import config, db, agents, knowledge, prioritizer, reports, ai, healer
from correlator import graph_view

app = FastAPI(title="Sentinel")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
def startup():
    db.conn()
    if config.CLOUD:                     # Render: demo services run as processes in this container
        import procman
        procman.start_all()

        def boot():                      # 0.1 CPU: services need a while to start; watch them once they answer
            ready = procman.wait_ready()
            print(f"[cloud mode] demo services {'ready' if ready else 'still starting'}; Sentinel is watching",
                  flush=True)
            agents.start()
        threading.Thread(target=boot, daemon=True).start()
    else:
        agents.start()


@app.on_event("shutdown")
def shutdown():
    if config.CLOUD:
        import procman
        procman.stop_all()


@app.get("/healthz", include_in_schema=False)
def healthz():
    """Tiny health check for Render (does not touch the demo services)."""
    return {"ok": True, "mode": config.MODE}


def find(inc_id):
    with agents.LOCK:
        for inc in agents.incidents:
            if inc["id"] == inc_id:
                return inc
    raise HTTPException(404, "Incident not found")


def snap(obj):
    with agents.LOCK:
        return copy.deepcopy(obj)


# ---------------------------------------------------------------- read APIs
@app.get("/api/status")
def status():
    with agents.LOCK:
        latest = copy.deepcopy(agents.latest)
        preds = copy.deepcopy(agents.predictions)
    open_inc = agents.open_incidents()
    for s, v in latest.items():
        v["prediction"] = next((p for p in preds.get(s, {}).values() if p.get("alert")), None) \
            or max(preds.get(s, {}).values(), key=lambda p: p.get("slope") or 0, default=None)
        v["impact"] = config.BUSINESS_IMPACT.get(s)
    all_inc = snap(agents.incidents)
    return {
        "services": latest,
        "graph": graph_view(latest, open_inc),
        "summary": {
            "healthy": sum(1 for v in latest.values() if v.get("healthy")),
            "total": len(config.SERVICES),
            "open": len(open_inc),
            "resolved": sum(1 for i in all_inc if i["status"] == "resolved"),
            "auto_healed": sum(1 for i in all_inc if i["status"] == "resolved"
                               and i.get("resolution") not in (None, "self-recovered")),
            "predicted": sum(1 for i in all_inc if i.get("kind") == "predicted"),
            "correlated": sum(len(i.get("victims") or []) for i in all_inc),
            "kb_skips": db.q("SELECT COUNT(*) AS n FROM ai_usage WHERE skipped=1", one=True)["n"],
            "surge": time.time() < agents.traffic["surge_until"],
            "surge_left_s": max(0, round(agents.traffic["surge_until"] - time.time())),
            "ai_enabled": bool(ai.client()) or ai.rca_enabled(),
            "model": " → ".join(({"gemini": config.GEMINI_MODEL, "rca": f"Sentinel-RCA {config.RCA_MODEL}"}[n])
                                for n in config.AI_ORDER if n == "gemini" and ai.client() or n == "rca" and ai.rca_enabled())
                     or config.GEMINI_MODEL,
        },
    }


@app.get("/api/incidents")
def incidents():
    all_inc = snap(agents.incidents)
    ranked = prioritizer.ranked(all_inc)
    ranked_ids = {i["id"] for i in ranked}
    rest = [i for i in all_inc[::-1] if i["id"] not in ranked_ids][:40]
    return {"ranked": ranked, "history": rest}


@app.get("/api/incidents/{inc_id}")
def incident(inc_id: int):
    return snap(find(inc_id))


@app.get("/api/series")
def series():
    return snap(agents.series)


@app.get("/api/agents")
def agent_board():
    return agents.board.snapshot()


@app.get("/api/knowledge")
def kb():
    return knowledge.all_entries()


@app.get("/api/deployments")
def deployments():
    return db.deployments(20)


@app.get("/api/cost")
def cost():
    return reports.cost_report(snap(agents.series), snap(agents.latest), snap(agents.incidents),
                               time.time() < agents.traffic["surge_until"])


@app.get("/api/incidents/{inc_id}/report.md")
def report(inc_id: int):
    md = reports.incident_markdown(snap(find(inc_id)))
    return PlainTextResponse(md, media_type="text/markdown",
                             headers={"Content-Disposition": f'attachment; filename="sentinel-incident-{inc_id}.md"'})


@app.get("/api/report.md")
def full_report():
    md = reports.summary_markdown(snap(agents.incidents), knowledge.all_entries(), cost())
    return PlainTextResponse(md, media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="sentinel-report.md"'})


@app.get("/api/adaption/dataset.jsonl")
def adaption_dataset():
    """Training data for Adaption Labs: every verified incident as prompt/completion (+ templated seed rows)."""
    import adaption_export
    adaption_export.export()
    path = os.path.join(adaption_export.OUT, "sentinel_incidents.jsonl")
    return FileResponse(path, media_type="application/jsonl", filename="sentinel_incidents.jsonl")


# ---------------------------------------------------------------- actions
@app.post("/api/incidents/{inc_id}/approve")
def approve(inc_id: int):
    inc = find(inc_id)
    if inc["status"] not in ("awaiting_approval", "failed", "watching"):
        return {"message": f"Incident is {inc['status']}, nothing to approve"}
    agents.approve(inc)
    return {"message": "Approved, healing started"}


@app.post("/api/incidents/{inc_id}/reject")
def reject(inc_id: int):
    inc = find(inc_id)
    if inc["status"] in agents.FINAL:
        return {"message": f"Incident is already {inc['status']}"}
    agents.reject(inc)
    return {"message": "Rejected"}


@app.post("/api/chaos/{service}/{kind}")
def chaos(service: str, kind: str):
    if service not in config.SERVICES:
        raise HTTPException(404, "Unknown service")
    if kind == "traffic":
        agents.traffic["surge_until"] = time.time() + 60
        agents.board.say("watcher", f"🌊 Traffic surge started: {config.SURGE_TRAFFIC_RPS:.0f} req/s for 60 s")
        return {"message": "Traffic surge for 60 seconds"}
    if kind not in ("memory", "cpu", "crash"):
        raise HTTPException(400, "kind must be memory, cpu, crash or traffic")
    try:
        requests.post(f"{config.SERVICES[service]}/chaos/{kind}", timeout=2)
    except Exception:
        pass   # a crash closes the connection, which is expected
    agents.board.say("watcher", f"💥 Chaos injected: {kind} on {service}")
    return {"message": f"Chaos '{kind}' injected into {service}"}


@app.post("/api/deploy/{service}/{version}")
def deploy(service: str, version: str):
    if service not in config.VERSIONED or version not in ("v1", "v2"):
        raise HTTPException(400, "Only orders v1/v2 can be deployed in this demo")
    threading.Thread(target=agents.deploy, args=(service, version), daemon=True).start()
    return {"message": f"Deploying {service} {version}..."}


@app.post("/api/scale/{service}/{extra}")
def scale(service: str, extra: int):
    if service not in config.SCALABLE:
        raise HTTPException(400, f"{service} is not scalable")
    threading.Thread(target=agents.manual_scale, args=(service, extra), daemon=True).start()
    return {"message": f"Scaling {service} to {1 + extra} container(s)"}


@app.post("/api/ask")
def ask(payload: dict = Body(...)):
    q = str(payload.get("question", ""))[:500]
    if not q.strip():
        return {"answer": "Sir, please ask me something.", "source": "rules"}
    st = status()
    ctx = {"services": {s: {k: v.get(k) for k in ("up", "healthy", "cpu", "mem", "lat", "rps", "error_rate",
                                                     "version", "replicas", "signals")}
                        for s, v in st["services"].items()},
           "summary": st["summary"],
           "open_incidents": [{k: i.get(k) for k in ("id", "service", "victims", "failure_type", "status", "priority")}
                              | {"root_cause": (i.get("diagnosis") or {}).get("root_cause")}
                              for i in prioritizer.ranked(snap(agents.incidents))],
           "recent_incidents": [{k: i.get(k) for k in ("id", "service", "failure_type", "status", "resolution", "mttr_s")}
                                for i in snap(agents.incidents)[-8:]],
           "knowledge_base": knowledge.all_entries()[:10],
           "deployments": db.deployments(5)}
    return ai.ask(q, ctx)


# ---------------------------------------------------------------- ShopEase store through port 9000
# Judge Mode shows the live store next to Sentinel. Proxying it here means the whole
# demo works through one port (also on the cloud VM where only 9000 is open).
STORE_DOWN = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="2">
<style>body{font-family:'Segoe UI',sans-serif;background:#fdecee;color:#b02a37;display:flex;align-items:center;
justify-content:center;height:100vh;margin:0;text-align:center}h1{font-size:28px}</style></head>
<body><div><h1>🛍️ ShopEase is down</h1><p>The store is not responding. Sentinel is healing it...</p>
<p style="color:#666">This page retries every 2 seconds.</p></div></body></html>"""


def _store_call(method, path, body):
    return requests.request(method, config.SERVICES["frontend"] + path, data=body or None, timeout=12,
                            headers={"Content-Type": "application/json"} if body else {})


def _through_sentinel(html):
    # Make the store's own API calls go to /store/api/... on this same server, whatever
    # path the page was opened on (/store, /shop, with or without a trailing slash).
    html = html.replace('location.pathname.startsWith("/store") ? "/store" : ""', '"/store"')
    return html.replace('fetch("/api/', 'fetch("/store/api/')


# /store and /shop both open the store, so https://<tunnel>/shop works like localhost:8001/shop.
@app.get("/store", include_in_schema=False)
@app.get("/store/", include_in_schema=False)
@app.get("/shop", include_in_schema=False)
@app.get("/shop/", include_in_schema=False)
async def store_page():
    try:
        r = await run_in_threadpool(_store_call, "GET", "/shop", None)
        if r.status_code == 200:
            return HTMLResponse(_through_sentinel(r.text))
    except Exception:
        pass
    return HTMLResponse(STORE_DOWN, status_code=503)


LINKS_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Sentinel links</title>
<style>body{font-family:'Segoe UI',system-ui,sans-serif;background:#0b1220;color:#e6edf7;margin:0;padding:24px}
h1{font-size:24px;margin:0 0 16px}a{display:block;background:#15203a;color:#3df2ff;text-decoration:none;
font-size:19px;font-weight:600;padding:16px 18px;border-radius:12px;margin:0 0 12px}
span{display:block;color:#9fb0c8;font-size:14px;font-weight:400;margin-top:4px}</style></head><body>
<h1>🛡️ Sentinel demo</h1>
<a href="/judge">🎓 Judge Mode<span>Guided demo: break things, watch Sentinel heal them</span></a>
<a href="/shop">🛍️ ShopEase store<span>The live shop that Sentinel protects</span></a>
<a href="/">⚙ Ops dashboard<span>Full monitoring view</span></a>
<a href="/api/report.md">⬇ Operations report<span>Markdown report of all incidents</span></a>
<a href="/docs">📘 API docs<span>Every Sentinel API endpoint</span></a>
</body></html>"""


@app.get("/links", include_in_schema=False)
def links_page():
    return HTMLResponse(LINKS_PAGE)


@app.api_route("/store/api/{path:path}", methods=["GET", "POST"], include_in_schema=False)
async def store_api(path: str, request: Request):
    body = await request.body()
    try:
        r = await run_in_threadpool(_store_call, request.method, "/api/" + path, body)
        return Response(r.content, status_code=r.status_code, media_type="application/json")
    except requests.Timeout:
        return Response('{"ok": false, "reason": "Store timed out. The order chain is not responding."}',
                        status_code=504, media_type="application/json")
    except Exception:
        return Response('{"ok": false, "reason": "Store is down. Sentinel is healing it.", '
                        '"frontend": false}', status_code=502, media_type="application/json")


# ---------------------------------------------------------------- dashboard
if os.path.isdir(os.path.join(config.DASHBOARD_DIST, "assets")):
    app.mount("/assets", StaticFiles(directory=os.path.join(config.DASHBOARD_DIST, "assets")), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def dashboard(path: str = ""):
    index = os.path.join(config.DASHBOARD_DIST, "index.html")
    if path.startswith("api/"):
        raise HTTPException(404)
    if os.path.exists(index):
        return FileResponse(index)
    return HTMLResponse("<h2>Sentinel API is running.</h2><p>Dashboard not built yet: run "
                        "<code>npm install</code> and <code>npm run build</code> inside the dashboard folder.</p>")
