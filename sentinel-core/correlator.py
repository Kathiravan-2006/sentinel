"""Alert correlation over the dependency map.
When several services alert at once, find the ROOT service (the one actually
broken) and the VICTIMS (services only failing because they call the root)."""
import config

# Signals that can be caused by a broken dependency rather than the service itself.
CASCADABLE = {"dep_errors", "lat", "lat_trend", "errors"}


def downstream_of(service, graph=None):
    """Every service that `service` depends on, directly or indirectly."""
    graph = graph or config.DEPENDS_ON
    seen, stack = [], list(graph.get(service, []))
    while stack:
        s = stack.pop()
        if s not in seen:
            seen.append(s)
            stack.extend(graph.get(s, []))
    return seen


def upstream_of(service, graph=None):
    """Every service that depends on `service` (the blast radius)."""
    graph = graph or config.DEPENDS_ON
    return [s for s in graph if service in downstream_of(s, graph)]


def is_victim(service, signals, suspects, graph=None):
    """A service is only a victim if all its signals could be cascaded AND
    something it depends on is also misbehaving."""
    codes = {s["code"] for s in signals}
    if not codes or not codes <= CASCADABLE:
        return False
    return any(d in suspects for d in downstream_of(service, graph))


def correlate(confirmed, raw, graph=None):
    """confirmed: {service: [signals]} alerts that passed the noise filter.
    raw: {service: [signals]} every service misbehaving right now (even unconfirmed).
    Returns list of groups: {"root", "victims", "signals": {svc: signals}}.
    A victim joins its root's group as soon as it shows cascade symptoms, so
    upstream alerts never open their own incidents."""
    graph = graph or config.DEPENDS_ON
    suspects = set(raw) | set(confirmed)
    roots = [s for s, sig in confirmed.items() if not is_victim(s, sig, suspects, graph)]
    groups = []
    for root in roots:
        victims = [s for s in upstream_of(root, graph)
                   if s not in roots and (s in confirmed or s in raw)
                   and is_victim(s, confirmed.get(s) or raw.get(s), suspects, graph)]
        groups.append({"root": root, "victims": victims,
                       "signals": {s: confirmed.get(s) or raw.get(s) for s in [root] + victims}})
    return groups


def graph_view(latest, open_incidents):
    """Nodes + edges for the dashboard's live dependency map."""
    roles = {}
    for inc in open_incidents:
        roles[inc["service"]] = "root"
        for v in inc.get("victims", []):
            roles.setdefault(v, "victim")
    nodes = []
    for s in config.DEPENDS_ON:
        cur = latest.get(s, {})
        nodes.append({"id": s, "up": cur.get("up", False), "healthy": cur.get("healthy", False),
                      "role": roles.get(s, "ok"), "replicas": cur.get("replicas", 1),
                      "version": cur.get("version", "?"), "impact": config.BUSINESS_IMPACT.get(s, 10)})
    edges = []
    for s, deps in config.DEPENDS_ON.items():
        for d in deps:
            broken = roles.get(d) in ("root", "victim") and roles.get(s) in ("root", "victim")
            edges.append({"from": s, "to": d, "broken": broken})
    return {"nodes": nodes, "edges": edges}


# ---------------------------------------------------------------- dependency-only alerts
# "Dependency failures" means this service's calls to something downstream are failing.
# On its own it never proves THIS service is broken, so it is not allowed to open an
# incident straight away. Example: right after a bad deploy of orders, the frontend's
# calls to orders fail a few seconds before orders' own error rate is visible.
DEP_HOLD_S = 20            # wait this long for the downstream service to show its own symptoms
DEPLOY_SUSPECT_S = 300     # a downstream deploy this recent is the prime suspect


def dependency_only(signals):
    codes = {s["code"] for s in signals}
    return "dep_errors" in codes and codes <= CASCADABLE


def hold_dependency_alerts(confirmed, raw, recent_deploys, held, now, graph=None):
    """Re-root or hold alerts that only say "my downstream is failing".
    confirmed / raw: {service: [signals]} as for correlate().
    recent_deploys: {service: deployment row} for services deployed in the last DEPLOY_SUSPECT_S.
    held: {service: first_seen_ts}, kept between ticks by the caller (updated in place).
    Returns (confirmed, notes). In the new confirmed map:
      - a dependency-only alert whose downstream was just deployed is moved onto that
        downstream service (the deploy is the root, the caller is its victim);
      - other dependency-only alerts with no misbehaving downstream wait up to DEP_HOLD_S,
        so the real root can show up and correlate() makes the caller a victim."""
    graph = graph or config.DEPENDS_ON
    suspects = set(raw) | set(confirmed)
    out, notes = dict(confirmed), []
    for svc, sig in confirmed.items():
        downs = downstream_of(svc, graph)
        if not dependency_only(sig) or not downs or any(d in suspects for d in downs):
            held.pop(svc, None)
            continue
        deployed = next((d for d in downs if d in recent_deploys), None)
        if deployed:
            dep = recent_deploys[deployed]
            text = (f"{svc} calls to {deployed} started failing right after {deployed} was deployed "
                    f"({dep.get('previous') or '?'} -> {dep['version']}): " + "; ".join(s["text"] for s in sig))
            out.pop(svc)
            out.setdefault(deployed, list(raw.get(deployed, [])))
            out[deployed] = out[deployed] + [{"code": "deploy_suspect", "text": text}]
            if svc not in held:                       # say it once, not every tick
                notes.append(f"🔗 {svc} only shows failing calls to {deployed}, which was just deployed "
                         f"({dep['version']}). Treating {deployed} as the root, not {svc}.")
            held.setdefault(svc, now)
            continue
        first = held.setdefault(svc, now)
        if now - first < DEP_HOLD_S:
            out.pop(svc)
            if first == now:
                notes.append(f"⏳ {svc} only shows failing calls to {', '.join(downs)}; waiting up to "
                             f"{DEP_HOLD_S}s for the real root to show before healing anything.")
    for svc in list(held):
        if svc not in confirmed:
            held.pop(svc)
    return out, notes
