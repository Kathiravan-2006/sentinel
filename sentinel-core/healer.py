"""Executes ONLY allow-listed docker compose commands (safety guardrail).
Restart, recreate, rollback (deploy previous version), scale out / in.
In cloud mode (SENTINEL_MODE=cloud, Render) the same actions run on the demo
service processes through procman.py instead of docker compose."""
import os, subprocess
import config

FALLBACK_ORDER = ["restart", "recreate"]
versions = {}          # service -> version currently running (kept fresh by the Watcher)


def plan_for(first, alternative=None):
    plan = [first] if first in ("restart", "recreate", "rollback", "scale") else []
    if alternative in ("restart", "recreate") and alternative not in plan:
        plan.append(alternative)
    return plan + [a for a in FALLBACK_ORDER if a not in plan]


def _env(extra=None):
    env = dict(os.environ)
    for svc, var in config.VERSIONED.items():
        if versions.get(svc):
            env[var] = versions[svc]          # keep the running version when recreating
    env.update(extra or {})
    return env


def run(cmd, env=None, timeout=150):
    try:
        r = subprocess.run(cmd, cwd=config.ROOT, capture_output=True, text=True, timeout=timeout, env=env or _env())
        return r.returncode == 0, ((r.stdout or "") + (r.stderr or ""))[-600:] or "ok"
    except Exception as e:
        return False, str(e)


def replica_count(service):
    """How many extra copies are running (0 = only the main container)."""
    if config.CLOUD:
        import procman
        return procman.replica_count(service)
    extra = config.SCALABLE.get(service)
    if not extra:
        return 0
    try:
        r = subprocess.run(["docker", "compose", "--profile", "scale", "ps", "-q", extra],
                           cwd=config.ROOT, capture_output=True, text=True, timeout=20)
        return len([l for l in r.stdout.splitlines() if l.strip()]) if r.returncode == 0 else 0
    except Exception:
        return 0


def deploy(service, version):
    """Deploy a version (used for the bad-deploy demo and for rollback)."""
    var = config.VERSIONED.get(service)
    if not var:
        return False, f"{service} is not a versioned service"
    if config.CLOUD:
        import procman
        ok, out = procman.deploy(service, version)
        if ok:
            versions[service] = version
        return ok, out
    targets = [service]
    profile = []
    if replica_count(service) > 0:
        targets.append(config.SCALABLE[service])
        profile = ["--profile", "scale"]
    ok, out = run(["docker", "compose", *profile, "up", "-d", "--no-deps", *targets], env=_env({var: version}))
    if ok:
        versions[service] = version
    return ok, out


def scale(service, extra_replicas):
    extra = config.SCALABLE.get(service)
    if not extra:
        return False, f"{service} is not scalable"
    n = max(0, min(config.MAX_REPLICAS - 1, int(extra_replicas)))
    if config.CLOUD:
        import procman
        return procman.scale(service, n)
    return run(["docker", "compose", "--profile", "scale", "up", "-d", "--no-deps",
                "--scale", f"{extra}={n}", extra])


def execute(action, service, ctx=None):
    """Run one allow-listed action. Returns (ok, output)."""
    ctx = ctx or {}
    if config.CLOUD and action in ("restart", "recreate"):
        import procman
        return procman.restart(service)       # a process has no state to keep: both start it fresh
    if action == "restart":
        return run(["docker", "compose", "restart", service])
    if action == "recreate":
        return run(["docker", "compose", "up", "-d", "--no-deps", "--force-recreate", service])
    if action == "rollback":
        prev = ctx.get("rollback_to")
        if not prev:
            return False, "No previous version recorded"
        return deploy(service, prev)
    if action == "scale":
        return scale(service, replica_count(service) + 2)
    return False, f"Action '{action}' is not allowed"
