import asyncio
import logging
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from pydantic import BaseModel

# Load .env when running locally. In Docker/Kubernetes, no .env exists,
# so this silently does nothing and env vars are read directly.
load_dotenv()

# logging
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("payment-service")


# ---- Memory leak settings --------------------------------------------------
# Every second we allocate a new 32 MB block and never free it.
# With a 256 Mi container limit, we hit OOM in ~6-8 seconds.
CHUNK_MB = 32
INTERVAL_SECONDS = 1

_leaked_chunks: list[bytearray] = []

async def memory_leak_loop() -> None:
    """Background task that eats memory forever. Only started if flag is on."""
    logger.warning("MEMORY_LEAK mode ENABLED")
    while True:
        chunk = bytearray(CHUNK_MB * 1024 * 1024)
        _leaked_chunks.append(chunk)
        logger.warning(
            "MEMORY_LEAK chunks=%d total_mb=%d",
            len(_leaked_chunks),
            len(_leaked_chunks) * CHUNK_MB,
        )
        await asyncio.sleep(INTERVAL_SECONDS)

# ---- FastAPI app -----------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs on startup and shutdown."""
    if os.getenv("ENABLE_MEMORY_LEAK", "false").lower() == "true":
        asyncio.create_task(memory_leak_loop())
    yield

app = FastAPI(title="KubeSage Payment Service", lifespan=lifespan)

class PaymentRequest(BaseModel):
    amount: float
    currency: str = "NPR"

@app.get("/health")
def health():
    """Kubernetes probes hit this."""
    return {"status": "ok"}


@app.post("/pay")
def pay(req: PaymentRequest):
    """Pretend to process a payment."""
    logger.info("Payment processed amount=%s currency=%s", req.amount, req.currency)
    return {"status": "success", "amount": req.amount, "currency": req.currency}


@app.get("/leak-status")
def leak_status():
    """For debugging — shows how much memory the leak has eaten."""
    return {
        "leak_enabled": os.getenv("ENABLE_MEMORY_LEAK", "false").lower() == "true",
        "leaked_chunks": len(_leaked_chunks),
        "leaked_mb": len(_leaked_chunks) * CHUNK_MB,
        "database_url_configured": bool(os.getenv("DATABASE_URL")),
    }