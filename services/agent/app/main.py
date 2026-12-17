"""KubeSage Agent — FastAPI webhook receiver."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel

from . import ai, config, db, investigator

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("agent")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Run on startup and shutdown."""
    logger.info("Agent starting up — ensuring DB schema")
    db.ensure_schema()
    yield
    logger.info("Agent shutting down")


app = FastAPI(title="KubeSage Agent", lifespan=lifespan)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


class AlertmanagerAlert(BaseModel):
    status: str
    labels: dict[str, str]
    annotations: dict[str, str]
    startsAt: str


class AlertmanagerWebhook(BaseModel):
    receiver: str
    status: str
    alerts: list[AlertmanagerAlert]


@app.post("/webhook/alert")
def receive_alert(payload: AlertmanagerWebhook) -> dict:
    """Alertmanager calls this. Each firing alert runs a full investigation."""
    results = []
    for alert in payload.alerts:
        # Skip resolved notifications (we'll handle them on Day 5)
        if alert.status != "firing":
            logger.info("Skipping non-firing alert status=%s", alert.status)
            continue

        pod = alert.labels.get("pod")
        if not pod:
            logger.warning("Alert missing 'pod' label; skipping: %s", alert.labels)
            continue

        alert_name = alert.labels.get("alertname")
        logger.info("Investigating alert=%s pod=%s", alert_name, pod)

        try:
            evidence = investigator.collect_evidence(config.APP_NAMESPACE, pod)
            report = ai.analyze_incident(evidence)
            report_dict = report.model_dump()

            incident_id = db.insert_incident(
                alert_name=alert_name,
                pod_name=pod,
                namespace=config.APP_NAMESPACE,
                evidence=evidence,
                report=report_dict,
            )

            results.append({
                "incident_id": incident_id,
                "alert": alert_name,
                "pod": pod,
                "report": report_dict,
            })
        except Exception as e:
            logger.exception("Investigation failed for pod %s", pod)
            results.append({"pod": pod, "error": str(e)})

    return {"investigated": len(results), "results": results}