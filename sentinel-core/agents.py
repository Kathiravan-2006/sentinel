"""Sentinel's four agents and the shared state they work on.

  Watcher      polls every service, detects anomalies, predicts failures, correlates alerts
  Investigator checks the knowledge base, asks Gemini for the root cause, decides auto vs approval
  Healer       runs allow-listed fixes (restart / recreate / rollback / scale) with fallbacks
  Verifier     confirms the fix really worked, records the outcome in the knowledge base
"""
import copy, sys, threading, time, random
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests

import config, db, healer, knowledge, prioritizer, ai
from detector import Detector
from predictor import predict
from correlator import correlate, hold_dependency_alerts, DEPLOY_SUSPECT_S

try:   # Windows consoles: never crash on emoji in log lines
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass

LOCK = threading.RLock()
FINAL = ("resolved", "rejected", "failed", "closed")

# ------------------------------------------------------------------ shared state
latest = {}                                       # service -> latest reading
series = {s: [] for s in config.SERVICES}         # service -> readings for charts
baseline = {s: [] for s in config.SERVICES}       # service -> healthy readings only
predictions = {s: {} for s in config.SERVICES}
health_streak = {s: 0 for s in config.SERVICES}   # consecutive healthy readings
incidents = []                                    # all incidents (newest last)
_prev = {}                                        # previous counters for rates
_dep_hold = {}                                    # service -> when its dependency-only alert was first held
traffic = {"surge_until": 0.0, "sent": 0, "failed": 0}
stats = {"ticks": 0, "alerts_correlated": 0, "ai_calls_saved_kb": 0}
detector = Detector(config.SERVICES)


def ts_str(ts=None):
    return datetime.fromtimestamp(ts or time.time()).strftime("%H:%M:%S")


# ------------------------------------------------------------------ agent board (live view)
class Board:
    def __init__(self):
        self.agents = {
            "watcher": {"name": "Watcher", "role": "Monitors metrics, predicts failures, correlates alerts"},
            "investigator": {"name": "Investigator", "role": "Knowledge base + Gemini root cause analysis"},
            "healer": {"name": "Healer", "role": "Executes allow-listed recovery actions"},
            "verifier": {"name": "Verifier", "role": "Confirms recovery, teaches the knowledge base"},
        }
        for a in self.agents.values():
            a.update(state="idle", task="Standing by", since=time.time(), done=0)
        self.feed = deque(maxlen=120)

    def set(self, agent, state, task):
        with LOCK:
            a = self.agents[agent]
            if state == "idle" and a["state"] != "idle":
                a["done"] += 1
            a.update(state=state, task=task, since=time.time())

    def say(self, agent, text, incident=None):
        with LOCK:
            self.feed.append({"ts": time.time(), "time": ts_str(), "agent": agent, "text": text, "incident": incident})

    def snapshot(self):
        with LOCK:
            return {"agents": copy.deepcopy(self.agents), "feed": list(self.feed)[::-1][:60]}


board = Board()


def log(inc, agent, text):
    now = time.time()
    with LOCK:
        inc.setdefault("timeline", []).append({"ts": now, "agent": agent, "event": text})
    db.add_timeline(inc["id"], agent, text, now)
    board.say(agent, text, inc["id"])
    print(f"[{ts_str(now)}] #{inc['id']} {agent:<12} {text}")


def save(inc):
    with LOCK:
        inc["priority"], inc["priority_parts"] = prioritizer.score(inc)
        snap = copy.deepcopy(inc)
    db.save_incident(snap)


def open_incidents():
    with LOCK:
        return [i for i in incidents if i["status"] not in FINAL]


def members(inc):
    return [inc["service"]] + list(inc.get("victims", []))


