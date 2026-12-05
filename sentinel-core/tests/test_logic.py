"""Unit tests for Sentinel's brain. Run from sentinel-core:  python -m pytest -q"""
import os, sys, time, tempfile
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import db, knowledge, prioritizer
from predictor import predict, linear_fit
from correlator import correlate, upstream_of, downstream_of
from detector import Detector


def fresh_db():
    db.reset_for_tests(os.path.join(tempfile.mkdtemp(), "t.db"))


def test_linear_fit_exact():
    slope, intercept, r2 = linear_fit([0, 1, 2, 3], [10, 12, 14, 16])
    assert round(slope, 3) == 2 and round(intercept, 3) == 10 and round(r2, 3) == 1


def test_predict_memory_leak_eta():
    pts = [{"ts": 100 + i * 3, "mem": 50 + i * 30, "lat": 10, "up": True} for i in range(5)]  # 10 MB/s
    p = predict(pts, "mem")
    assert p["alert"] and 10 <= p["eta_s"] <= 15   # (300-170)/10 = 13 s


def test_predict_ignores_flat_noise():
    pts = [{"ts": 100 + i * 3, "mem": 50 + (i % 2), "lat": 10, "up": True} for i in range(8)]
    assert not predict(pts, "mem")["alert"]


def test_graph_helpers():
    assert downstream_of("frontend") == ["orders", "payments"]
    assert set(upstream_of("payments")) == {"frontend", "orders"}


def test_cascade_root_is_payments():
    down = [{"code": "down", "text": "down"}]
    dep = [{"code": "dep_errors", "text": "dep"}]
    groups = correlate({"payments": down, "orders": dep, "frontend": dep}, {"payments": down, "orders": dep, "frontend": dep})
    assert len(groups) == 1
    assert groups[0]["root"] == "payments" and set(groups[0]["victims"]) == {"orders", "frontend"}


def test_bad_deploy_root_is_orders():
    err, dep = [{"code": "errors", "text": "e"}], [{"code": "dep_errors", "text": "d"}]
    groups = correlate({"orders": err, "frontend": dep}, {"orders": err, "frontend": dep})
    assert [g["root"] for g in groups] == ["orders"] and groups[0]["victims"] == ["frontend"]


def test_own_problem_is_not_victim():
    m, d = [{"code": "mem", "text": "m"}], [{"code": "down", "text": "d"}]
    groups = correlate({"frontend": m, "payments": d}, {"frontend": m, "payments": d})
    assert {g["root"] for g in groups} == {"frontend", "payments"}


def test_victim_waits_for_unconfirmed_root():
    # orders confirmed first, payments only suspected (1 strike) -> orders is a victim, no incident yet
    dep = [{"code": "dep_errors", "text": "d"}]
    assert correlate({"orders": dep}, {"orders": dep, "payments": [{"code": "down", "text": "x"}]}) == []


def test_unconfirmed_victims_join_root():
    down, dep = [{"code": "down", "text": "d"}], [{"code": "dep_errors", "text": "x"}]
    g = correlate({"payments": down}, {"payments": down, "orders": dep, "frontend": dep})
    assert g[0]["root"] == "payments" and set(g[0]["victims"]) == {"orders", "frontend"}


def test_detector_noise_filter():
    d = Detector(["a"])
    bad = {"up": False, "cpu": 0, "mem": 0, "lat": 0}
    assert d.check("a", bad, [])[0] == []          # first strike: not confirmed
    assert d.check("a", bad, [])[0][0]["code"] == "down"


def test_classify():
    now = time.time()
    assert knowledge.classify([{"code": "down"}], {}) == "crash"
    assert knowledge.classify([{"code": "errors"}], {}, {"ts": now - 30}) == "bad_deploy"
    assert knowledge.classify([{"code": "errors"}], {}, None) == "error_spike"
    assert knowledge.classify([{"code": "mem_trend"}], {}) == "memory_leak"
    assert knowledge.classify([{"code": "lat"}], {"rps": 20}) == "traffic_surge"
    assert knowledge.classify([{"code": "cpu"}], {"rps": 1}) == "cpu_spike"


