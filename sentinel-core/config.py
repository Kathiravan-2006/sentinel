"""All Sentinel settings in one place."""
import os
from dotenv import load_dotenv

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
load_dotenv(os.path.join(ROOT, ".env"))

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
MEM_LIMIT_MB = 300
LAT_LIMIT_MS = 500
CPU_LIMIT = 85
ERROR_RATE_LIMIT = 0.2    # 20 % failed requests
MIN_JUMP = {"mem": 80, "lat": 200, "cpu": 50}
STRIKES_NEEDED = 2        # noise filter: problem must be seen twice in a row

# Synthetic users: requests per second sent to the frontend so latency and errors are real.
BASE_TRAFFIC_RPS = float(os.getenv("BASE_TRAFFIC_RPS", "2"))
SURGE_TRAFFIC_RPS = float(os.getenv("SURGE_TRAFFIC_RPS", "30"))

DB_PATH = os.getenv("SENTINEL_DB", os.path.join(os.path.dirname(__file__), "sentinel.db"))
DASHBOARD_DIST = os.path.join(ROOT, "dashboard", "dist")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
FALLBACK_MODELS = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]

# Knowledge base: trust a past fix without asking the AI when it worked this often.
KB_MIN_SEEN = 2
KB_MIN_SUCCESS = 0.8