def load_from_db():
    """On startup, bring back history. Incidents left open by a previous run are closed."""
    for inc in db.load_incidents(500):
        if inc["status"] not in FINAL:
            inc["status"] = "closed"
            inc["resolved_at"] = time.time()
            inc.setdefault("timeline", []).append({"ts": time.time(), "agent": "system",
                                                    "event": "Sentinel restarted; incident closed"})
            db.add_timeline(inc["id"], "system", "Sentinel restarted; incident closed")
            db.save_incident(inc)
        incidents.append(inc)
    for svc in config.VERSIONED:
        last = db.last_deployment(svc)
        if last:
            healer.versions[svc] = last["version"]


# ------------------------------------------------------------------ WATCHER
class Watcher:
    pool = ThreadPoolExecutor(max_workers=8)

    @staticmethod
    def poll(base):
        try:
            m = requests.get(base + "/metrics", timeout=config.POLL_TIMEOUT_S).json()
            return {"up": True, "cpu": m["cpu_percent"], "mem": m["memory_mb"], "lat": m["latency_ms"],
                    "requests": m["requests"], "errors": m["errors"], "dep_errors": m.get("dep_errors", 0),
                    "version": m.get("version", "v1"), "host": m.get("host")}
        except Exception:
            return {"up": False, "cpu": 0, "mem": 0, "lat": 0, "requests": 0, "errors": 0, "dep_errors": 0}

    def derive(self, name, cur, now):
        """Turn counters into per-interval rates."""
        prev = _prev.get(name)
        cur["ts"], cur["time"] = now, ts_str(now)
        if cur["up"] and prev and prev["up"] and cur["requests"] >= prev["requests"]:
            dt = max(0.5, now - prev["ts"])
            dreq = cur["requests"] - prev["requests"]
            cur["window_requests"] = dreq
            cur["rps"] = round(dreq / dt, 1)
            cur["error_rate"] = round((cur["errors"] - prev["errors"]) / dreq, 2) if dreq else 0
            cur["dep_error_rate"] = round((cur["dep_errors"] - prev["dep_errors"]) / dreq, 2) if dreq else 0
        else:
            cur.update(window_requests=0, rps=0, error_rate=0, dep_error_rate=0)
        _prev[name] = cur

    def tick(self):
        board.set("watcher", "working", f"Scanning {len(config.SERVICES)} services")
        now = time.time()
        futures = {n: self.pool.submit(self.poll, b) for n, b in config.SERVICES.items()}
        readings = {n: f.result() for n, f in futures.items()}
        confirmed, raw_map = {}, {}
        for name, cur in readings.items():
            self.derive(name, cur, now)
            if cur["up"] and name in config.VERSIONED:
                healer.versions[name] = cur["version"]
            cur["extra_replicas"] = _replicas.get(name, 0)
            cur["replicas"] = 1 + cur["extra_replicas"]
            with LOCK:
                series[name] = (series[name] + [{k: cur.get(k) for k in
                                ("ts", "time", "mem", "lat", "cpu", "rps", "error_rate", "up")}])[-100:]
            ok, raw = detector.check(name, cur, baseline[name])
            preds = {k: predict(series[name], k) for k in ("mem", "lat")}
            predictions[name] = preds
            alert = next((p for p in preds.values() if p["alert"]), None)
            if alert and not ok:
                ok = [{"code": alert["metric"] + "_trend", "text": alert["text"], "predicted": True}]
            healthy = not raw and not alert
            cur["healthy"] = healthy
            cur["signals"] = [s["text"] for s in (raw or ok)]
            health_streak[name] = health_streak[name] + 1 if healthy else 0
            if healthy:
                baseline[name] = (baseline[name] + [cur])[-60:]
            else:
                raw_map[name] = raw or ok
            if ok:
                confirmed[name] = ok
            with LOCK:
                latest[name] = cur

        confirmed, notes = hold_dependency_alerts(confirmed, raw_map, self.recent_deploys(now), _dep_hold, now)
        for n in notes:
            board.say("watcher", n)
            print(f"[{ts_str(now)}]    watcher      {n}")
        for group in correlate(confirmed, raw_map):
            self.handle(group, readings)
        self.auto_resolve()
        stats["ticks"] += 1
        bad = [s for s in config.SERVICES if not latest[s]["healthy"]]
        board.set("watcher", "alert" if bad else "idle",
                  f"Anomaly on {', '.join(bad)}" if bad else "All services nominal")

    @staticmethod
    def recent_deploys(now):
        """Versioned services deployed in the last few minutes and not rolled back since."""
        out = {}
        for svc in config.VERSIONED:
            last = db.last_deployment(svc)
            if last and last.get("note") == "deploy" and now - last["ts"] < DEPLOY_SUSPECT_S:
                out[svc] = last
        return out

    def handle(self, group, readings):
        root, victims = group["root"], group["victims"]
        with LOCK:
            active = open_incidents()
            owner = next((i for i in active if root in members(i)), None)
            if owner and owner["status"] in ("healing", "verifying"):
                return                                      # blips caused by the fix itself are ignored
            if owner:                                       # already being handled: just refresh
                newv = [v for v in victims if v not in members(owner)]
                if newv:
                    owner["victims"] = owner.get("victims", []) + newv
                merged = owner.setdefault("signals", {})
                for s, sig in group["signals"].items():
                    for x in sig:
                        kind = x["text"].split(" ")[0]
                        if not any(t.split(" ")[0] == kind for t in merged.get(s, [])):
                            merged.setdefault(s, []).append(x["text"])
                owner["metrics"] = readings[owner["service"]]
                codes = {s["code"] for s in group["signals"].get(root, [])}
                if owner.get("kind") == "predicted" and codes & {"mem", "down"} and not owner.get("prediction_confirmed"):
                    owner["prediction_confirmed"] = True
                    later = "confirmed"
                else:
                    later = None
            # an earlier incident on a victim gets re-rooted to the real root
            rerooted = next((i for i in active if i["service"] in victims), None) if not owner else None
        if owner:
            if newv:
                log(owner, "watcher", f"🔗 Correlated new alert from {', '.join(newv)} into this incident (victim)")
            if later:
                log(owner, "watcher", "📈 Detector now confirms the predicted problem (prediction was right)")
            save(owner)
            return
        if rerooted:
            old = rerooted["service"]
            sig = group["signals"][root]
            recent = db.last_deployment(root)
            recent = recent if recent and recent.get("note") == "deploy" else None
            ftype = knowledge.classify(sig, readings[root], recent, surge=time.time() < traffic["surge_until"])
            with LOCK:
                rerooted["victims"] = sorted(set(rerooted.get("victims", []) + [old] + victims) - {root})
                rerooted["service"] = root
                rerooted["failure_type"] = ftype
                rerooted["reasons"] = [x["text"] for x in sig]
                rerooted["metrics"] = readings[root]
                rerooted["version"] = readings[root].get("version")
                for s, v in group["signals"].items():
                    rerooted.setdefault("signals", {})[s] = [x["text"] for x in v]
                status = rerooted["status"]
                if status in ("awaiting_approval", "watching"):
                    rerooted["status"] = "investigating"
            log(rerooted, "watcher", f"🔗 Re-correlated: real root is {root}; {old} is only a victim. "
                                     f"Reclassified as {ftype.replace('_', ' ')}")
            save(rerooted)
            if status in ("awaiting_approval", "watching"):
                # the plan was made for the wrong service: investigate the real root now
                threading.Thread(target=Investigator().run, args=(rerooted,), daemon=True).start()
            # healing / verifying: the Healer notices the new root and hands it back to the Investigator
            # investigating: the Investigator notices when it finishes and starts over
            return
        self.open_incident(group, readings)

    def open_incident(self, group, readings):
        root, victims = group["root"], group["victims"]
        sig = group["signals"][root]
        predicted = all(s.get("predicted") for s in sig)
        recent = db.last_deployment(root)
        recent = recent if recent and recent.get("note") == "deploy" else None
        ftype = knowledge.classify(sig, readings[root], recent, surge=time.time() < traffic["surge_until"])
        inc = {
            "id": db.next_incident_id(), "service": root, "victims": victims,
            "kind": "predicted" if predicted else "detected", "status": "investigating",
            "failure_type": ftype, "severity": "critical" if ftype == "crash" else ("medium" if predicted else "high"),
            "started_at": time.time(), "resolved_at": None,
            "signals": {s: [x["text"] for x in v] for s, v in group["signals"].items()},
            "reasons": [x["text"] for x in sig], "metrics": readings[root],
            "prediction": next((p for p in predictions[root].values() if p["alert"]), None),
            "version": readings[root].get("version"), "timeline": [], "actions": [],
        }
        with LOCK:
            incidents.append(inc)
        save(inc)
        if predicted:
            log(inc, "watcher", f"🔮 PREDICTED failure on {root}: {inc['reasons'][0]}")
        else:
            log(inc, "watcher", f"🚨 INCIDENT on {root}: {'; '.join(inc['reasons'])}")
        if victims:
            stats["alerts_correlated"] += len(victims)
            log(inc, "watcher", f"🔗 Correlated {len(victims) + 1} alerts into 1 incident. Root: {root}. "
                                f"Victims: {', '.join(victims)} (they call {root}). Healing only the root.")
        log(inc, "watcher", f"Classified as {ftype.replace('_', ' ')}; priority score {inc['priority']}")
        threading.Thread(target=Investigator().run, args=(inc,), daemon=True).start()

    def auto_resolve(self):
        """Incidents that recover on their own (or after approval waits) get closed by the Watcher."""
        for inc in open_incidents():
            if inc["status"] in ("healing", "verifying", "investigating"):
                continue
            if all(health_streak.get(m, 0) >= 3 for m in members(inc)):
                with LOCK:
                    inc["status"], inc["resolved_at"] = "resolved", time.time()
                    inc["resolution"] = "self-recovered"
                log(inc, "watcher", "✅ Recovered on its own (no action needed)")
                save(inc)


