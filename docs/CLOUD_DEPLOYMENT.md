# Cloud deployment: Google Cloud VM (about 20 minutes)

We deploy the **whole system** (demo services + Sentinel + dashboard) on one Google Compute Engine VM.
This meets requirement 5.2 and lets judges open the live dashboard from their phone.

**Why one e2-medium VM?** 2 vCPU / 4 GB RAM is enough for 3-5 small containers + Sentinel. It costs roughly
$25/month on demand (pennies for a hackathon day; check the Google Cloud pricing calculator). New Google Cloud accounts
usually get free trial credit. Stop the VM after the event so it stops billing.

## 1. Create the VM (Google Cloud Console, in your browser)

1. Go to https://console.cloud.google.com and create or select a project (you may need to enable billing / the free trial).
2. Menu → **Compute Engine** → **VM instances** → **Create instance** (enable the API if asked).
3. Name `sentinel`, Region `asia-south1` (Mumbai) or the closest to you, Machine type **e2-medium**.
4. Boot disk → **Change** → **Ubuntu 24.04 LTS** (x86/64), size 20 GB → Select.
5. Firewall: tick **Allow HTTP traffic**.
6. **Create**. Copy the **External IP** when it appears.

## 2. Open port 9000

Console → **VPC network** → **Firewall** → **Create firewall rule**:

- Name `allow-sentinel`, Targets **All instances in the network**
- Source IPv4 ranges `0.0.0.0/0` (or, safer, only your own IP — search "what is my ip" and use `x.x.x.x/32`)
- Protocols and ports → TCP `9000` → **Create**

(Or in Cloud Shell: `gcloud compute firewall-rules create allow-sentinel --allow=tcp:9000 --source-ranges=0.0.0.0/0`)

> The demo buttons (crash, deploy, scale) have no login. Limit the source range to your IP, or delete the rule after judging.

## 3. Copy the project to the VM

Click **SSH** next to the VM in the console (a browser terminal opens). Then either:

**A. From GitHub (easiest):**
```bash
git clone https://github.com/<your-user>/sentinel.git
cd sentinel
```

**B. Upload the zip:** in the SSH window click **Upload file** (top right), choose `sentinel-v2.zip`, then:
```bash
sudo apt-get install -y unzip && unzip sentinel-v2.zip -d sentinel && cd sentinel
```

## 4. Add your Gemini key

```bash
cp .env.example .env
nano .env          # paste your GEMINI_API_KEY, then Ctrl+O, Enter, Ctrl+X
```

## 5. Install and start everything (one command)

```bash
bash deploy/setup-vm.sh
```

This installs Docker and Python, builds and starts the 3 services, and installs Sentinel as a **systemd service**
listening on `0.0.0.0:9000` that starts on boot and restarts itself if it crashes.

Then **close the SSH window and open it again** (so your user can use Docker without sudo), and check:

```bash
cd sentinel
docker compose ps
sudo systemctl status sentinel --no-pager
curl -s localhost:9000/api/status | head -c 300
```

## 6. Open the dashboard

`http://<EXTERNAL-IP>:9000` from any browser or phone.

## Useful commands on the VM

```bash
sudo journalctl -u sentinel -f          # live Sentinel logs (agents' timeline)
sudo systemctl restart sentinel         # restart Sentinel
docker compose logs -f orders           # service logs
docker compose --profile scale down     # stop everything including scaled replicas
rm sentinel-core/sentinel.db && sudo systemctl restart sentinel   # fresh demo history
```

## Show "handles operational failures" in the cloud (5.2)

1. Click **Crash payments** on the cloud dashboard → watch Sentinel heal it on the VM.
2. Kill Sentinel itself: `sudo pkill -f "uvicorn monitor:app"` → systemd restarts it in about 3 s → history is still there (SQLite).
3. Reboot the VM: `sudo reboot` → Sentinel starts by itself (systemd), sees the 3 services are down, and
   restarts them itself. (We deliberately do not use Docker's own `restart:` policy, so that Sentinel does the healing.)

## Reliability, scalability and cost notes (for the judges)

| Topic | Choice |
|---|---|
| Reliability | systemd auto-restart; SQLite persistence; Gemini fallback chain; rules fallback; parallel polling |
| Scalability | Orders scales horizontally (1-3 containers, DNS load balancing). For production: managed instance groups or GKE + HPA; Postgres/Cloud SQL instead of SQLite |
| Cost | One e2-medium (~$25/mo); Spot VM or e2-small for test environments; stop when idle. AI cost reduced by knowledge base, correlation and log filtering (see Cost panel) |
| Security | API key only in `.env`; firewall restricted to port 9000 (ideally your IP only); actions allow-listed |

## Optional: rebuild the dashboard on the VM

`dashboard/dist` is already built, so Node is not needed. If you change the React code:
```bash
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt-get install -y nodejs
cd dashboard && npm install && npm run build && sudo systemctl restart sentinel
```
