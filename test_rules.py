"""Tests for the four detection rules, SLA math, and incident lifecycle."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import db
import main
from detector import detect_faults, resolution_minutes, sla_met


def reading(voltage=230.0, current=80.0, pf=0.95):
    return {"voltage_v": voltage, "current_a": current, "power_factor": pf}


def history(*currents):
    return [{"voltage_v": 230.0, "current_a": current, "power_factor": 0.95}
            for current in currents]


def fault_types(faults):
    return [fault["type"] for fault in faults]


def test_voltage_sag_and_swell():
    assert fault_types(detect_faults(reading(voltage=200.0), [])) == ["VOLTAGE_SAG"]
    assert fault_types(detect_faults(reading(voltage=260.0), [])) == ["VOLTAGE_SWELL"]


def test_overload_requires_three_consecutive_readings():
    sustained = detect_faults(reading(current=220.0), history(220.0, 220.0))
    assert "OVERLOAD" in fault_types(sustained)

    interrupted = detect_faults(reading(current=220.0), history(220.0, 80.0))
    assert "OVERLOAD" not in fault_types(interrupted)

    first_high = detect_faults(reading(current=220.0), history(80.0, 80.0))
    assert "OVERLOAD" not in fault_types(first_high)


def test_load_spike_uses_last_fifteen_readings():
    stable = history(*(78 + (i % 5) for i in range(15)))

    spike = detect_faults(reading(current=150.0), stable)
    assert "LOAD_SPIKE" in fault_types(spike)

    normal = detect_faults(reading(current=82.0), stable)
    assert "LOAD_SPIKE" not in fault_types(normal)

    # Too little history to estimate a baseline: no spike alarm.
    warmup = detect_faults(reading(current=150.0), history(80.0, 81.0))
    assert "LOAD_SPIKE" not in fault_types(warmup)


def test_outage_requires_zero_current():
    outage = detect_faults(reading(voltage=5.0, current=0.0), [])
    assert fault_types(outage) == ["OUTAGE"]

    not_outage = detect_faults(reading(voltage=5.0, current=5.0), [])
    assert "OUTAGE" not in fault_types(not_outage)


def test_normal_reading_has_no_faults():
    assert detect_faults(reading(), history(80.0, 82.0, 79.0)) == []


def test_resolution_time_and_sla():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert resolution_minutes(start, start + timedelta(minutes=25)) == 25.0
    assert resolution_minutes(start, start - timedelta(minutes=5)) == 0.0
    assert sla_met(30.0, 30) is True
    assert sla_met(30.1, 30) is False


def test_incident_dedupe_and_resolve(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))

    with TestClient(main.app) as client:
        payload = {
            "feeder_id": "F99",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "voltage_v": 230.0,
            "current_a": 240.0,
            "power_factor": 0.95,
        }
        responses = [client.post("/telemetry", json=payload) for _ in range(4)]
        assert all(response.status_code == 200 for response in responses)

        # The overload is raised on the third reading; the fourth is deduped.
        assert responses[2].json()["faults"][0]["type"] == "OVERLOAD"
        assert responses[2].json()["faults"][0]["incident_id"] is not None
        assert responses[3].json()["faults"][0]["incident_id"] is None
        assert client.get("/summary").json()["open_faults"] == 1

        open_incident = client.get("/summary").json()["open_incidents"][0]
        resolved = client.post(f"/incidents/{open_incident['id']}/resolve")

        assert resolved.status_code == 200
        body = resolved.json()
        assert body["status"] == "RESOLVED"
        assert body["resolution_time_mins"] >= 0
        assert body["sla_target_mins"] == 120
        assert body["sla_met"] is True

        summary = client.get("/summary").json()
        assert summary["open_faults"] == 0
        assert summary["sla_compliance_pct"] == 100.0

        assert client.post(f"/incidents/{open_incident['id']}/resolve").status_code == 409
