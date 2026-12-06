"""FeederWatch: distribution feeder monitoring and outage analytics API."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

import db


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="FeederWatch", version="1.0.0", lifespan=lifespan)
