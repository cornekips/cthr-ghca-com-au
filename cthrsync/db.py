import json
import psycopg2
from psycopg2.extras import execute_values
from . import config, secrets


def connect():
    c = secrets.get_json(config.SECRET_DB)
    return psycopg2.connect(host=c["host"], port=c.get("port", 5432), dbname=c["dbname"],
                            user=c["user"], password=c["password"],
                            sslmode="verify-full", sslrootcert=config.CA_BUNDLE, connect_timeout=15)


def upsert(cur, table, rows):
    """rows: (id, parent_id, payload dict). Writes only changed rows' payload; always marks last_seen_at."""
    if not rows:
        return
    execute_values(cur, f"""
        INSERT INTO hr.{table} (id, parent_id, raw_payload, synced_at, last_seen_at)
        VALUES %s
        ON CONFLICT (id) DO UPDATE SET
          raw_payload = EXCLUDED.raw_payload,
          synced_at   = CASE WHEN hr.{table}.raw_payload IS DISTINCT FROM EXCLUDED.raw_payload
                             THEN now() ELSE hr.{table}.synced_at END,
          last_seen_at = now(), deleted_at = NULL
        """, list({i: (i, p, json.dumps(d)) for i, p, d in rows}.values()),
        template="(%s, %s, %s::jsonb, now(), now())")


def known_versions(cur, table):
    # Records whose detail was 403 last time return NULL, so they are retried on every run.
    cur.execute(f"""SELECT id, CASE WHEN raw_payload ? '_detail_forbidden' THEN NULL
                                    ELSE raw_payload->>'dateUpdatedUTC' END
                    FROM hr.{table} WHERE deleted_at IS NULL""")
    return dict(cur.fetchall())


def touch(cur, table, ids):
    """Row unchanged at source: just record that it was seen this run."""
    if ids:
        cur.execute(f"UPDATE hr.{table} SET last_seen_at = now(), deleted_at = NULL WHERE id = ANY(%s)", (list(ids),))
