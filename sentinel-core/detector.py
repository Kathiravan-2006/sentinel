"""Anomaly detection: z-score against the service's own normal + hard limits
+ error rate. A noise filter needs the problem twice in a row."""
import statistics
import config

LABELS = {"mem": "Memory", "lat": "Latency", "cpu": "CPU"}


def raw_signals(cur, baseline):
    """cur: latest reading. baseline: recent healthy readings. Returns list of signals now."""
    if not cur["up"]:
        return [{"code": "down", "text": "Service is DOWN (not responding to health probe)"}]
    sig = []
    if len(baseline) >= 5:
        for key, label in LABELS.items():
            vals = [x[key] for x in baseline[-20:]]
            mean = statistics.mean(vals)
            sd = statistics.pstdev(vals) or 1
            z = (cur[key] - mean) / sd
            if z > 3 and cur[key] - mean > config.MIN_JUMP[key]:
                sig.append({"code": key, "text": f"{label} anomaly: {cur[key]} vs normal {mean:.1f} (z-score {z:.1f})"})
    if cur["mem"] > config.MEM_LIMIT_MB and not any(s["code"] == "mem" for s in sig):
        sig.append({"code": "mem", "text": f"Memory {cur['mem']} MB is above the {config.MEM_LIMIT_MB} MB safe limit"})
    if cur["lat"] > config.LAT_LIMIT_MS and not any(s["code"] == "lat" for s in sig):
        sig.append({"code": "lat", "text": f"Response time {cur['lat']} ms is above {config.LAT_LIMIT_MS} ms"})
    if cur["cpu"] > config.CPU_LIMIT and not any(s["code"] == "cpu" for s in sig):
        sig.append({"code": "cpu", "text": f"CPU {cur['cpu']}% is above {config.CPU_LIMIT}%"})
    if cur.get("window_requests", 0) >= 3:
        if cur.get("error_rate", 0) > config.ERROR_RATE_LIMIT:
            sig.append({"code": "errors", "text": f"Error rate {cur['error_rate']*100:.0f}% (HTTP 500 from the service itself)"})
        if cur.get("dep_error_rate", 0) > config.ERROR_RATE_LIMIT:
            sig.append({"code": "dep_errors", "text": f"Dependency failures {cur['dep_error_rate']*100:.0f}% (calls to downstream service failing)"})
    return sig


class Detector:
    def __init__(self, services):
        self.strikes = {s: 0 for s in services}

    def check(self, name, cur, baseline):
        """Returns (confirmed_signals, raw_signals). Confirmed only after STRIKES_NEEDED readings in a row."""
        raw = raw_signals(cur, baseline)
        self.strikes[name] = self.strikes.get(name, 0) + 1 if raw else 0
        confirmed = raw if self.strikes[name] >= config.STRIKES_NEEDED else []
        return confirmed, raw
