# FeederWatch

A lightweight distribution feeder monitoring and outage analytics tool for smart-meter
telemetry. It ingests feeder readings, applies four electrical fault rules, tracks open
incidents through resolution, and reports SLA performance on a single-page dashboard.

Stack: Python 3.11+, FastAPI, Pydantic, SQLite (standard library `sqlite3`), Chart.js.
No Pandas, no ML, no build step.

## Layout

```
.
├── main.py                  # FastAPI routes, ingestion, summary, CSV export
├── detector.py              # Four fault rules, SLA targets, resolution math
├── db.py                    # SQLite schema and queries
├── generate_sample_data.py  # Simulated day + live streaming demo
├── test_rules.py            # pytest: rules, SLA math, incident lifecycle
├── static/index.html        # Dashboard (vanilla JS + Chart.js)
├── requirements.txt
└── README.md
```

Generated at runtime: `feederwatch.db` and `sample_feeder_logs.csv`.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

uvicorn main:app --reload
```

Open <http://127.0.0.1:8000>. The API docs are at `/docs`.

## Demo data

Generate one simulated day for eight feeders (96 readings each, 15-minute interval)
with two voltage sags, one sustained overload, and one outage:

```bash
python generate_sample_data.py
```

Then upload `sample_feeder_logs.csv` from the dashboard, or via curl:

```bash
curl -F "file=@sample_feeder_logs.csv" http://127.0.0.1:8000/upload-csv
```

To watch the dashboard update live, stream the same day into the API. The generator
compresses 24 hours into about 20 seconds:

```bash
python generate_sample_data.py --stream
```

Injected events: F02 and F05 voltage sags, F07 overload (260 A against a 200 A
rating), F04 outage (0 V, 0 A). `--interval` controls batch pacing.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/telemetry` | Ingest one reading, return any faults raised |
| POST | `/upload-csv` | Ingest a CSV log, return accepted/rejected row counts |
| POST | `/incidents/{id}/resolve` | Mark incident resolved, compute resolution time and SLA |
| GET | `/summary` | Totals, open faults, average outage resolution, SLA %, feeder cards, open incidents |
| GET | `/readings?feeder_id=F01&limit=96` | Recent readings for the chart |
| GET | `/export` | Download the incident report as CSV |
| GET | `/` | Dashboard |

Example reading:

```bash
curl -X POST http://127.0.0.1:8000/telemetry \
  -H "Content-Type: application/json" \
  -d '{"feeder_id":"F01","timestamp":"2026-12-10T10:00:00Z","voltage_v":228.4,"current_a":92.1,"power_factor":0.96}'
```

CSV columns: `feeder_id, timestamp, voltage_v, current_a, power_factor`.

## Detection rules

`detector.py` applies these to every incoming reading (nominal voltage 230 V):

1. **Voltage sag / swell** — voltage below 207 V or above 253 V.
2. **Overload** — current above the feeder rating (default 200 A) for three
   consecutive readings.
3. **Load spike** — current above mean + 3 sigma of the feeder's previous 15
   readings (the full 15-reading window is required).
4. **Outage** — voltage below 50 V with zero current. Checked first, so an outage
   does not also raise a sag incident.

An incident opens only when no open incident of the same type exists for that
feeder. SLA targets are 30 minutes for outages and 120 minutes for warnings;
resolution time is measured from incident detection to the resolve call.

## Tests

```bash
pytest -q
```

Covers each detection rule, the consecutive-reading overload window, spike warm-up,
zero-current outage requirement, resolution time/SLA math, incident dedupe, and the
resolve endpoint.

## Notes

- Readings are validated on ingest: voltage 0–500 V, current ≥ 0 A, power factor
  0–1, non-blank feeder ID. Invalid CSV rows are skipped and reported.
- The 200 A feeder rating is the `DEFAULT_RATED_CURRENT_A` constant in
  `detector.py`; adjust it or pass a per-feeder value to `detect_faults`.
- Incident timestamps use the server clock, so incidents raised from a historical
  CSV upload can still be resolved against their SLA in a live demo.
- The database path can be overridden with the `FEEDERWATCH_DB` environment variable.
