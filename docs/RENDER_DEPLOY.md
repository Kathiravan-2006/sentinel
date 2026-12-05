# Sentinel on Render (always-on public link, free plan)

This gives you a link like `https://sentinel-xxxx.onrender.com/judge` that works without your
laptop, Docker Desktop or a Cloudflare tunnel. You can send it to judges in addition to the tunnel link.

## How cloud mode works

Render runs **one container** and has no Docker inside it, so `docker compose` is not available.
With `SENTINEL_MODE=cloud` (set in the `Dockerfile`), Sentinel does this instead:

| Local docker mode (unchanged)                     | Cloud mode (Render)                                                   |
|---------------------------------------------------|-----------------------------------------------------------------------|
| frontend / orders / payments = 3 containers       | frontend / orders / payments = 3 processes in the same container      |
| restart = `docker compose restart`                | restart = stop the process, start a fresh one                         |
| rollback = recreate orders with `ORDERS_VERSION`  | rollback = rolling restart of orders with `APP_VERSION=v1` (no downtime) |
| scale = `--scale orders-replica=2`                | scale = start 2 more orders processes (ports 8012, 8013)              |
| logs = `docker compose logs`                      | logs = each process's output (also shown in Render's **Logs** tab)    |
| Sentinel on port 9000                             | Sentinel on `$PORT` (Render sets it)                                  |

Everything is still real: a crash really kills the payments process, a memory leak really grows
memory until the process is OOM-killed, v2 really returns errors, and scaling really adds capacity.

Render free has only **0.1 CPU and 512 MB**, so cloud mode uses smaller numbers:
1 request/s normal traffic (surge: 3.5/s), each orders copy handles about 3 orders per second,
the memory leak grows 4 MB/s and the limit is 150 MB (OOM at 230 MB). Restarts use a pre-loaded
"fork server" (`sentinel-core/svcboot.py`), so a restart takes about 1-2 seconds even on 0.1 CPU.

Tested in a container limited to 0.1 CPU / 512 MB: all 5 Judge Mode scenarios recovered
(crash 6 s, memory leak 9 s, bad deploy + rollback 10 s, traffic surge + scale out 16 s,
repeat crash with the AI call skipped 7 s). Peak memory was about 210 MB.

## Good to know

- **Free plan sleeps** after 15 minutes with no visits. The next visit wakes it in about 1 minute
  (Render shows a loading page). Open your link 2 minutes before judging. An open `/judge` tab
  keeps it awake, because the page refreshes data every 1.5 seconds.
- **Data resets** when it sleeps or redeploys (incident history and knowledge base start empty).
  Scenario 5 "It learns" needs 2 earlier payments crashes, the same as on your laptop.
- The judge pages say "containers". On Render they are processes inside one container.
- Your Gemini key goes into Render's **Environment** settings, never into GitHub.

## Files

- `Dockerfile` (repo root): the Render image. Local docker compose does not use it.
- `render.yaml`: optional Render Blueprint with the same settings.
- `sentinel-core/procman.py`, `sentinel-core/svcboot.py`: cloud mode process manager.
- Small changes in `config.py`, `healer.py`, `ai.py`, `monitor.py`, `agents.py`, `demo-app/service/main.py`.
  All new settings are off unless `SENTINEL_MODE=cloud`, so local docker mode behaves as before.

## Optional: test the Render image on your laptop first

Needs Docker Desktop running. In PowerShell:

```powershell
cd C:\sentinel
docker build -t sentinel-cloud .
docker run --rm -p 10000:10000 --cpus 0.1 --memory 512m -e GEMINI_API_KEY=PASTE_YOUR_KEY sentinel-cloud
```

Open http://localhost:10000/judge . `--cpus 0.1 --memory 512m` makes it as small as Render free.
Press Ctrl+C to stop it.
