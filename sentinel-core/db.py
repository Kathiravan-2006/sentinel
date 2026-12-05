"""SQLite storage: incidents, timeline, actions, knowledge base, deployments, AI usage.
Everything survives a Sentinel restart."""
import json, sqlite3, threading, time
import config

_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY,
    service TEXT, failure_type TEXT, kind TEXT, status TEXT,
    severity TEXT, priority REAL, started_at REAL, resolved_at REAL,
    data TEXT
);
CREATE TABLE IF NOT EXISTS timeline (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER, ts REAL, agent TEXT, event TEXT
);
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER, ts REAL, action TEXT, target TEXT,
    success INTEGER, verified INTEGER, output TEXT
);
CREATE TABLE IF NOT EXISTS knowledge (
    service TEXT, failure_type TEXT, action TEXT,
    seen INTEGER DEFAULT 0, successes INTEGER DEFAULT 0,
    total_recovery_s REAL DEFAULT 0, last_seen REAL,
    PRIMARY KEY (service, failure_type, action)
);
CREATE TABLE IF NOT EXISTS deployments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    service TEXT, version TEXT, previous TEXT, ts REAL, note TEXT
);
CREATE TABLE IF NOT EXISTS ai_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL, purpose TEXT, model TEXT, prompt_tokens INTEGER,
    output_tokens INTEGER, skipped INTEGER DEFAULT 0
);
"""


def conn():
    global _conn
    with _lock:
        if _conn is None:
            _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.executescript(SCHEMA)
            _conn.commit()
        return _conn


def q(sql, args=(), one=False):
    with _lock:
        cur = conn().execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()]
        conn().commit()
    return (rows[0] if rows else None) if one else rows


def reset_for_tests(path):
    global _conn
    with _lock:
        if _conn:
            _conn.close()
        _conn = None
        config.DB_PATH = path


# ---------- incidents ----------
INDEXED = ("service", "failure_type", "kind", "status", "severity", "priority", "started_at", "resolved_at")


def save_incident(inc):
    """Insert or update the whole incident (timeline/actions are stored in their own tables)."""
    data = {k: v for k, v in inc.items() if k not in INDEXED + ("id", "timeline", "actions")}
    with _lock:
        conn().execute(
            """INSERT INTO incidents (id, service, failure_type, kind, status, severity, priority,
                                      started_at, resolved_at, data)
               VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET service=excluded.service, failure_type=excluded.failure_type,
                 kind=excluded.kind, status=excluded.status, severity=excluded.severity,
                 priority=excluded.priority, started_at=excluded.started_at,
                 resolved_at=excluded.resolved_at, data=excluded.data""",
            (inc["id"], inc.get("service"), inc.get("failure_type"), inc.get("kind"), inc.get("status"),
             inc.get("severity"), inc.get("priority"), inc.get("started_at"), inc.get("resolved_at"),
             json.dumps(data, default=str)))
        conn().commit()


def add_timeline(incident_id, agent, event, ts=None):
    q("INSERT INTO timeline (incident_id, ts, agent, event) VALUES (?,?,?,?)",
      (incident_id, ts or time.time(), agent, event))


def add_action(incident_id, action, target, success, output, verified=None, ts=None):
    with _lock:
        cur = conn().execute(
            "INSERT INTO actions (incident_id, ts, action, target, success, verified, output) VALUES (?,?,?,?,?,?,?)",
            (incident_id, ts or time.time(), action, target, int(success),
             None if verified is None else int(verified), output))
        conn().commit()
        return cur.lastrowid


def set_action_verified(action_id, verified):
    q("UPDATE actions SET verified=? WHERE id=?", (int(verified), action_id))


def load_incidents(limit=200):
    rows = q("SELECT * FROM incidents ORDER BY id DESC LIMIT ?", (limit,))
    out = []
    for r in rows:
        inc = json.loads(r.pop("data") or "{}")
        inc.update(r)
        inc["timeline"] = q("SELECT ts, agent, event FROM timeline WHERE incident_id=? ORDER BY id", (r["id"],))
        inc["actions"] = q("SELECT id, ts, action, target, success, verified, output FROM actions "
                           "WHERE incident_id=? ORDER BY id", (r["id"],))
        out.append(inc)
    return out[::-1]


def next_incident_id():
    r = q("SELECT COALESCE(MAX(id), 0) AS m FROM incidents", one=True)
    return r["m"] + 1


# ---------- deployments ----------
def add_deployment(service, version, previous, note=""):
    q("INSERT INTO deployments (service, version, previous, ts, note) VALUES (?,?,?,?,?)",
      (service, version, previous, time.time(), note))


def deployments(limit=20):
    return q("SELECT * FROM deployments ORDER BY id DESC LIMIT ?", (limit,))


def last_deployment(service):
    return q("SELECT * FROM deployments WHERE service=? ORDER BY id DESC LIMIT 1", (service,), one=True)


# ---------- AI usage ----------
def add_ai_usage(purpose, model, prompt_tokens, output_tokens, skipped=False):
    q("INSERT INTO ai_usage (ts, purpose, model, prompt_tokens, output_tokens, skipped) VALUES (?,?,?,?,?,?)",
      (time.time(), purpose, model, prompt_tokens, output_tokens, int(skipped)))
