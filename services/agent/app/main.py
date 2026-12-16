"""KubeSage Agent — FastAPI webhook receiver."""
import logging

from fastapi import FastAPI
from pydantic import BaseModel

from . import ai, config, investigator

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("agent")

app = FastAPI(title="KubeSage Agent")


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
    """Alertmanager calls this. Each alert runs a full investigation."""
    results = []
    for alert in payload.alerts:
        pod = alert.labels.get("pod")
        if not pod:
            logger.warning("Alert missing 'pod' label; skipping: %s", alert.labels)
            continue

        logger.info(
            "Investigating alert=%s pod=%s",
            alert.labels.get("alertname"),
            pod,
        )

        try:
            evidence = investigator.collect_evidence(config.APP_NAMESPACE, pod)
            report = ai.analyze_incident(evidence)
            results.append({
                "alert": alert.labels.get("alertname"),
                "pod": pod,
                "report": report.model_dump(),
            })
        except Exception as e:
            logger.exception("Investigation failed for pod %s", pod)
            results.append({"pod": pod, "error": str(e)})

    return {"investigated": len(results), "results": results}