# ------------------------------------------------------------------ INVESTIGATOR
class Investigator:
    def context(self, inc):
        svc = inc["service"]
        last = db.last_deployment(svc)
        cur_ver = healer.versions.get(svc)
        rollback_to = None
        if last and last.get("note") == "deploy" and last["version"] == cur_ver and last.get("previous"):
            rollback_to = last["previous"]
        extra = latest.get(svc, {}).get("extra_replicas", 0)
        return {
            "service": svc, "victims": inc.get("victims", []), "failure_type": inc["failure_type"],
            "signals": [{"code": "", "text": t} for t in inc.get("reasons", [])],
            "metrics": {k: inc["metrics"].get(k) for k in ("up", "cpu", "mem", "lat", "rps", "error_rate",
                                                           "dep_error_rate", "version", "replicas")},
            "baseline": [{k: b.get(k) for k in ("cpu", "mem", "lat", "rps")} for b in baseline[svc][-5:]],
            "prediction": inc.get("prediction"),
            "deploys": [{k: d[k] for k in ("service", "version", "previous", "note")} | {"ago_s": round(time.time() - d["ts"])}
                        for d in db.deployments(3)] or "none",
            "kb": knowledge.lookup(svc, inc["failure_type"]),
            "can_rollback": bool(rollback_to), "rollback_to": rollback_to,
            "can_scale": svc in config.SCALABLE and extra < config.MAX_REPLICAS - 1,
        }

    def run(self, inc):
        try:
            self._run(inc)
        except Exception as e:                      # never let one bug kill the demo
            log(inc, "investigator", f"⚠️ Investigator error: {e}. Falling back to approval.")
            with LOCK:
                inc["status"] = "awaiting_approval"
                inc.setdefault("diagnosis", {"recommended_action": "restart", "confidence": 0,
                                             "root_cause": str(e), "source": "error"})
            save(inc)
        finally:
            board.set("investigator", "idle", "Standing by")

    def _run(self, inc, attempt=0):
        board.set("investigator", "working", f"Investigating #{inc['id']} on {inc['service']}")
        started_on = inc["service"]
        ctx = self.context(inc)
        kb = ctx["kb"]
        with LOCK:
            inc["kb"] = kb
            inc["rollback_to"] = ctx["rollback_to"]
        log(inc, "investigator", f"📚 Knowledge base: {kb['text']}")

        best = kb.get("best") or {}
        usable = best.get("action") not in ("rollback", "scale") or \
            (best.get("action") == "rollback" and ctx["can_rollback"]) or \
            (best.get("action") == "scale" and ctx["can_scale"])
        if kb["confident"] and usable:
            stats["ai_calls_saved_kb"] += 1
            db.add_ai_usage("diagnosis", "knowledge-base", 0, 0, skipped=True)
            d = {"summary": f"Known issue: {inc['failure_type'].replace('_', ' ')} on {inc['service']}",
                 "root_cause": f"Matches {kb['seen']} past incident(s) of the same type on {inc['service']}. {kb['text']}.",
                 "root_cause_service": inc["service"], "evidence": inc["reasons"] + [kb["text"]],
                 "confidence": min(97, int(70 + best["rate"] * 25 + min(best["successes"], 4))),
                 "severity": inc["severity"], "recommended_action": best["action"],
                 "action_reason": f"Worked {best['successes']}/{best['seen']} times, avg recovery {best['avg_recovery_s']}s",
                 "alternative_action": "recreate", "risky": False,
                 "jarvis_line": f"Sir, I have seen this {kb['seen']} times. Applying {best['action']}, which worked {best['successes']} of {best['seen']} times.",
                 "source": "knowledge base (AI call skipped)",
                 "evaluation": {"evidence_grounded": "history", "agrees_with_rules": True, "root_in_incident": True,
                                "passed": True}, "guardrail_notes": []}
            log(inc, "investigator", "⚡ Confident known fix, skipping the AI call (faster, cheaper)")
        else:
            board.set("investigator", "working", f"Asking Gemini about #{inc['id']} ({inc['service']})")
            log(inc, "investigator", "🧠 Reading logs + metrics, asking the AI (Gemini / Sentinel-RCA) for root cause...")
            d = ai.diagnose(ctx)
        if inc["service"] != started_on and attempt < 2:
            log(inc, "investigator", f"🔁 Root moved from {started_on} to {inc['service']} while I was "
                                     f"investigating. Starting over on {inc['service']}.")
            return self._run(inc, attempt + 1)
        with LOCK:
            inc["diagnosis"] = d
            if d.get("severity") in prioritizer.SEVERITY:
                inc["severity"] = d["severity"]
            new_root = d.get("root_cause_service")
            if new_root and new_root != inc["service"] and new_root in inc.get("victims", []):
                old = inc["service"]
                inc["victims"] = [v for v in inc["victims"] if v != new_root] + [old]
                inc["service"] = new_root
                swapped = old
            else:
                swapped = None
        if swapped:
            log(inc, "investigator", f"🧠 AI evidence points to {inc['service']} as root (not {swapped})")
        log(inc, "investigator", f"🧠 Root cause ({d.get('source')}): {d.get('root_cause')}")
        ev = d.get("evaluation", {})
        log(inc, "investigator", f"🧪 Self-check: evidence grounded {ev.get('evidence_grounded')}, "
                                 f"agrees with rules: {ev.get('agrees_with_rules')}, confidence {d.get('confidence')}%")
        for n in d.get("guardrail_notes", []):
            log(inc, "investigator", f"🛡 Guardrail: {n}")
        log(inc, "investigator", f"🤖 {d.get('jarvis_line')}")
        save(inc)

        action = d.get("recommended_action", "none")
        down = inc["failure_type"] == "crash"
        safe = (not d.get("risky")) and d.get("confidence", 0) >= config.AUTO_CONFIDENCE and ev.get("passed", False)
        if action == "none" and not down:
            with LOCK:
                inc["status"] = "watching"
            log(inc, "investigator", "AI recommends no action. Watching.")
            save(inc)
        elif down or safe:
            reason = "service is down" if down else f"safe action, confidence {d.get('confidence')}%"
            log(inc, "investigator", f"⚡ Auto-approved '{action if action != 'none' else 'restart'}' ({reason})")
            Healer().heal(inc, action if action != "none" else "restart", d.get("alternative_action"))
        else:
            with LOCK:
                inc["status"] = "awaiting_approval"
            log(inc, "investigator", f"⏸ Waiting for human approval to '{action}' "
                                     f"(risky={d.get('risky')}, confidence {d.get('confidence')}%)")
            save(inc)


