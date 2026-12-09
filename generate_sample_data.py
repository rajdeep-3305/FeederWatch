#!/usr/bin/env python3
"""Write sample_feeder_logs.csv or stream a simulated feeder day to the API."""

import argparse
import csv
import json
import math
import random
import time
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

FEEDERS = [f"F{i:02d}" for i in range(1, 9)]
STEPS = 96
START = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
SAGS = {("F02", s) for s in (42, 43, 44)} | {("F05", s) for s in (57, 58)}


def build_rows():
    """One day at 15-minute resolution, with sags, an overload, and an outage."""
    rng = random.Random(42)
    base = {feeder: rng.uniform(40, 120) for feeder in FEEDERS}
    rows = []
    for step in range(STEPS):
        timestamp = START + timedelta(minutes=step * 15)
        hour = timestamp.hour + timestamp.minute / 60
        load = 1.0 + 0.10 * math.sin((hour - 6) * 2 * math.pi / 24)
        for feeder in FEEDERS:
            current = base[feeder] * load + rng.uniform(-0.2, 0.2)
            voltage = rng.gauss(230, 2.2)
            pf = rng.uniform(0.92, 0.99)
            if (feeder, step) in SAGS:
                voltage = rng.uniform(196, 202)
            if feeder == "F07" and 70 <= step <= 75:
                current = 260 + rng.uniform(-3, 3)
            if feeder == "F04" and 30 <= step <= 33:
                voltage, current, pf = 0.0, 0.0, 0.0
            rows.append({
                "feeder_id": feeder,
                "timestamp": timestamp.isoformat(),
                "voltage_v": round(voltage, 2),
                "current_a": round(max(current, 0.0), 2),
                "power_factor": round(pf, 3),
            })
    return rows


def stream(rows, api, interval):
    for index in range(0, len(rows), len(FEEDERS)):
        for reading in rows[index:index + len(FEEDERS)]:
            request = Request(
                f"{api.rstrip('/')}/telemetry",
                data=json.dumps(reading).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urlopen(request, timeout=10) as response:
                    faults = json.load(response)["faults"]
            except OSError as exc:
                raise SystemExit(f"POST failed: {exc}. Is the API running on {api}?")
            for fault in faults:
                print(f"  {reading['feeder_id']} {reading['timestamp']}: {fault['type']}")
        step = index // len(FEEDERS)
        if step % 12 == 0:
            print(f"Streamed {step * 15 // 60:02d}:00 of simulated day")
        time.sleep(interval)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", action="store_true", help="POST readings to the API")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--interval", type=float, default=0.2)
    args = parser.parse_args()

    readings = build_rows()
    with open("sample_feeder_logs.csv", "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(readings[0]))
        writer.writeheader()
        writer.writerows(readings)
    print(f"Wrote {len(readings)} readings to sample_feeder_logs.csv")
    if args.stream:
        stream(readings, args.api, args.interval)