def test_knowledge_learns():
    fresh_db()
    assert not knowledge.lookup("payments", "crash")["confident"]
    knowledge.record("payments", "crash", "restart", True, 12)
    knowledge.record("payments", "crash", "restart", True, 8)
    k = knowledge.lookup("payments", "crash")
    assert k["confident"] and k["best"]["action"] == "restart" and k["best"]["avg_recovery_s"] == 10
    assert "Seen 2" in k["text"]
    knowledge.record("payments", "crash", "restart", False)
    knowledge.record("payments", "crash", "restart", False)
    assert not knowledge.lookup("payments", "crash")["confident"]   # 2/4 = 50 % -> not trusted


def test_priority_order():
    now = time.time()
    a = {"service": "payments", "severity": "critical", "victims": ["orders", "frontend"], "started_at": now, "status": "open"}
    b = {"service": "frontend", "severity": "medium", "victims": [], "started_at": now, "status": "open"}
    c = {"service": "orders", "severity": "high", "victims": [], "started_at": now, "status": "resolved"}
    r = prioritizer.ranked([b, a, c])
    assert [i["service"] for i in r] == ["payments", "frontend"]
    assert r[0]["priority"] == 84


def test_incident_persistence():
    fresh_db()
    inc = {"id": db.next_incident_id(), "service": "orders", "failure_type": "bad_deploy", "kind": "detected",
           "status": "resolved", "severity": "high", "priority": 70, "started_at": 1.0, "resolved_at": 9.0,
           "victims": ["frontend"], "diagnosis": {"root_cause": "v2 bug"}}
    db.save_incident(inc)
    db.add_timeline(inc["id"], "watcher", "detected")
    db.add_action(inc["id"], "rollback", "orders", True, "ok", True)
    db.reset_for_tests(db.config.DB_PATH)          # simulate restart
    back = db.load_incidents()[0]
    assert back["victims"] == ["frontend"] and back["diagnosis"]["root_cause"] == "v2 bug"
    assert back["timeline"][0]["event"] == "detected" and back["actions"][0]["action"] == "rollback"


def test_predict_fires_early_after_flat_period():
    mem = [60, 61, 60, 60, 90, 120, 150]          # leak starts after a flat period
    pts = [{"ts": i * 3, "mem": m, "lat": 10, "up": True} for i, m in enumerate(mem)]
    p = predict(pts, "mem")
    assert p["alert"] and p["eta_s"] < 20


def test_ai_guardrails_with_fake_gemini(monkeypatch):
    """Gemini answer goes through guardrails + self-check (no network needed)."""
    import json, ai
    fresh_db()

    class Resp:
        text = json.dumps({"summary": "leak", "root_cause": "cache never evicted", "root_cause_service": "orders",
                           "evidence": ["Memory growing: 120 MB held by in-process cache"], "confidence": 92,
                           "severity": "high", "recommended_action": "rm -rf /", "risky": False,
                           "jarvis_line": "Sir, a leak."})
        usage_metadata = None

    class Models:
        def generate_content(self, **kw):
            return Resp()

    class Client:
        models = Models()

    monkeypatch.setattr(ai, "client", lambda: Client())
    monkeypatch.setattr(ai, "get_logs", lambda s, n=40: ("orders WARNING Memory growing: 120 MB held by in-process cache", 3))
    ctx = {"service": "orders", "victims": [], "failure_type": "memory_leak",
           "signals": [{"code": "mem", "text": "Memory anomaly"}], "metrics": {"mem": 120}, "baseline": [],
           "prediction": None, "deploys": "none", "kb": {"text": "Never seen before"},
           "can_rollback": False, "can_scale": False}
    d = ai.diagnose(ctx)
    assert d["recommended_action"] == "none"                 # dangerous action blocked by allow-list
    assert d["evaluation"]["evidence_grounded"] == "1/1"
    assert d["source"].startswith("gemini")
    assert db.q("SELECT COUNT(*) AS n FROM ai_usage", one=True)["n"] == 1


