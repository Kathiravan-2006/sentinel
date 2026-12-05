"""Cloud mode process manager (SENTINEL_MODE=cloud, used on Render).

Render runs ONE container and has no Docker inside it, so the demo services
(frontend -> orders -> payments) run here as child processes instead of
docker compose containers. The Healer still does the same real things:
  restart / recreate  -> kill the process (if alive) and start a fresh one
  rollback / deploy   -> start orders again with another APP_VERSION
  scale               -> start or stop extra orders processes (ports 8012, 8013)
A crash is real too: the crash chaos makes the process exit, and nothing brings
it back except Sentinel.  Local docker mode never imports this file.
"""
import collections, os, socket, subprocess, sys, threading, time
import requests
import config

SERVICE_DIR = os.path.join(config.ROOT, "demo-app", "service")
POOL_FILE = os.getenv("POOL_FILE", "/tmp/sentinel-orders-pool.txt")
REPLICA_PORT = 8012                    # orders copies: 8012, 8013, ...  (Render reserves 18012/18013)


def _cpu_cores():
    """CPU this container may use (0.1 on Render free). Used to show CPU as % of what we have."""
    if os.getenv("CPU_CORES"):
        return float(os.getenv("CPU_CORES"))
    try:                                                   # cgroup v2
        quota, period = open("/sys/fs/cgroup/cpu.max").read().split()[:2]
        if quota != "max":
            return int(quota) / int(period)
    except Exception:
        pass
    try:                                                   # cgroup v1
        quota = int(open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read())
        period = int(open("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read())
        if quota > 0:
            return quota / period
    except Exception:
        pass
    return 0.0


CPU = _cpu_cores()

# What every service gets. Small numbers on purpose: Render free = 0.1 CPU + 512 MB for everything.
COMMON = {
    "PYTHONUNBUFFERED": "1",
    "CHAOS_LEAK_MB": os.getenv("CHAOS_LEAK_MB", "4"),       # memory leak: 4 MB per second
    "MEM_CAP_MB": os.getenv("SERVICE_MEM_CAP_MB", "230"),   # like docker's mem_limit: OOM-killed above this
    "WORK_MS": "1",
    "LAT_WINDOW_S": "10",              # latency of the last 10 s (few requests per second here)
}
if 0 < CPU < 1:
    COMMON["CPU_CORES"] = str(CPU)

SPECS = {
    "frontend": {"port": 8001, "env": {"DOWNSTREAM": "http://127.0.0.1:8002", "DOWNSTREAM_NAME": "orders",
                                        "POOL_FILE": POOL_FILE,
                                        "PAYMENTS_URL": "http://127.0.0.1:8003"}},
    "orders":   {"port": 8002, "env": {"DOWNSTREAM": "http://127.0.0.1:8003", "DOWNSTREAM_NAME": "payments",
                                        # each orders copy handles 1 order at a time, ~2.8 per second
                                        "CAPACITY_SLOTS": os.getenv("ORDERS_SLOTS", "1"),
                                        "SLOT_MS": os.getenv("ORDERS_SLOT_MS", "350")}},
    "payments": {"port": 8003, "env": {}},
}

lock = threading.RLock()
procs = {}                                         # name -> Proc  (name: frontend, orders, orders-2, ...)
versions = {"orders": "v1"}
logs = collections.defaultdict(lambda: collections.deque(maxlen=400))   # service -> recent log lines
started = False


LOG_DIR = os.getenv("SERVICE_LOG_DIR", "/tmp/sentinel-service-logs")
_mp = None                                         # fork server context (Linux), see svcboot.py


def _forkserver():
    global _mp
    if _mp is None:
        try:
            import multiprocessing, svcboot
            ctx = multiprocessing.get_context("forkserver")
            ctx.set_forkserver_preload(["svcboot"] + svcboot.PRELOAD)
            _mp = ctx
        except Exception as e:                     # not Linux: plain subprocesses (slower start)
            print("[cloud mode] fork server not available, using subprocesses:", e, flush=True)
            _mp = False
    return _mp


class Proc:
    """One running demo service process (forked from the fork server, or a plain subprocess)."""

    def __init__(self, name, service, port, env, sock):
        self.name, self.service, self.port = name, service, port
        self.ready = threading.Event()
        self.tag = f"{name}-1" if name == service else name
        ctx = _forkserver()
        if ctx:
            import svcboot
            os.makedirs(LOG_DIR, exist_ok=True)
            self.log_path = os.path.join(LOG_DIR, f"{name}-{time.time_ns()}.log")
            open(self.log_path, "w").close()
            self.p = ctx.Process(target=svcboot.run, args=(env, sock, self.log_path, SERVICE_DIR),
                                 name=name, daemon=True)
            self.p.start()
            self.pid = self.p.pid
            threading.Thread(target=self._tail_file, daemon=True).start()
        else:
            cmd = [sys.executable, "-m", "uvicorn", "main:app", "--no-access-log", "--log-level", "info"]
            cmd += ["--fd", str(sock.fileno())] if sock else ["--host", "127.0.0.1", "--port", str(port)]
            self.p = subprocess.Popen(cmd, cwd=SERVICE_DIR, env=env, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, bufsize=1,
                                      pass_fds=(sock.fileno(),) if sock else ())
            self.pid = self.p.pid
            threading.Thread(target=self._read_pipe, daemon=True).start()

    def _line(self, line):
        line = line.rstrip()
        if not line:
            return
        if "Application startup complete" in line:
            self.ready.set()
        logs[self.service].append(f"{self.tag:<10}| {line}")
        print(f"[{self.tag}] {line}", flush=True)       # also visible in the Render "Logs" tab

    def _read_pipe(self):
        for line in iter(self.p.stdout.readline, ""):
            self._line(line)
        self._exited()

    def _tail_file(self):
        with open(self.log_path) as f:
            buf = ""
            while True:
                chunk = f.read()
                if chunk:
                    buf += chunk
                    *lines, buf = buf.split("\n")
                    for line in lines:
                        self._line(line)
                elif self.poll() is not None:
                    break
                else:
                    time.sleep(0.3)
        self._exited()
        try:
            os.remove(self.log_path)
        except OSError:
            pass

    def _exited(self):
        logs[self.service].append(f"{self.tag:<10}| process exited with code {self.poll()}")

    def poll(self):
        return self.p.poll() if isinstance(self.p, subprocess.Popen) else self.p.exitcode

    def terminate(self):
        self.p.terminate()

    def kill(self):
        self.p.kill()

    def wait(self, timeout=None):
        if isinstance(self.p, subprocess.Popen):
            return self.p.wait(timeout)
        self.p.join(timeout)
        if self.p.exitcode is None:
            raise subprocess.TimeoutExpired(self.name, timeout)
        return self.p.exitcode


def _listen(port):
    """Open the port here and hand it to the child. SO_REUSEPORT lets a new version start
    on the same port while the old one still serves: a zero-downtime deploy.
    When a process crashes its socket closes with it, so a crash is still a real outage."""
    if not hasattr(socket, "SO_REUSEPORT"):
        return None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    sock.bind(("127.0.0.1", port))
    sock.listen(128)
    sock.set_inheritable(True)
    return sock


def _spawn(name, service, port, extra_env):
    env = dict(os.environ)
    for k in ("PORT", "GEMINI_API_KEY", "ADAPTION_API_KEY", "SENTINEL_RCA_KEY"):
        env.pop(k, None)                                 # demo services never need secrets
    env.update(COMMON)
    env.update(extra_env)
    env.update({"SERVICE_NAME": service, "INSTANCE_NAME": name})
    if service in versions:
        env["APP_VERSION"] = versions[service]
    sock = _listen(port)
    try:
        p = Proc(name, service, port, env, sock)
    finally:
        if sock:
            sock.close()                                 # the child keeps its own copy
    procs[name] = p
    return p


def _stop(name, grace=3, p=None):
    p = p or procs.pop(name, None)
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(grace)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(5)


def _wait_ready(name, p, timeout=60):
    """Wait until this new process has started (slow on 0.1 CPU: Python must import everything)."""
    end = time.time() + timeout
    while time.time() < end:
        if p.poll() is not None:
            tail = "\n".join(list(logs[name.split("-")[0]])[-5:])
            return False, f"{name} exited during start-up\n{tail}"
        if p.ready.wait(0.5):
            return True, f"{name} started on port {p.port} (pid {p.pid})"
    return True, f"{name} started on port {p.port}, still warming up"


def _start(service, wait=True):
    spec = SPECS[service]
    _stop(service)
    p = _spawn(service, service, spec["port"], spec["env"])
    return _wait_ready(service, p) if wait else (True, "starting")


def _replica_names():
    return sorted([n for n in procs if n.startswith("orders-")], key=lambda n: int(n.split("-")[1]))


def _write_pool():
    urls = [f"http://127.0.0.1:{SPECS['orders']['port']}"]
    for n in _replica_names():
        urls.append(f"http://127.0.0.1:{REPLICA_PORT + int(n.split('-')[1]) - 2}")
    tmp = POOL_FILE + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(urls) + "\n")
    os.replace(tmp, POOL_FILE)


# ------------------------------------------------------------------ used by monitor.py
def start_all():
    global started
    with lock:
        if started:
            return
        started = True
        _write_pool()
        for svc in ("payments", "orders", "frontend"):
            _start(svc, wait=False)
    print(f"[cloud mode] demo services starting as processes (CPU quota {CPU or 'unlimited'})", flush=True)


def wait_ready(timeout=180):
    """Wait until every demo service answers, so Sentinel does not report start-up as a crash."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            if all(requests.get(f"http://127.0.0.1:{s['port']}/health", timeout=3).status_code == 200
                   for s in SPECS.values()):
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def stop_all():
    with lock:
        for n in list(procs):
            _stop(n, grace=1)


def get_logs(service, n=40):
    lines = list(logs[service])[-n:]
    return "\n".join(lines) if lines else f"(no log lines yet for {service})"


# ------------------------------------------------------------------ used by healer.py
def restart(service):
    if service not in SPECS:
        return False, f"Unknown service {service}"
    with lock:
        return _start(service)


def replica_count(service):
    if service not in config.SCALABLE:
        return 0
    with lock:
        return len([n for n in _replica_names() if procs[n].poll() is None])


def scale(service, extra):
    if service not in config.SCALABLE:
        return False, f"{service} is not scalable"
    n = max(0, min(config.MAX_REPLICAS - 1, int(extra)))
    out = []
    with lock:
        for name in _replica_names():               # drop dead or surplus copies
            if procs[name].poll() is not None or int(name.split("-")[1]) - 1 > n:
                _stop(name, grace=1)
                out.append(f"stopped {name}")
        new = []
        for i in range(2, n + 2):
            name = f"{service}-{i}"
            if name not in procs:
                new.append((name, _spawn(name, service, REPLICA_PORT + i - 2, SPECS[service]["env"])))
        ok = True
        for name, p in new:
            good, msg = _wait_ready(name, p)
            ok = ok and good
            out.append(msg)
        _write_pool()
    return ok, "\n".join(out) or f"{service} already at {1 + n} process(es)"


def _replace(name, service, port):
    """Rolling replace: start the new process next to the old one, then stop the old one."""
    old = procs.pop(name, None)
    new = _spawn(name, service, port, SPECS[service]["env"])
    ok, msg = _wait_ready(name, new)
    if not ok and old and old.poll() is None:
        procs[name] = old                                # new version failed to start: keep the old one
        return False, msg
    _stop(name, grace=3, p=old)
    return ok, msg


def deploy(service, version):
    if service not in versions:
        return False, f"{service} is not a versioned service"
    with lock:
        versions[service] = version
        ok, msgs = True, []
        for name in [service] + _replica_names():      # every copy runs the same version
            port = SPECS[service]["port"] if name == service else REPLICA_PORT + int(name.split("-")[1]) - 2
            good, m = _replace(name, service, port)
            ok, msgs = ok and good, msgs + [m]
    return ok, f"{service} now runs {version} (rolling restart, no downtime)\n" + "\n".join(msgs)
