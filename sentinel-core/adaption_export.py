"""Turn Sentinel's incident memory into a training dataset for Adaption Labs.

Every row = the exact prompt Sentinel sends to its AI (prompt) + the answer that was
VERIFIED to fix the incident (completion, JSON). Upload it to Adaption, expand it,
and train a small "Sentinel-RCA" model with AutoScientist.

  python adaption_export.py                          # write exports/ (JSONL + CSV + train/test split + seed prompt)
  python adaption_export.py --upload                 # upload train split + show Adaptive Data cost (mapping prompt/completion)
  python adaption_export.py --upload --yes           # ...and run Adaptive Data (fills the quality / Measure tabs)
  python adaption_export.py --adapt --dataset-id <id> --yes   # map columns + adapt an already uploaded dataset
  python adaption_export.py --upload --raw           # AutoScientist-only upload (skips Adaptive Data, no quality metrics)
  python adaption_export.py --augment 300 --dataset-id <id>          # price an expansion (no credits spent)
  python adaption_export.py --augment 300 --dataset-id <id> --yes    # run it (spends credits)
  python adaption_export.py --invent 200             # price "invent a dataset" from the seed description (--yes to run)
  python adaption_export.py --download <id>          # save an Adaption dataset as exports/adaption_<id>.jsonl

Needs ADAPTION_API_KEY in .env for the Adaption steps (pip install adaption).
"""
import argparse, csv, json, os, random, sys, time

import config, db, ai
from knowledge import DEFAULT_ACTION

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exports")
SERVICES = list(config.SERVICES)

SEED_PROMPT = """Sentinel-Incidents: a dataset for training a small site-reliability (SRE) root-cause-analysis model.
Each prompt describes one production incident in a microservice system where frontend calls orders and orders
calls payments. The prompt contains: the suspected root service and its victim services, a rule-based failure type
guess (crash, memory_leak, cpu_spike, traffic_surge, bad_deploy, error_spike, high_latency), detector signals
(z-scores, thresholds, error rates, dependency-failure rates), a linear-regression prediction, current metrics vs.
a healthy baseline, recent deployments, knowledge-base history and container log lines.
Each completion is ONE JSON object with keys: summary, root_cause, root_cause_service, evidence (list of exact log
lines or metrics copied from the prompt), confidence (0-100), severity (low|medium|high|critical),
recommended_action (restart|recreate|scale|rollback|none), action_reason, alternative_action, risky (bool),
jarvis_line (one short spoken sentence starting with "Sir,").
Rules the answers follow: heal only the root service, never the victims; rollback only right after a deploy;
scale only for traffic overload of orders; a crashed (down) service is restarted; memory leaks are restarted
before the memory limit is reached; evidence must be copied from the prompt."""


# ---------------------------------------------------------------- real incidents
def incident_row(inc, include_unverified=False):
    d = inc.get("diagnosis") or {}
    verified = [a for a in inc.get("actions") or [] if a.get("verified") == 1]
    if not d or (not verified and not include_unverified):
        return None
    action = verified[-1]["action"] if verified else d.get("recommended_action", "none")
    ctx = {
        "service": inc["service"], "victims": inc.get("victims") or [], "failure_type": inc.get("failure_type"),
        "signals": [{"text": t} for t in inc.get("reasons") or []],
        "metrics": {k: (inc.get("metrics") or {}).get(k) for k in
                    ("up", "cpu", "mem", "lat", "rps", "error_rate", "dep_error_rate", "version", "replicas")},
        "baseline": [], "prediction": inc.get("prediction"), "deploys": "see logs",
        "kb": {"text": (inc.get("kb") or {}).get("text", "Never seen before")},
    }
    prompt = ai.build_prompt(ctx, d.get("logs_used") or "(no logs)")
    completion = {
        "summary": d.get("summary") or f"{inc['service']}: {inc.get('failure_type')}",
        "root_cause": d.get("root_cause"), "root_cause_service": inc["service"],
        "evidence": (d.get("evidence") or [])[:4], "confidence": 90 if verified else d.get("confidence", 50),
        "severity": inc.get("severity") or d.get("severity"), "recommended_action": action,
        "action_reason": d.get("action_reason") or f"Verified fix for {inc.get('failure_type')}",
        "alternative_action": d.get("alternative_action") or "recreate",
        "risky": False, "jarvis_line": d.get("jarvis_line") or "",
    }
    return {"prompt": prompt, "completion": json.dumps(completion), "incident_id": inc["id"],
            "service": inc["service"], "failure_type": inc.get("failure_type"), "action": action,
            "outcome": "verified" if verified else inc.get("status"), "label_source": "real-incident",
            "ai_source": d.get("source", "")}


