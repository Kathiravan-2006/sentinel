#!/usr/bin/env bash
# One-shot setup for a fresh Ubuntu 22.04/24.04 Google Cloud VM.
# Run from inside the project folder:  bash deploy/setup-vm.sh
set -e
echo ">>> Installing Docker, Python venv"
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl python3-venv python3-pip git
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
fi
sudo usermod -aG docker "$USER"

echo ">>> Python environment"
python3 -m venv .venv
.venv/bin/pip install -q -r sentinel-core/requirements.txt

echo ">>> Building and starting the demo services"
sudo docker compose up -d --build

echo ">>> Installing Sentinel as a service (auto-start, auto-restart)"
sed "s/USERNAME/$USER/g; s#/home/$USER/sentinel#$(pwd)#g" deploy/sentinel.service | sudo tee /etc/systemd/system/sentinel.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now sentinel
echo ">>> Done. Log out and back in once (docker group), then open http://<VM-EXTERNAL-IP>:9000"
