"""SQLite persistence for readings and incidents."""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

DB_PATH = os.environ.get(
    "FEEDERWATCH_DB",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "feederwatch.db"),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feeder_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    voltage_v REAL NOT NULL,
    current_a REAL NOT NULL,
    power_factor REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_readings_feeder ON readings(feeder_id, id);

CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feeder_id TEXT NOT NULL,
    fault_type TEXT NOT NULL,
    detail TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN',
    started_at TEXT NOT NULL,
    resolved_at TEXT,
    resolution_time_mins REAL,
    sla_target_mins INTEGER NOT NULL,
    sla_met INTEGER
);
CREATE INDEX IF NOT EXISTS idx_incidents_open
    ON incidents(feeder_id, fault_type, status);
"""


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)


def insert_reading(conn, feeder_id, timestamp, voltage_v, current_a, power_factor) -> int:
    cur = conn.execute(
        "INSERT INTO readings (feeder_id, timestamp, voltage_v, current_a, power_factor) "
        "VALUES (?, ?, ?, ?, ?)",
        (feeder_id, timestamp, voltage_v, current_a, power_factor),
    )
    return cur.lastrowid


def recent_readings(conn, feeder_id: str, limit: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM ("
        "  SELECT * FROM readings WHERE feeder_id = ? ORDER BY id DESC LIMIT ?"
        ") AS recent ORDER BY id",
        (feeder_id, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def latest_readings(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT r.* FROM readings r "
        "JOIN (SELECT feeder_id, MAX(id) AS max_id FROM readings GROUP BY feeder_id) m "
        "ON r.id = m.max_id ORDER BY r.feeder_id"
    ).fetchall()
    return [dict(row) for row in rows]


def get_incident(conn, incident_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    return dict(row) if row else None


def list_incidents(conn, status: str | None = None) -> list[dict]:
    if status:
        rows = conn.execute(
            "SELECT * FROM incidents WHERE status = ? ORDER BY id", (status,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM incidents ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def create_incident_if_absent(
    conn, feeder_id: str, fault_type: str, detail: str, sla_target_mins: int
) -> int | None:
    """Open a new incident unless one of the same type is already open."""
    existing = conn.execute(
        "SELECT id FROM incidents "
        "WHERE feeder_id = ? AND fault_type = ? AND status = 'OPEN'",
        (feeder_id, fault_type),
    ).fetchone()
    if existing:
        return None

    cur = conn.execute(
        "INSERT INTO incidents "
        "(feeder_id, fault_type, detail, status, started_at, sla_target_mins) "
        "VALUES (?, ?, ?, 'OPEN', ?, ?)",
        (
            feeder_id,
            fault_type,
            detail,
            datetime.now(timezone.utc).isoformat(),
            sla_target_mins,
        ),
    )
    return cur.lastrowid


def resolve_incident(
    conn, incident_id: int, resolved_at: str, resolution_mins: float, met: bool
):
    conn.execute(
        "UPDATE incidents SET status = 'RESOLVED', resolved_at = ?, "
        "resolution_time_mins = ?, sla_met = ? WHERE id = ?",
        (resolved_at, resolution_mins, int(met), incident_id),
    )


def summary(conn) -> dict:
    total_readings = conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]

    open_incidents = list_incidents(conn, "OPEN")
    fault_types_by_feeder: dict[str, list[str]] = {}
    for incident in open_incidents:
        fault_types_by_feeder.setdefault(incident["feeder_id"], []).append(
            incident["fault_type"]
        )

    feeders = []
    for row in latest_readings(conn):
        fault_types = fault_types_by_feeder.get(row["feeder_id"], [])
        if "OUTAGE" in fault_types:
            status = "OUTAGE"
        elif fault_types:
            status = "FAULT"
        else:
            status = "OK"
        feeders.append({
            "feeder_id": row["feeder_id"],
            "timestamp": row["timestamp"],
            "voltage_v": row["voltage_v"],
            "current_a": row["current_a"],
            "power_factor": row["power_factor"],
            "open_faults": len(fault_types),
            "open_fault_types": fault_types,
            "status": status,
        })

    avg_outage = conn.execute(
        "SELECT AVG(resolution_time_mins) FROM incidents "
        "WHERE status = 'RESOLVED' AND fault_type = 'OUTAGE'"
    ).fetchone()[0]

    resolved_count, sla_hits = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(sla_met), 0) FROM incidents "
        "WHERE status = 'RESOLVED'"
    ).fetchone()

    return {
        "total_readings": total_readings,
        "open_faults": len(open_incidents),
        "avg_outage_resolution_mins": (
            round(avg_outage, 2) if avg_outage is not None else None
        ),
        "sla_compliance_pct": (
            round(100.0 * sla_hits / resolved_count, 1) if resolved_count else None
        ),
        "resolved_incidents": resolved_count,
        "feeders": feeders,
        "open_incidents": open_incidents,
    }
