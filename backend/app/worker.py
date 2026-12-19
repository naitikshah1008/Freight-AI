"""Background worker: claims jobs from the Postgres queue and runs them.

Run: python -m app.worker   (docker compose runs it as the `worker` service)

Run as many copies as you like; FOR UPDATE SKIP LOCKED keeps them from taking the same job.
"""

import logging
import signal
import threading
from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from app import pipeline, queue, sending
from app.config import settings
from app.db import SessionLocal
from app.queue import ClaimedJob
from app.tenancy import set_tenant

log = logging.getLogger("freight.worker")

Handler = Callable[[Session, ClaimedJob], None]
HANDLERS: dict[str, Handler] = {
    "process_email": pipeline.process_email,
    "send_reply": sending.send_reply,
}


def _tenant_session(factory: sessionmaker, job: ClaimedJob) -> Session:
    session = factory()
    set_tenant(session, job.tenant_id)
    return session


def run_once(factory: sessionmaker = SessionLocal) -> bool:
    """Claim and run one job. Returns False if there was nothing to do."""
    with factory() as session:
        job = queue.claim(session)
    if job is None:
        return False

    log.info("job %s (%s) attempt %s/%s", job.id, job.kind, job.attempts, job.max_attempts)
    try:
        if job.attempts > job.max_attempts:
            # Reclaimed after its lease expired too many times, e.g. it keeps crashing the worker.
            raise RuntimeError("exceeded max attempts (worker crashed or timed out)")
        handler = HANDLERS[job.kind]
        # The job's tenant, not the queue's: from here on RLS limits us to that tenant's rows.
        with _tenant_session(factory, job) as session:
            handler(session, job)
            queue.complete(session, job.id)
            session.commit()  # handler's final writes and "job done" commit atomically
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        with factory() as session:
            will_retry = queue.fail(session, job, error)
        if will_retry:
            log.warning("job %s failed, will retry: %s", job.id, error)
        else:
            log.error("job %s failed permanently: %s", job.id, error)
            with _tenant_session(factory, job) as session:
                pipeline.mark_failed(session, job, error)
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop = threading.Event()
    # Finish the current job, then exit, when Docker (SIGTERM) or Ctrl+C (SIGINT) asks us to stop.
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    log.info("worker started")
    while not stop.is_set():
        try:
            worked = run_once()
        except Exception:
            # e.g. the database is briefly unreachable: log it, back off, keep going.
            log.exception("worker loop error")
            worked = False
        if not worked:
            stop.wait(settings.worker_poll_seconds)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
