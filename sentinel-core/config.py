"""All Sentinel settings in one place."""
import os
from dotenv import load_dotenv

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
load_dotenv(os.path.join(ROOT, ".env"))

# "docker" (default): demo services are docker compose containers (your laptop / VM).
# "cloud": one container (Render). The demo services run as processes inside it (procman.py).
MODE = os.getenv("SENTINEL_MODE", "docker").strip().lower()
CLOUD = MODE == "cloud"

# Where each service answers. On a cloud VM this is still localhost (same machine).
SERVICE_HOST = os.getenv("SERVICE_HOST", "localhost")
SERVICES = {
    "frontend": f"http://{SERVICE_HOST}:8001",
    "orders":   f"http://{SERVICE_HOST}:8002",
    "payments": f"http://{SERVICE_HOST}:8003",
}

# Who calls whom. frontend depends on orders, orders depends on payments.
DEPENDS_ON = {"frontend": ["orders"], "orders": ["payments"], "payments": []}

# Business impact (0-30) used for incident prioritisation.
BUSINESS_IMPACT = {"payments": 30, "orders": 25, "frontend": 20}

# Services that Sentinel is allowed to scale out, and the compose service used for extra copies.
SCALABLE = {"orders": "orders-replica"}
MAX_REPLICAS = 3          # safety limit for scale-out (extra containers)

# Services that are deployed with versions (bad-deploy demo)
VERSIONED = {"orders": "ORDERS_VERSION"}

POLL_SECONDS = 3
AUTO_CONFIDENCE = int(os.getenv("AUTO_CONFIDENCE", "80"))   # AI must be this sure to act without a human
# Cloud mode has 512 MB for everything, so the memory demo uses a smaller leak and limit.
MEM_LIMIT_MB = int(os.getenv("MEM_LIMIT_MB", "150" if CLOUD else "300"))
LAT_LIMIT_MS = int(os.getenv("LAT_LIMIT_MS", "1500" if CLOUD else "500"))
CPU_LIMIT = 85
ERROR_RATE_LIMIT = 0.2    # 20 % failed requests
MIN_JUMP = {"mem": 80, "lat": 500 if CLOUD else 200, "cpu": 50}   # cloud: latency is noisier on 0.1 CPU
STRIKES_NEEDED = 2        # noise filter: problem must be seen twice in a row

# Synthetic users: requests per second sent to the frontend so latency and errors are real.
# Cloud mode (0.1 CPU on Render free) sends less traffic; each orders copy has a fixed capacity instead.
BASE_TRAFFIC_RPS = float(os.getenv("BASE_TRAFFIC_RPS", "1" if CLOUD else "2"))
SURGE_TRAFFIC_RPS = float(os.getenv("SURGE_TRAFFIC_RPS", "3.5" if CLOUD else "30"))
POLL_TIMEOUT_S = float(os.getenv("POLL_TIMEOUT_S", "5" if CLOUD else "2.5"))

DB_PATH = os.getenv("SENTINEL_DB", os.path.join(os.path.dirname(__file__), "sentinel.db"))
DASHBOARD_DIST = os.path.join(ROOT, "dashboard", "dist")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
# gemini-2.5-* returns 404 "no longer available to new users", so the fallback is 3.5 flash-lite
FALLBACK_MODELS = [m.strip() for m in os.getenv("GEMINI_FALLBACKS", "gemini-3.5-flash-lite").split(",") if m.strip()]

# Optional second AI: "Sentinel-RCA" model served by Adaption Labs (or any OpenAI-compatible endpoint,
# e.g. your AutoScientist fine-tuned checkpoint served with vLLM/Ollama). Off unless SENTINEL_RCA_MODEL is set.
ADAPTION_API_KEY = os.getenv("ADAPTION_API_KEY")
RCA_MODEL = os.getenv("SENTINEL_RCA_MODEL", "").strip()
RCA_URL = os.getenv("SENTINEL_RCA_URL", "https://api.prod.adaptionlabs.ai/api/v1/chat/completions")
RCA_KEY = os.getenv("SENTINEL_RCA_KEY") or ADAPTION_API_KEY
# Which AI to try first. "gemini,rca" = Gemini then Sentinel-RCA then rules. "rca,gemini" = Adaption model first.
AI_ORDER = [x.strip() for x in os.getenv("AI_ORDER", "gemini,rca").split(",") if x.strip()]

# Knowledge base: trust a past fix without asking the AI when it worked this often.
KB_MIN_SEEN = 2
KB_MIN_SUCCESS = 0.8
