"""Log ingestion API: validates log events and publishes them to Kafka (logs.raw)."""

import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Literal

from aiokafka import AIOKafkaProducer
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

TOPIC = os.getenv("RAW_TOPIC", "logs.raw")
BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "localhost:19092")
MAX_BATCH = 1000


class LogEvent(BaseModel):
    service: str = Field(min_length=1, max_length=128)
    level: Literal["DEBUG", "INFO", "WARN", "WARNING", "ERROR", "CRITICAL", "FATAL"]
    message: str = Field(min_length=1, max_length=64_000)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    trace_id: str | None = None
    attrs: dict[str, Any] = Field(default_factory=dict)


class LogBatch(BaseModel):
    events: list[LogEvent] = Field(min_length=1, max_length=MAX_BATCH)


class Publisher:
    """Thin wrapper so tests can swap in a fake."""

    def __init__(self) -> None:
        self._producer: AIOKafkaProducer | None = None

    async def start(self) -> None:
        self._producer = AIOKafkaProducer(
            bootstrap_servers=BOOTSTRAP,
            linger_ms=5,
            compression_type="gzip",
            acks="all",
        )
        await self._producer.start()

    async def stop(self) -> None:
        if self._producer:
            await self._producer.stop()

    async def publish(self, events: list[LogEvent]) -> None:
        if not self._producer:
            raise RuntimeError("producer not started")
        futures = [
            await self._producer.send(
                TOPIC,
                key=e.service.encode(),
                value=json.dumps(e.model_dump(mode="json")).encode(),
            )
            for e in events
        ]
        for f in futures:
            await f


publisher = Publisher()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await publisher.start()
    yield
    await publisher.stop()


app = FastAPI(title="rootfix-ingest", lifespan=lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/logs", status_code=202)
async def ingest(batch: LogBatch) -> dict[str, int]:
    try:
        await publisher.publish(batch.events)
    except Exception as exc:  # broker unavailable etc.
        raise HTTPException(status_code=503, detail=f"publish failed: {exc}") from exc
    return {"accepted": len(batch.events)}
