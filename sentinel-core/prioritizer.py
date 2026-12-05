"""Incident prioritisation: score 0-100 from severity, business impact,
blast radius (how many services are hurt), duration and urgency."""
import time
import config

SEVERITY = {"critical": 40, "high": 30, "medium": 20, "low": 10}


def score(inc, now=None):
    now = now or time.time()
    parts = {
        "severity": SEVERITY.get(inc.get("severity") or "high", 25),
        "business_impact": config.BUSINESS_IMPACT.get(inc.get("service"), 10),
        "blast_radius": min(14, 7 * len(inc.get("victims", []))),
    }
    end = inc.get("resolved_at") or now
    minutes = max(0, (end - (inc.get("started_at") or now)) / 60)
    parts["duration"] = round(min(16, minutes * 2), 1)
    eta = (inc.get("prediction") or {}).get("eta_s")
    parts["urgency"] = 10 if (inc.get("kind") == "predicted" and eta is not None and eta < 30) else 0
    total = min(100, round(sum(parts.values()), 1))
    return total, parts


def ranked(incidents):
    """Open incidents first, highest score first; then recent closed ones."""
    active = [i for i in incidents if i.get("status") not in ("resolved", "rejected", "failed", "closed")]
    for i in active:
        i["priority"], i["priority_parts"] = score(i)
    return sorted(active, key=lambda i: -i["priority"])
