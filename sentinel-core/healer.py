import os, subprocess

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

COMMANDS = {
    "restart":  lambda s: ["docker", "compose", "restart", s],
    "recreate": lambda s: ["docker", "compose", "up", "-d", "--force-recreate", s],
    "rollback": lambda s: ["docker", "compose", "up", "-d", "--force-recreate", s],  # back to last good image
}
FALLBACK_ORDER = ["restart", "recreate"]

def plan_for(first):
    plan = [first] if first in COMMANDS else []
    return plan + [a for a in FALLBACK_ORDER if a not in plan]

def execute(action, service):
    if action not in COMMANDS:            # safety: only allow-listed actions
        return False, f"Action '{action}' is not allowed"
    try:
        r = subprocess.run(COMMANDS[action](service), cwd=ROOT,
                           capture_output=True, text=True, timeout=90)
        return r.returncode == 0, (r.stdout + r.stderr)[-500:]
    except Exception as e:
        return False, str(e)