# ---------------------------------------------------------------- templated seed rows
TEMPLATES = {
    "crash": dict(signals=["Service is DOWN (not responding to health probe)"],
                  metrics=dict(up=False, cpu=0, mem=0, lat=0, rps=0, error_rate=0),
                  log="{svc} CRITICAL Fatal error: segmentation fault in {svc} worker, service crashing",
                  cause="The {svc} process crashed (fatal error in the log) and stopped answering health checks.",
                  severity="critical", risky=False),
    "memory_leak": dict(signals=["Memory anomaly: 186.5 vs normal 62.0 (z-score 6.1)",
                                 "PREDICTED: Memory rising 9.8 MB/s (fit R²=0.97); will hit 300 MB in ~12s"],
                        metrics=dict(up=True, cpu=12, mem=186.5, lat=240, rps=2, error_rate=0),
                        log="{svc} WARNING Memory growing: 140 MB held by in-process cache (never evicted)",
                        cause="An in-process cache in {svc} keeps growing and is never evicted (memory leak); "
                              "it will hit the memory limit and be OOM-killed.", severity="high", risky=False),
    "cpu_spike": dict(signals=["CPU 96.0% is above 85%", "CPU anomaly: 96.0 vs normal 8.2 (z-score 9.4)"],
                      metrics=dict(up=True, cpu=96, mem=58, lat=180, rps=2, error_rate=0),
                      log="{svc} WARNING CPU spike started: runaway report-generation loop",
                      cause="A runaway report-generation loop in {svc} is burning the CPU while traffic is normal.",
                      severity="high", risky=False),
    "traffic_surge": dict(signals=["CPU anomaly: 88.0 vs normal 12.0 (z-score 7.0)",
                                   "Response time 640 ms is above 500 ms"],
                          metrics=dict(up=True, cpu=88, mem=60, lat=640, rps=30, error_rate=0),
                          log="{svc} INFO request served", only=["orders"],
                          cause="Requests jumped from about 2/s to 30/s; one {svc} container cannot keep up.",
                          severity="high", risky=False),
    "bad_deploy": dict(signals=["Error rate 45% (HTTP 500 from the service itself)"],
                       metrics=dict(up=True, cpu=9, mem=57, lat=40, rps=3, error_rate=0.45, version="v2"),
                       log="{svc} ERROR TypeError: 'NoneType' object is not subscriptable in apply_discount() [release v2]",
                       only=["orders"], deploy=True,
                       cause="Errors started seconds after {svc} v2 was deployed; the new discount code throws TypeError.",
                       severity="high", risky=False),
    "error_spike": dict(signals=["Error rate 35% (HTTP 500 from the service itself)"],
                        metrics=dict(up=True, cpu=10, mem=60, lat=60, rps=3, error_rate=0.35),
                        log="{svc} ERROR Internal error while handling request: connection pool exhausted",
                        cause="{svc} returns HTTP 500 because its connection pool is exhausted; no deploy happened.",
                        severity="medium", risky=True),
    "high_latency": dict(signals=["Latency anomaly: 720 vs normal 40.0 (z-score 8.0)"],
                         metrics=dict(up=True, cpu=20, mem=70, lat=720, rps=2, error_rate=0),
                         log="{svc} WARNING slow request: 0.7s spent waiting on a stuck worker thread",
                         cause="A stuck worker thread in {svc} slows every request while traffic is normal.",
                         severity="medium", risky=True),
}
UPSTREAM = {"payments": ["orders", "frontend"], "orders": ["frontend"], "frontend": []}


