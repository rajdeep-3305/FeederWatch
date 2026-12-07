"""Electrical fault detection rules for distribution feeder telemetry."""

from __future__ import annotations

import statistics
from datetime import datetime

NOMINAL_VOLTAGE_V = 230.0
SAG_THRESHOLD_V = 0.90 * NOMINAL_VOLTAGE_V   # 207 V
SWELL_THRESHOLD_V = 1.10 * NOMINAL_VOLTAGE_V  # 253 V
OUTAGE_VOLTAGE_V = 50.0

DEFAULT_RATED_CURRENT_A = 200.0
OVERLOAD_CONSECUTIVE = 3
SPIKE_WINDOW = 15
SPIKE_MIN_SAMPLES = SPIKE_WINDOW
SPIKE_SIGMA = 3.0

SLA_TARGET_MINS = {
    "OUTAGE": 30,
    "VOLTAGE_SAG": 120,
    "VOLTAGE_SWELL": 120,
    "OVERLOAD": 120,
    "LOAD_SPIKE": 120,
}


def sla_target_for(fault_type: str) -> int:
    return SLA_TARGET_MINS.get(fault_type, 120)


def detect_faults(
    reading: dict,
    history: list[dict],
    rated_current_a: float = DEFAULT_RATED_CURRENT_A,
) -> list[dict]:
    """Apply the four detection rules to one reading.

    ``history`` holds the previous readings for the feeder, oldest first.
    """
    voltage = float(reading["voltage_v"])
    current = float(reading["current_a"])
    faults: list[dict] = []

    # Rule 4 first: an outage also trips the voltage-sag threshold, so report
    # only the more severe event.
    if voltage < OUTAGE_VOLTAGE_V and current == 0:
        return [{"type": "OUTAGE", "detail": f"Voltage {voltage:.1f} V with zero current"}]

    # Rule 1: voltage sag / swell.
    if voltage < SAG_THRESHOLD_V:
        faults.append({
            "type": "VOLTAGE_SAG",
            "detail": f"Voltage {voltage:.1f} V below {SAG_THRESHOLD_V:.0f} V limit",
        })
    elif voltage > SWELL_THRESHOLD_V:
        faults.append({
            "type": "VOLTAGE_SWELL",
            "detail": f"Voltage {voltage:.1f} V above {SWELL_THRESHOLD_V:.0f} V limit",
        })

    # Rule 2: overload, sustained for three consecutive readings.
    previous = history[-(OVERLOAD_CONSECUTIVE - 1):]
    if (
        current > rated_current_a
        and len(previous) == OVERLOAD_CONSECUTIVE - 1
        and all(float(r["current_a"]) > rated_current_a for r in previous)
    ):
        faults.append({
            "type": "OVERLOAD",
            "detail": (
                f"Current {current:.1f} A above {rated_current_a:.0f} A rating "
                f"for {OVERLOAD_CONSECUTIVE} consecutive readings"
            ),
        })

    # Rule 3: sudden load spike versus mean + 3 sigma of the last 15 readings.
    window = [float(r["current_a"]) for r in history[-SPIKE_WINDOW:]]
    if len(window) >= SPIKE_MIN_SAMPLES:
        mean = statistics.fmean(window)
        std_dev = statistics.pstdev(window)
        threshold = mean + SPIKE_SIGMA * std_dev
        if std_dev > 0 and current > threshold:
            faults.append({
                "type": "LOAD_SPIKE",
                "detail": f"Current {current:.1f} A above spike threshold {threshold:.1f} A",
            })

    return faults


def resolution_minutes(started_at: datetime, resolved_at: datetime) -> float:
    """Minutes between incident start and resolution, clamped at zero."""
    return round(max(0.0, (resolved_at - started_at).total_seconds() / 60.0), 2)


def sla_met(resolution_mins: float, target_mins: float) -> bool:
    return resolution_mins <= target_mins