# ------------------------------------------------------------------ HEALER
class Healer:
    def heal(self, inc, first, alternative=None):
        try:
            self._heal(inc, first, alternative)
        except Exception as e:
            with LOCK:
                inc["status"] = "failed"
            log(inc, "healer", f"🛑 Healer error: {e}")
            save(inc)
        finally:
            board.set("healer", "idle", "Standing by")
            board.set("verifier", "idle", "Standing by")

    def _heal(self, inc, first, alternative):
        target = inc["service"]
        with LOCK:
            inc["status"] = "healing"
        save(inc)
        for action in healer.plan_for(first, alternative):
            if inc["service"] != target:
                return self.handoff(inc, target)
            if action == "rollback" and not inc.get("rollback_to"):
                continue
            if action == "scale" and target not in config.SCALABLE:
                continue
            label = f"{action} {target}" + (f" -> {inc['rollback_to']}" if action == "rollback" else "")
            board.set("healer", "working", f"#{inc['id']}: {label}")
            log(inc, "healer", f"🔧 Executing: {label}")
            started = time.time()
            before = healer.versions.get(target) or "?"
            ok, out = healer.execute(action, target, {"rollback_to": inc.get("rollback_to")})
            act = {"ts": time.time(), "action": action, "target": target, "success": int(ok), "output": out}
            act["id"] = db.add_action(inc["id"], action, target, ok, out)
            with LOCK:
                inc.setdefault("actions", []).append(act)
            if ok and action == "rollback":
                db.add_deployment(target, inc["rollback_to"], before, "rollback")
                healer.versions[target] = inc["rollback_to"]
            if ok and action == "scale":
                refresh_replicas()
            if not ok:
                log(inc, "healer", f"❌ {action} command failed: {out[-160:]}")
                knowledge.record(target, inc["failure_type"], action, False)
                continue
            log(inc, "healer", f"✔ {action} done in {time.time() - started:.1f}s, handing to Verifier")
            board.set("healer", "idle", "Standing by")
            verified, secs = Verifier().verify(inc, action)
            db.set_action_verified(act["id"], verified)
            act["verified"] = int(verified)
            if not verified and inc["service"] != target:
                return self.handoff(inc, target)
            total = time.time() - inc["started_at"]
            knowledge.record(target, inc["failure_type"], action, verified, total)
            if verified:
                with LOCK:
                    inc["status"], inc["resolved_at"] = "resolved", time.time()
                    inc["resolution"] = action
                    inc["mttr_s"] = round(total, 1)
                log(inc, "verifier", f"✅ Verified healthy after '{action}' ({secs:.0f}s). "
                                     f"Total time to recover {total:.0f}s. Knowledge base updated.")
                save(inc)
                return
            log(inc, "verifier", f"⚠️ '{action}' did not fix it, trying next strategy")
            save(inc)
            with LOCK:
                inc["status"] = "healing"
        with LOCK:
            inc["status"] = "failed"
        log(inc, "healer", "🛑 All fixes failed. Human engineer needed.")
        save(inc)


    def handoff(self, inc, old):
        """The Watcher found the real root while we were fixing a victim: stop, re-plan for the root."""
        with LOCK:
            inc["status"] = "investigating"
        log(inc, "healer", f"↪ Stopped fixing {old}: it is only a victim. Handing {inc['service']} "
                           f"(the real root) back to the Investigator.")
        save(inc)
        threading.Thread(target=Investigator().run, args=(inc,), daemon=True).start()


