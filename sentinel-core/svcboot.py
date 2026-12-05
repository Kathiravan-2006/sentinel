"""Cloud mode only: starts ONE demo service inside a process forked from a warm "fork server".

Python needs ~0.6 s of CPU to import FastAPI, uvicorn, requests and psutil. On Render's free
plan (0.1 CPU) that is 6+ seconds per restart, and it slows every other service meanwhile.
procman.py starts a fork server that imports those libraries once; each restart, rollback
or scale-out then forks a ready copy in a fraction of a second. Each copy is still a real,
separate process with its own memory: a crash or OOM kills only that copy.
"""
import os, sys

PRELOAD = ["fastapi", "uvicorn", "requests", "psutil", "starlette.responses", "uvicorn.protocols.http.h11_impl",
           "uvicorn.lifespan.on", "uvicorn.loops.asyncio"]


def run(env, sock, log_path, service_dir):
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    os.close(fd)
    sys.stdout = os.fdopen(1, "w", buffering=1)
    sys.stderr = os.fdopen(2, "w", buffering=1)
    os.environ.clear()
    os.environ.update(env)
    os.chdir(service_dir)
    sys.path.insert(0, service_dir)
    import uvicorn
    import main                                    # reads SERVICE_NAME, APP_VERSION, ... from the env above
    cfg = uvicorn.Config(main.app, log_level="info", access_log=False)
    uvicorn.Server(cfg).run(sockets=[sock])
