"""Operational knowledge base: remembers which fix worked for which failure,
so Sentinel gets faster and cheaper every time it sees a repeat problem."""
import time
import config, db

# Default fix per failure type (used by rules and to sanity check the AI)
DEFAULT_ACTION = {
    "crash": "restart",
    "memory_leak": "restart",
    "cpu_spike": "restart",
    "high_latency": "restart",
    "traffic_surge": "scale",
    "bad_deploy": "rollback",
    "error_spike": "restart",
    "dependency": "none",
}

DEPLOY_WINDOW_S = 15 * 60   # errors within 15 min of a deploy are blamed on the deploy


def classify(signals, cur, recent_deploy=None, surge=False):
    """Turn detector signals into one failure type."""
    codes = {s["code"] for s in signals}
    if "down" in codes:
        return "crash"
    if "deploy_suspect" in codes:          # callers failing right after this service was deployed
        return "bad_deploy"
    if "errors" in codes:
        if recent_deploy and time.time() - recent_deploy["ts"] < DEPLOY_WINDOW_S:
            return "bad_deploy"
        return "error_spike"
    if "mem" in codes or "mem_trend" in codes:
        return "memory_leak"
    busy = surge or cur.get("rps", 0) >= 8
    if ("cpu" in codes or "lat" in codes or "lat_trend" in codes) and busy:
        return "traffic_surge"
    if "cpu" in codes:
        return "cpu_spike"
    if "lat" in codes or "lat_trend" in codes:
        return "high_latency"
    if "dep_errors" in codes:
        return "dependency"
    return "error_spike"


def lookup(service, failure_type):
    rows = db.q("SELECT * FROM knowledge WHERE service=? AND failure_type=? ORDER BY successes DESC, seen DESC",
                (service, failure_type))
    total_seen = sum(r["seen"] for r in rows)
    total_ok = sum(r["successes"] for r in rows)
    best = None
    for r in rows:
        rate = r["successes"] / r["seen"] if r["seen"] else 0
        cand = {"action": r["action"], "seen": r["seen"], "successes": r["successes"], "rate": round(rate, 2),
                "avg_recovery_s": round(r["total_recovery_s"] / r["successes"], 1) if r["successes"] else None}
        if best is None or (cand["rate"], cand["successes"]) > (best["rate"], best["successes"]):
            best = cand
    confident = bool(best and best["successes"] >= config.KB_MIN_SEEN and best["rate"] >= config.KB_MIN_SUCCESS)
    return {"service": service, "failure_type": failure_type, "seen": total_seen, "worked": total_ok,
            "best": best, "confident": confident,
            "text": (f"Seen {total_seen} time(s) before; {best['action']} worked {best['successes']}/{best['seen']}"
                     if best else "Never seen before")}


def record(service, failure_type, action, success, recovery_s=0.0):
    if not action or action == "none":
        return
    db.q("""INSERT INTO knowledge (service, failure_type, action, seen, successes, total_recovery_s, last_seen)
            VALUES (?,?,?,1,?,?,?)
            ON CONFLICT(service, failure_type, action) DO UPDATE SET
              seen = seen + 1, successes = successes + excluded.successes,
              total_recovery_s = total_recovery_s + excluded.total_recovery_s, last_seen = excluded.last_seen""",
         (service, failure_type, action, int(success), recovery_s if success else 0, time.time()))


def all_entries():
    rows = db.q("SELECT * FROM knowledge ORDER BY last_seen DESC")
    for r in rows:
        r["rate"] = round(r["successes"] / r["seen"], 2) if r["seen"] else 0
        r["avg_recovery_s"] = round(r["total_recovery_s"] / r["successes"], 1) if r["successes"] else None
    return rows