# ------------------------------------------------------------------ VERIFIER
class Verifier:
    TIMEOUT = 50

    def verify(self, inc, action):
        with LOCK:
            inc["status"] = "verifying"
        save(inc)
        who = members(inc)
        board.set("verifier", "working", f"#{inc['id']}: checking {', '.join(who)} after {action}")
        log(inc, "verifier", f"🔍 Verifying {', '.join(who)} (need 2 healthy readings in a row each)...")
        start = time.time()
        reported = set()
        root = inc["service"]
        while time.time() - start < self.TIMEOUT:
            time.sleep(1.5)
            if inc["service"] != root:              # re-rooted mid-check: stop waiting, let the Healer re-plan
                return False, time.time() - start
            for m in who:
                if health_streak.get(m, 0) >= 2 and m not in reported:
                    reported.add(m)
                    cur = latest.get(m, {})
                    log(inc, "verifier", f"✓ {m}: up, mem {cur.get('mem')} MB, latency {cur.get('lat')} ms, "
                                         f"errors {int((cur.get('error_rate') or 0) * 100)}%")
            if all(health_streak.get(m, 0) >= 2 for m in who):
                return True, time.time() - start
        return False, time.time() - start


# ------------------------------------------------------------------ human-triggered operations
def approve(inc):
    action = (inc.get("diagnosis") or {}).get("recommended_action") or "restart"
    if action == "none":
        action = "restart"
    log(inc, "human", f"👤 Human APPROVED '{action}'")
    threading.Thread(target=Healer().heal, args=(inc, action, (inc.get("diagnosis") or {}).get("alternative_action")),
                     daemon=True).start()


