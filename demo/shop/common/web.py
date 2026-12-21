"""FastAPI glue shared by the Python services: request logging, trace ids, 500s."""

import logging
import os
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from common import logship


def create_app(service: str) -> tuple[FastAPI, logging.Logger]:
    log = logship.setup(service, os.getenv("INGEST_URL"), os.getenv("LOG_FILE"))
    app = FastAPI(title=service)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        logship.trace_id.set(request.headers.get("x-trace-id") or uuid.uuid4().hex)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse({"error": "internal error"}, status_code=500)
        if request.url.path != "/healthz":
            log.info("%s %s %d in %dms", request.method, request.url.path, response.status_code,
                     (time.perf_counter() - start) * 1000)
        return response

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app, log


def trace_headers() -> dict[str, str]:
    tid = logship.trace_id.get()
    return {"X-Trace-Id": tid} if tid else {}
