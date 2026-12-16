"""Gemini-based incident reasoning. The ONLY place we call an LLM."""
import json
import logging
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from . import config

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Pydantic models — the structured output schema Gemini must follow
# ---------------------------------------------------------------------------
class Remediation(BaseModel):
    action: Literal[
        "restart_deployment",
        "rollback_deployment",
        "scale_replicas",
        "no_action",
    ]
    target: str
    reason: str


class IncidentReport(BaseModel):
    root_cause: str = Field(
        description="One or two sentences explaining what most likely caused the incident."
    )
    evidence: list[str] = Field(
        description=(
            "Bullet list of cited evidence. Each item must point to a specific "
            "piece of data from the input bundle."
        )
    )
    confidence: Literal["low", "medium", "high"]
    recommended_remediation: Remediation
    risk: Literal["low", "medium", "high"]
    needs_approval: bool


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """You are an SRE expert diagnosing a Kubernetes incident.

You will receive a JSON evidence bundle containing:
- pod status, container termination details, env vars
- Kubernetes events
- Prometheus metrics (memory series, restart count)
- Loki logs

CRITICAL RULES:
1. Only cite evidence that is ACTUALLY in the bundle. Never invent data.
2. If evidence is insufficient for a confident diagnosis, set confidence="low".
3. Recommend a remediation only if the evidence clearly supports it.
4. action must be one of: restart_deployment, rollback_deployment, scale_replicas, no_action.
5. Return strictly valid JSON matching the schema."""


# ---------------------------------------------------------------------------
# Gemini client (created once; reused across calls)
# ---------------------------------------------------------------------------
def _build_client() -> genai.Client:
    if not config.GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY is not set in .env")

    return genai.Client(
        api_key=config.GEMINI_API_KEY,
        http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(
                attempts=4,
                initial_delay=2.0,
                max_delay=30.0,
                http_status_codes=[408, 429, 500, 502, 503, 504],
            )
        ),
    )


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def analyze_incident(evidence: dict) -> IncidentReport:
    """
    Send evidence to Gemini and return a structured IncidentReport.

    Tries config.GEMINI_MODEL first; falls through to fallback models if the
    primary is congested (503) or retired (404).
    """
    client = _build_client()

    prompt = (
        f"{SYSTEM_PROMPT}\n\n"
        f"EVIDENCE BUNDLE:\n```json\n"
        f"{json.dumps(evidence, indent=2, default=str)}\n"
        f"```\n\nProduce the incident report."
    )

    # response_json_schema (not response_schema) — this bypasses the SDK's
    # internal Pydantic->Schema conversion that rejects $defs/$ref for
    # nested models like Remediation.
    json_schema = IncidentReport.model_json_schema()

    last_error: Exception | None = None
    for model_name in config.GEMINI_FALLBACK_MODELS:
        try:
            logger.info("Calling Gemini model=%s", model_name)
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_json_schema=json_schema,
                    temperature=0.2,
                ),
            )
            return IncidentReport.model_validate_json(response.text)

        except Exception as e:
            last_error = e
            err_type = type(e).__name__
            logger.warning("Model %s failed (%s): %s", model_name, err_type, e)
            continue

    # All models failed
    assert last_error is not None
    raise RuntimeError(
        f"All Gemini models failed. Last error: {last_error}"
    ) from last_error