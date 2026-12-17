import os
import psycopg

url = os.environ.get("DATABASE_URL")
if not url:
    raise SystemExit("DATABASE_URL not set")

with psycopg.connect(url) as conn:
    tables = [r[0] for r in conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname='public'"
    ).fetchall()]
    print("Tables:", tables)

    rows = conn.execute(
        "SELECT id, pod_name, root_cause, recommended_action, status "
        "FROM incidents ORDER BY id DESC LIMIT 5"
    ).fetchall()
    print(f"\nIncidents ({len(rows)}):")
    for r in rows:
        print(" ", r)