def test_parse_json_handles_fences():
    import ai
    assert ai.parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert ai.parse_json('Sure! {"a": 2} hope this helps') == {"a": 2}


def test_rca_fallback_when_gemini_missing(monkeypatch):
    """Gemini unavailable -> Sentinel-RCA (OpenAI-compatible endpoint) answers."""
    import ai, config
    fresh_db()

    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"choices": [{"message": {"content": '{"recommended_action": "restart"}'}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    monkeypatch.setattr(ai, "client", lambda: None)
    monkeypatch.setattr(config, "RCA_MODEL", "sentinel-rca")
    monkeypatch.setattr(config, "AI_ORDER", ["gemini", "rca"])
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: R())
    text, label = ai._call("prompt", "diagnosis")
    assert label == "sentinel-rca (sentinel-rca)" and "restart" in text


def test_export_rows_have_prompt_and_completion():
    import json, adaption_export
    rows = adaption_export.template_rows(variants=1)
    assert len(rows) >= 10
    for r in rows:
        c = json.loads(r["completion"])
        assert "Failure type guess from rules" in r["prompt"]
        assert c["recommended_action"] in ("restart", "scale", "rollback")
        assert c["root_cause_service"] in ("frontend", "orders", "payments")


def test_dependency_alert_rerooted_to_fresh_deploy():
    from correlator import hold_dependency_alerts
    dep = [{"code": "dep_errors", "text": "Dependency failures 67%"}]
    held = {}
    out, notes = hold_dependency_alerts({"frontend": dep}, {"frontend": dep},
                                        {"orders": {"version": "v2", "previous": "v1"}}, held, 100.0)
    assert "frontend" not in out and out["orders"][0]["code"] == "deploy_suspect" and notes
    g = correlate(out, {"frontend": dep})
    assert [x["root"] for x in g] == ["orders"] and g[0]["victims"] == ["frontend"]
    assert knowledge.classify(out["orders"], {}) == "bad_deploy"


def test_dependency_alert_waits_for_real_root():
    from correlator import hold_dependency_alerts, DEP_HOLD_S
    dep = [{"code": "dep_errors", "text": "d"}]
    held = {}
    out, _ = hold_dependency_alerts({"frontend": dep}, {"frontend": dep}, {}, held, 100.0)
    assert out == {}                                   # held, no incident on the victim
    err = [{"code": "errors", "text": "e"}]
    out, _ = hold_dependency_alerts({"frontend": dep, "orders": err}, {"frontend": dep, "orders": err}, {}, held, 106.0)
    assert set(out) == {"frontend", "orders"} and "frontend" not in held
    g = correlate(out, {"frontend": dep, "orders": err})
    assert [x["root"] for x in g] == ["orders"] and g[0]["victims"] == ["frontend"]
    # nothing downstream ever shows up: after the hold the caller gets its own incident
    held = {}
    hold_dependency_alerts({"frontend": dep}, {"frontend": dep}, {}, held, 100.0)
    out, _ = hold_dependency_alerts({"frontend": dep}, {"frontend": dep}, {}, held, 100.0 + DEP_HOLD_S)
    assert "frontend" in out


def test_real_problems_are_not_held():
    from correlator import hold_dependency_alerts
    down, dep, mem = [{"code": "down", "text": "x"}], [{"code": "dep_errors", "text": "d"}], [{"code": "mem", "text": "m"}]
    out, _ = hold_dependency_alerts({"payments": down, "orders": dep}, {"payments": down, "orders": dep}, {}, {}, 1.0)
    assert set(out) == {"payments", "orders"}          # cascade: correlate() handles it as before
    out, _ = hold_dependency_alerts({"frontend": mem}, {"frontend": mem}, {"orders": {"version": "v2"}}, {}, 1.0)
    assert out == {"frontend": mem}
