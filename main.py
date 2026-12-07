"""FeederWatch: distribution feeder monitoring and outage analytics API."""

from __future__ import annotations

import csv
import io
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, ValidationError, field_validator

import db
from detector import SPIKE_WINDOW, detect_faults, sla_target_for

CSV_COLUMNS = ("feeder_id", "timestamp", "voltage_v", "current_a", "power_factor")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="FeederWatch", version="1.0.0", lifespan=lifespan)


class TelemetryIn(BaseModel):
    feeder_id: str = Field(min_length=1, max_length=32)
    timestamp: datetime
    voltage_v: float = Field(ge=0, le=500, description="Phase voltage in volts")
    current_a: float = Field(ge=0, description="Line current in amps")
    power_factor: float = Field(ge=0, le=1)

    @field_validator("feeder_id")
    @classmethod
    def feeder_id_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("feeder_id must not be blank")
        return value


def ingest_reading(reading: TelemetryIn) -> list[dict]:
    """Store one reading, run the detector, and open incidents as needed."""
    with db.get_conn() as conn:
        history = db.recent_readings(conn, reading.feeder_id, SPIKE_WINDOW)
        faults = detect_faults(reading.model_dump(), history)
        db.insert_reading(
            conn,
            reading.feeder_id,
            reading.timestamp.isoformat(),
            reading.voltage_v,
            reading.current_a,
            reading.power_factor,
        )
        results = []
        for fault in faults:
            incident_id = db.create_incident_if_absent(
                conn,
                reading.feeder_id,
                fault["type"],
                fault["detail"],
                sla_target_for(fault["type"]),
            )
            results.append({**fault, "incident_id": incident_id})
        return results


@app.post("/telemetry")
def post_telemetry(reading: TelemetryIn):
    faults = ingest_reading(reading)
    return {"accepted": True, "feeder_id": reading.feeder_id, "faults": faults}


@app.post("/upload-csv")
async def upload_csv(file: UploadFile = File(...)):
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    headers = [h.strip() for h in (reader.fieldnames or [])]
    missing = [column for column in CSV_COLUMNS if column not in headers]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"CSV missing columns: {', '.join(missing)}",
        )

    accepted = 0
    faults_raised = 0
    rejected: list[dict] = []
    for line_no, row in enumerate(reader, start=2):
        if not any((value or "").strip() for value in row.values()):
            continue
        try:
            reading = TelemetryIn(
                **{column: (row.get(column) or "").strip() for column in CSV_COLUMNS}
            )
        except ValidationError as exc:
            error = exc.errors()[0]
            location = ".".join(str(part) for part in error["loc"]) or "row"
            rejected.append({"row": line_no, "error": f"{location}: {error['msg']}"})
            continue
        accepted += 1
        faults_raised += len(ingest_reading(reading))

    if accepted == 0 and rejected:
        raise HTTPException(
            status_code=400,
            detail={"message": "No valid rows", "rejected": rejected},
        )

    return {
        "rows_received": accepted + len(rejected),
        "accepted": accepted,
        "rejected": rejected,
        "faults_raised": faults_raised,
    }
