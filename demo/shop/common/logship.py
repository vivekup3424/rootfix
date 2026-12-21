"""Ship log records to the rootfix ingest API (logs.raw contract) and/or an NDJSON file.

Exceptions are shipped as the formatted traceback appended to the message, which
is what the logparser fingerprints.
"""

import contextvars
import json
import logging
import queue
import threading
import time
import traceback
import urllib.request
from datetime import datetime, timezone

trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("trace_id", default=None)


class ShipHandler(logging.Handler):
    def __init__(self, service: str, url: str | None = None, path: str | None = None,
                 batch: int = 200, interval: float = 0.5) -> None:
        super().__init__()
        self.service, self.url, self.batch, self.interval = service, url, batch, interval
        self.file = open(path, "a", buffering=1) if path else None
        self.file_lock = threading.Lock()
        self.q: queue.Queue = queue.Queue(maxsize=10_000)
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True) if url else None
        if self.thread:
            self.thread.start()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.exc_info:
                msg += "\n" + "".join(traceback.format_exception(*record.exc_info)).rstrip()
            ev = {
                "service": self.service,
                "level": record.levelname,
                "message": msg,
                "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                "trace_id": trace_id.get(),
                "attrs": {"logger": record.name},
            }
            if self.file:
                with self.file_lock:
                    self.file.write(json.dumps(ev) + "\n")
            if self.url:
                self.q.put_nowait(ev)
        except queue.Full:
            pass  # drop rather than block the request path
        except Exception:
            self.handleError(record)

    def _drain(self, wait: bool) -> list[dict]:
        """Up to `batch` events; with wait, gather for at most `interval` seconds."""
        out: list[dict] = []
        deadline = time.monotonic() + self.interval
        while len(out) < self.batch:
            try:
                if wait:
                    out.append(self.q.get(timeout=max(0.001, deadline - time.monotonic())))
                else:
                    out.append(self.q.get_nowait())
            except queue.Empty:
                break
        return out

    def _post(self, events: list[dict]) -> None:
        if not events:
            return
        req = urllib.request.Request(f"{self.url}/v1/logs", data=json.dumps({"events": events}).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=2).close()
        except Exception:
            pass  # ingest down: logs are best-effort

    def _run(self) -> None:
        # Each batch is posted before checking stopping, so nothing taken off
        # the queue is lost at shutdown.
        while not self.stopping.is_set():
            self._post(self._drain(wait=True))

    def flush(self) -> None:
        while self.url and not self.q.empty():
            self._post(self._drain(wait=False))

    def close(self) -> None:
        if self.thread:
            self.stopping.set()
            self.thread.join(timeout=5)
        self.flush()
        if self.file:
            self.file.close()
        super().close()


def setup(service: str, url: str | None, path: str | None) -> logging.Logger:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(ShipHandler(service, url=url or None, path=path or None))
    console = logging.StreamHandler()
    console.setLevel(logging.WARNING)
    root.addHandler(console)
    return logging.getLogger(service)
