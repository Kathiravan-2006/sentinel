"""Predictive failure detection.
Fits a straight line (linear regression) through the last readings of a metric
and estimates how many seconds until it crosses its limit."""
import config

RULES = {
    # metric: (limit, minimum growth per second to care, label, unit)
    "mem": (config.MEM_LIMIT_MB, 1.5, "Memory", "MB"),
    "lat": (config.LAT_LIMIT_MS, 8.0, "Latency", "ms"),
}
WINDOW = 8          # readings used for the fit (~24 s)
MIN_POINTS = 4
MIN_R2 = 0.85       # line must fit well (steady trend, not noise)
ALERT_ETA_S = 90    # raise a predicted incident if the limit is closer than this


def linear_fit(xs, ys):
    """Least squares line. Returns slope, intercept, r2."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return 0.0, my, 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    return slope, intercept, r2


def predict(points, key):
    """points: list of dicts with 'ts' (epoch seconds) and metric values.
    Returns a prediction dict (always) with alert=True when failure is coming."""
    limit, min_slope, label, unit = RULES[key]
    pts = [p for p in points[-WINDOW:] if p.get("up", True)]
    result = {"metric": key, "label": label, "limit": limit, "alert": False,
              "slope": 0.0, "r2": 0.0, "eta_s": None, "unit": unit}
    if len(pts) < MIN_POINTS:
        return result
    # Try the most recent 4..8 readings and keep the best straight-line fit,
    # so a fresh trend is spotted quickly even after a long flat period.
    best = None
    for n in range(MIN_POINTS, len(pts) + 1):
        seg = pts[-n:]
        t0 = seg[0]["ts"]
        slope, intercept, r2 = linear_fit([p["ts"] - t0 for p in seg], [float(p[key]) for p in seg])
        growth = float(seg[-1][key]) - float(seg[0][key])
        if best is None or (r2 >= MIN_R2 and slope > best[0] and growth >= 0.15 * limit):
            best = (slope, r2, growth)
    slope, r2, growth = best
    current = float(pts[-1][key])
    result.update(slope=round(slope, 2), r2=round(r2, 2), current=current)
    if slope > 0 and current < limit:
        eta = (limit - current) / slope
        result["eta_s"] = round(eta, 1)
        if slope >= min_slope and r2 >= MIN_R2 and eta <= ALERT_ETA_S and growth >= 0.15 * limit:
            result["alert"] = True
            result["text"] = (f"PREDICTED: {label} rising {slope:.1f} {unit}/s (fit R²={r2:.2f}); "
                              f"will hit {limit} {unit} in ~{eta:.0f}s")
    return result