def template_rows(variants=2, seed=7):
    rnd = random.Random(seed)
    rows = []
    for ftype, t in TEMPLATES.items():
        for svc in t.get("only", SERVICES):
            for v in range(variants):
                victims = UPSTREAM[svc] if (ftype in ("crash", "bad_deploy", "traffic_surge") or v == 1) else []
                m = dict(t["metrics"])
                if m.get("up"):
                    for k in ("cpu", "mem", "lat"):
                        m[k] = round(m[k] * rnd.uniform(0.9, 1.1), 1)
                m.setdefault("version", "v1")
                ctx = {"service": svc, "victims": victims, "failure_type": ftype,
                       "signals": [{"text": s} for s in t["signals"]], "metrics": m, "baseline": [
                           {"cpu": 8, "mem": 58, "lat": 30, "rps": 2}], "prediction": None,
                       "deploys": ([{"service": svc, "version": "v2", "previous": "v1", "note": "deploy", "ago_s": 25}]
                                   if t.get("deploy") else "none"),
                       "kb": {"text": "Never seen before"}}
                logs = "\n".join([f"2026-12-05 10:00:0{i} " + t["log"].format(svc=svc) for i in range(3)])
                vlogs = "\n".join(f"{x} ERROR Upstream call failed: dependency '{svc}' error" for x in victims) or "(none)"
                action = DEFAULT_ACTION[ftype]
                comp = {"summary": f"{svc}: {ftype.replace('_', ' ')}", "root_cause": t["cause"].format(svc=svc),
                        "root_cause_service": svc,
                        "evidence": [t["log"].format(svc=svc), t["signals"][0]],
                        "confidence": 90 if not t["risky"] else 70, "severity": t["severity"],
                        "recommended_action": action, "action_reason": f"Standard verified fix for {ftype.replace('_', ' ')}",
                        "alternative_action": "recreate", "risky": t["risky"],
                        "jarvis_line": f"Sir, {svc} has a {ftype.replace('_', ' ')}. Applying {action}."}
                rows.append({"prompt": ai.build_prompt(ctx, logs, vlogs), "completion": json.dumps(comp),
                             "incident_id": "", "service": svc, "failure_type": ftype, "action": action,
                             "outcome": "template", "label_source": "template", "ai_source": ""})
    return rows


# ---------------------------------------------------------------- files
FIELDS = ["prompt", "completion", "incident_id", "service", "failure_type", "action", "outcome", "label_source", "ai_source"]


