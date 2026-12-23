"""Slow tasks, run one at a time in the background with progress that the interface can poll.

Jobs live in memory. Work that must survive a restart is saved by the tasks themselves.
"""

import logging
import threading
import uuid
from typing import Callable

from .errors import UserError

log = logging.getLogger(__name__)

ACTIVE = ("waiting", "running")
_KEEP = 50


class Stopped(Exception):
    pass


class Jobs:
    def __init__(self):
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._turn = threading.Lock()  # local models handle one slow task at a time

    def add(self, kind: str, **details) -> tuple[dict, bool]:
        """A new job and True, or the active job doing the same thing and False."""
        with self._lock:
            for job in self._jobs.values():
                if job["status"] in ACTIVE and job["kind"] == kind and details.items() <= job.items():
                    return dict(job), False
            finished = [id for id, job in self._jobs.items() if job["status"] not in ACTIVE]
            for id in finished[: max(0, len(finished) - _KEEP)]:
                del self._jobs[id]
            id = str(uuid.uuid4())
            state = {"status": "waiting", "stopping": False, "stage": "", "done": 0, "total": 0, "message": "", "result_id": ""}
            self._jobs[id] = {"id": id, "kind": kind, **details, **state}
            return dict(self._jobs[id]), True

    def run(self, id: str, work: Callable[[Callable], str]) -> None:
        """`work` gets a report function, which raises Stopped after the user stops the job."""

        def report(stage: str, done: int, total: int, **more) -> None:
            with self._lock:
                if self._jobs[id]["stopping"]:
                    raise Stopped
                self._jobs[id] |= {"status": "running", "stage": stage, "done": done, "total": total, **more}

        with self._turn:
            try:
                report("", 0, 0)
                self._update(id, status="done", result_id=work(report) or "")
            except Stopped:
                self._update(id, status="stopped")
            except UserError as error:
                self._update(id, status="failed", message=str(error))
            except Exception:
                log.exception("Job %s failed", id)
                self._update(id, status="failed", message="The task failed. See the server log for details.")

    def stop(self, id: str) -> None:
        """A running job stops after its current model call, a waiting one at once."""
        with self._lock:
            job = self._jobs.get(id)
            if job and job["status"] in ACTIVE:
                job["stopping"] = True
                if job["status"] == "waiting":
                    job["status"] = "stopped"

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(job) for job in self._jobs.values()]

    def _update(self, id: str, **changes) -> None:
        with self._lock:
            self._jobs[id] |= changes