def reject(inc):
    with LOCK:
        inc["status"], inc["resolved_at"] = "rejected", time.time()
    log(inc, "human", "👤 Human REJECTED the fix")
    save(inc)


def deploy(service, version):
    prev = healer.versions.get(service) or "v1"
    board.say("healer", f"🚀 Deploy requested: {service} {prev} → {version}")
    ok, out = healer.deploy(service, version)
    if ok:
        db.add_deployment(service, version, prev, "deploy")
        board.say("healer", f"🚀 Deployed {service} {version} (previous {prev})")
    else:
        board.say("healer", f"❌ Deploy failed: {out[-160:]}")
    return ok, out


def refresh_replicas():
    """Ask Docker how many extra copies of each scalable service are running."""
    for svc in config.SCALABLE:
        _replicas[svc] = healer.replica_count(svc)


_replicas = {}


def manual_scale(service, extra):
    ok, out = healer.scale(service, extra)
    board.say("healer", f"{'📦' if ok else '❌'} Scale {service} to {1 + int(extra)} container(s) (human request)")
    refresh_replicas()
    return ok, out


# ------------------------------------------------------------------ synthetic users (traffic)
def traffic_loop():
    pool = ThreadPoolExecutor(max_workers=40)
    inflight = [0]
    lock = threading.Lock()

    def hit():
        try:
            r = requests.get(config.SERVICES["frontend"] + "/", timeout=4)
            ok = r.status_code < 500
        except Exception:
            ok = False
        with lock:
            inflight[0] -= 1
            traffic["sent"] += 1
            traffic["failed"] += 0 if ok else 1

    while True:
        rps = config.SURGE_TRAFFIC_RPS if time.time() < traffic["surge_until"] else config.BASE_TRAFFIC_RPS
        if rps <= 0:
            time.sleep(1)
            continue
        with lock:
            busy = inflight[0] >= 38
            if not busy:
                inflight[0] += 1
        if not busy:
            pool.submit(hit)
        time.sleep(random.expovariate(rps) if rps > 0 else 1)


def watcher_loop():
    w = Watcher()
    n = 0
    while True:
        t0 = time.time()
        try:
            if n % 5 == 0:
                threading.Thread(target=refresh_replicas, daemon=True).start()
            w.tick()
        except Exception as e:
            print("Watcher error (continuing):", e)
        n += 1
        time.sleep(max(0.2, config.POLL_SECONDS - (time.time() - t0)))


def start():
    load_from_db()
    threading.Thread(target=watcher_loop, daemon=True).start()
    threading.Thread(target=traffic_loop, daemon=True).start()