def write(rows, name):
    os.makedirs(OUT, exist_ok=True)
    jp, cp = os.path.join(OUT, name + ".jsonl"), os.path.join(OUT, name + ".csv")
    with open(jp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(cp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    return jp


def export(include_unverified=False, templates=True, holdout=0.3, seed=42):
    real = [r for r in (incident_row(i, include_unverified) for i in db.load_incidents(5000)) if r]
    tmpl = template_rows() if templates else []
    rows = real + tmpl
    write(rows, "sentinel_incidents")
    # stratified split so every failure type appears in the held-out test set
    rnd = random.Random(seed)
    train, test = [], []
    by_type = {}
    for r in rows:
        by_type.setdefault(r["failure_type"], []).append(r)
    for _, group in sorted(by_type.items()):
        rnd.shuffle(group)
        k = max(1, round(len(group) * holdout)) if len(group) > 1 else 0
        test += group[:k]
        train += group[k:]
    write(train, "sentinel_incidents_train")
    write(test, "sentinel_incidents_test")
    with open(os.path.join(OUT, "adaption_seed_prompt.txt"), "w", encoding="utf-8") as f:
        f.write(SEED_PROMPT)
    print(f"Real verified incidents: {len(real)} | template rows: {len(tmpl)} | total {len(rows)}")
    print(f"Train {len(train)} / held-out test {len(test)}  ->  {OUT}")
    for t, g in sorted(by_type.items()):
        print(f"  {t:<14} {len(g)} rows")
    return train, test


# ---------------------------------------------------------------- Adaption API (SDK: pip install adaption)
def adaption_client():
    if not config.ADAPTION_API_KEY:
        sys.exit("Set ADAPTION_API_KEY in .env first (Adaption app -> Settings -> API keys).")
    try:
        from adaption import Adaption
    except ImportError:
        sys.exit("Run: pip install adaption")
    return Adaption(api_key=config.ADAPTION_API_KEY)


COLUMN_MAPPING = {"prompt": "prompt", "completion": "completion"}
RECIPES = {"recipes": {"prompt_rephrase": False,      # keep Sentinel's exact machine prompt format
                       "deduplication": True, "reasoning_traces": False}}
BLUEPRINT = ("Completions must be ONE JSON object with keys summary, root_cause, root_cause_service, evidence, "
             "confidence, severity, recommended_action, action_reason, alternative_action, risky, jarvis_line. "
             "recommended_action is one of restart, recreate, scale, rollback, none. Evidence must be copied from "
             "the prompt. Heal only the root service.")


def wait_ingested(c, dataset_id, timeout=900):
    """Wait until the file is imported (an adapt-mode upload then waits for its adapt call)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = c.datasets.get_status(dataset_id)
        if st.status == "failed":
            sys.exit(f"Import failed: {st.message or st.error_data}")
        if st.row_count is not None or st.status in ("awaiting_input", "succeeded"):
            print(f"Imported: status {st.status}, rows {st.row_count}")
            return st
        time.sleep(4)
    sys.exit("Timed out waiting for the import")


def upload(path, raw=False, run=False):
    """Default: Adaptive Data upload + adapt with the prompt/completion mapping (this is what fills the
    Measure / quality tabs). --raw: AutoScientist-only upload that skips Adaptive Data (no quality metrics)."""
    c = adaption_client()
    if raw:
        r = c.datasets.upload_file(path, name="Sentinel-Incidents (raw)", processing_mode="raw",
                                   column_mapping=COLUMN_MAPPING)
        print("Uploaded (raw, for AutoScientist). dataset_id =", r.dataset_id)
        wait_ingested(c, r.dataset_id)
        print("Note: raw datasets skip Adaptive Data, so the app's quality/Measure numbers stay empty.")
        return r.dataset_id
    r = c.datasets.upload_file(path, name="Sentinel-Incidents")
    print("Uploaded. dataset_id =", r.dataset_id)
    wait_ingested(c, r.dataset_id)
    adapt(r.dataset_id, run)
    return r.dataset_id


def adapt(dataset_id, run=False):
    """Set the column mapping (prompt -> Prompt, completion -> Completion) and run Adaptive Data."""
    c = adaption_client()
    kw = dict(column_mapping=COLUMN_MAPPING, recipe_specification=RECIPES, training_type="instruction_dataset",
              brand_controls={"blueprint": BLUEPRINT, "hallucination_mitigation": True})
    est = c.datasets.adapt(dataset_id, estimate=True, **kw)
    print(f"Adapt estimate: {est.estimated_credits_consumed} credits, ~{est.estimated_minutes} min")
    if not run:
        print(f"Nothing spent. To run it: python adaption_export.py --adapt --dataset-id {dataset_id} --yes")
        return
    r = c.datasets.adapt(dataset_id, job_specification={"idempotency_key": f"sentinel-adapt-{dataset_id}"}, **kw)
    print("Adaptive Data run started:", r.run_id)
    st = c.datasets.wait_for_completion(dataset_id, timeout=3600)
    print("Run status:", st.status, "| rows:", st.row_count)
    try:
        ev = c.datasets.wait_for_evaluation(dataset_id, timeout=900)
        print(f"Quality: grade {ev.quality.grade_before} -> {ev.quality.grade_after}, "
              f"score {ev.quality.score_before} -> {ev.quality.score_after}" if ev.quality else f"Evaluation: {ev.status}")
    except Exception as e:
        print("Evaluation not ready yet (check the app later):", str(e)[:120])


def augment(dataset_id, rows, run):
    c = adaption_client()
    est = c.datasets.augment(dataset_id, similar_rows=rows, estimate=True)
    print(f"Estimate: {est.estimated_credits_consumed} credits for {rows} similar rows")
    if not run:
        print("Nothing spent. Add --yes to run it.")
        return
    r = c.datasets.augment(dataset_id, similar_rows=rows, idempotency_key=f"sentinel-aug-{dataset_id}-{rows}")
    print("Augment started. New dataset_id =", r.dataset_id)
    st = c.datasets.wait_for_completion(r.dataset_id, timeout=3600)
    print("Status:", st.status, "| rows:", st.row_count)


def invent(rows, run):
    c = adaption_client()
    est = c.datasets.invent(dataset_prompt=SEED_PROMPT, rows=rows, name="Sentinel-Incidents (invented)",
                            training_type="instruction_dataset", estimate=True)
    print(f"Estimate: {est.estimated_credits} credits (you have {est.available_credits})")
    if not run:
        print("Nothing spent. Add --yes to run it.")
        return
    r = c.datasets.invent(dataset_prompt=SEED_PROMPT, rows=rows, name="Sentinel-Incidents (invented)",
                          training_type="instruction_dataset", idempotency_key=f"sentinel-invent-{rows}")
    print("Invent started. dataset_id =", r.id)
    st = c.datasets.wait_for_completion(r.id, timeout=3600)
    print("Status:", st.status, "| rows:", st.row_count)


def download(dataset_id):
    c = adaption_client()
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"adaption_{dataset_id}.jsonl")
    c.datasets.download(dataset_id, file_format="jsonl").write_to_file(path)
    print("Saved", path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="also include incidents whose fix was not verified")
    ap.add_argument("--no-templates", action="store_true", help="only real incidents, no templated seed rows")
    ap.add_argument("--upload", action="store_true", help="upload the train split to Adaption (Adaptive Data)")
    ap.add_argument("--raw", action="store_true", help="with --upload: raw upload for AutoScientist only")
    ap.add_argument("--adapt", action="store_true", help="set column mapping + run Adaptive Data on --dataset-id")
    ap.add_argument("--augment", type=int, help="expand an uploaded dataset by N similar rows")
    ap.add_argument("--invent", type=int, help="invent N rows from the seed description")
    ap.add_argument("--dataset-id", help="Adaption dataset id for --augment")
    ap.add_argument("--download", metavar="DATASET_ID", help="download an Adaption dataset as JSONL")
    ap.add_argument("--yes", action="store_true", help="really run paid steps (default: estimate only)")
    a = ap.parse_args()
    if a.download:
        download(a.download)
    elif a.adapt:
        if not a.dataset_id:
            sys.exit("--adapt needs --dataset-id")
        adapt(a.dataset_id, a.yes)
    elif a.augment:
        if not a.dataset_id:
            sys.exit("--augment needs --dataset-id (printed by --upload)")
        augment(a.dataset_id, a.augment, a.yes)
    elif a.invent:
        invent(a.invent, a.yes)
    else:
        export(a.all, not a.no_templates)
        if a.upload:
            upload(os.path.join(OUT, "sentinel_incidents_train.jsonl"), raw=a.raw, run=a.yes)
