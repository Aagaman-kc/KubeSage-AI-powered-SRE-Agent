"""Postgres persistence for incidents."""
import json
import logging
from typing import Optional

import psycopg

from . import config

logger = logging.getLogger(__name__)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS incidents (
    id                 SERIAL PRIMARY KEY,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    alert_name         TEXT,
    pod_name           TEXT NOT NULL,
    namespace          TEXT NOT NULL,
    root_cause         TEXT NOT NULL,
    confidence         TEXT NOT NULL,
    recommended_action TEXT NOT NULL,
    risk               TEXT NOT NULL,
    needs_approval     BOOLEAN NOT NULL,
    status             TEXT NOT NULL DEFAULT 'awaiting_approval',
    evidence_json      JSONB NOT NULL,
    report_json        JSONB NOT NULL
);
"""


def _enabled() -> bool:
    return bool(config.DATABASE_URL)


def ensure_schema() -> None:
    """Create the incidents table if it doesn't exist."""
    if not _enabled():
        logger.info("DATABASE_URL not set; skipping schema setup")
        return
    try:
        with psycopg.connect(config.DATABASE_URL, autocommit=True) as conn:
            conn.execute(SCHEMA_SQL)
        logger.info("Incidents schema ensured")
    except Exception:
        logger.exception("Failed to ensure incidents schema")


def insert_incident(
    alert_name: Optional[str],
    pod_name: str,
    namespace: str,
    evidence: dict,
    report: dict,
) -> Optional[int]:
    """Insert an incident. Returns its new ID, or None if DB is unreachable."""
    if not _enabled():
        logger.info("DATABASE_URL not set; skipping incident insert")
        return None

    sql = """
        INSERT INTO incidents
            (alert_name, pod_name, namespace, root_cause, confidence,
             recommended_action, risk, needs_approval, evidence_json, report_json)
        VALUES
            (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
        RETURNING id
    """
    try:
        with psycopg.connect(config.DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        alert_name,
                        pod_name,
                        namespace,
                        report["root_cause"],
                        report["confidence"],
                        report["recommended_remediation"]["action"],
                        report["risk"],
                        report["needs_approval"],
                        json.dumps(evidence),
                        json.dumps(report),
                    ),
                )
                incident_id = cur.fetchone()[0]
            conn.commit()
        logger.info("Incident #%d persisted for pod %s", incident_id, pod_name)
        return incident_id
    except Exception:
        logger.exception("Failed to persist incident")
        return None