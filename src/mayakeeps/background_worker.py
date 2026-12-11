"""Lightweight background worker that drains CiteMem extraction, profiles, and embeddings."""
from __future__ import annotations

import sys
import threading
from typing import Optional

from . import chatgpt, citemem_store


class Worker(threading.Thread):
    def __init__(
        self,
        interval_start: float = 3.0,
        interval_max: float = 30.0,
        backoff: float = 1.5,
    ):
        super().__init__(daemon=True, name="mayakeeps-citemem-worker")
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self.interval_start = interval_start
        self.interval_max = interval_max
        self.backoff = backoff
        self.interval = interval_start
        self._last_err: Optional[str] = None

    def nudge(self) -> None:
        self.interval = self.interval_start
        self._wake.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            self._wake.clear()
            self._wake.wait(timeout=self.interval)
            if self._stop_event.is_set():
                break
            worked = False
            try:
                if not chatgpt.settings().get("configured"):
                    self.interval = min(self.interval * self.backoff, self.interval_max)
                    continue
                result = citemem_store.process_pending_once()
                worked = bool(
                    result["processed_sources"]
                    or result["profiles_refreshed"]
                    or result["embeddings_indexed"]
                )
                if self._last_err is not None:
                    print("(citemem worker: resumed)", file=sys.stderr)
                    self._last_err = None
            except Exception as exc:
                msg = f"{type(exc).__name__}: {str(exc)[:180]}"
                if msg != self._last_err:
                    print(f"(citemem worker: deferred — {msg})", file=sys.stderr)
                    self._last_err = msg
            if worked:
                self.interval = self.interval_start
            else:
                self.interval = min(self.interval * self.backoff, self.interval_max)


_worker: Optional[Worker] = None


def start() -> Worker:
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = Worker()
        _worker.start()
    return _worker


def nudge() -> None:
    if _worker is not None:
        _worker.nudge()


def stop(join_timeout: float = 5.0) -> None:
    global _worker
    if _worker is not None:
        _worker.stop()
        _worker.join(timeout=join_timeout)
        _worker = None
