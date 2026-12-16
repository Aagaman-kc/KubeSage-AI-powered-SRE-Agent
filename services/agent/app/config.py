"""Central config. Loads from .env via python-dotenv."""
import os
from dotenv import load_dotenv

load_dotenv()

# Kubernetes
APP_NAMESPACE = os.getenv("APP_NAMESPACE", "kubesage-app")

# Prometheus and Loki — reachable via port-forward during local dev
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
LOKI_URL = os.getenv("LOKI_URL", "http://localhost:3100")

# Gemini
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

# Ordered fallback list — if the primary model is congested (503) or
# retired (404), the agent falls through to the next one.
GEMINI_FALLBACK_MODELS = [
    GEMINI_MODEL,
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
]