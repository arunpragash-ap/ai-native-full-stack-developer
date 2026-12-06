"""Worker process: outbox dispatcher, SQS consumer (thread pool) and sweeper.

Run: python -m app.workers.main
"""

import logging
import signal
import threading
from concurrent.futures import ThreadPoolExecutor

from app.core.aws import SqsQueue, get_queue
from app.core.config import get_settings
from app.core.db import session_factory
from app.core.logging import configure_logging
from app.services import jobs

log = logging.getLogger("app.worker")


class Worker:
    def __init__(self, concurrency: int = 4):
        self.sf = session_factory()
        self.queue = get_queue()
        s = get_settings()
        self.dlq = SqsQueue(s.sqs_dlq_url) if s.sqs_dlq_url and s.queue_backend == "sqs" else None
        self.stop = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="eval")
        self.concurrency = concurrency

    def _loop(self, name, fn, interval):
        while not self.stop.is_set():
            try:
                fn()
            except Exception:  # noqa: BLE001 - keep the loop alive, log and continue
                log.exception(f"{name} iteration failed")
            self.stop.wait(interval)

    def dispatch(self):
        n = jobs.dispatch_once(self.sf, self.queue)
        if n:
            log.info("dispatched jobs", extra={"count": n})

    def sweep(self):
        res = jobs.sweep_once(self.sf, self.dlq)
        if res["recovered"] or res["failed"]:
            log.info("sweeper", extra=res)

    def consume(self):
        backoff = 1.0
        while not self.stop.is_set():
            wait = 0 if self.queue.__class__.__name__ == "MemoryQueue" else 10
            try:
                msgs = self.queue.receive(max_messages=self.concurrency, wait_seconds=wait,
                                          visibility=get_settings().job_lease_seconds)
            except Exception:  # noqa: BLE001 - queue unreachable (network, restart): back off, never exit
                log.exception("queue receive failed", extra={"retry_in_s": backoff})
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 30.0)
                continue
            backoff = 1.0
            if not msgs:
                self.stop.wait(1 if wait == 0 else 0)
                continue
            futures = [self.pool.submit(self._handle, m) for m in msgs]
            for f in futures:
                f.result()

    def _handle(self, msg):
        try:
            outcome = jobs.process_message(self.sf, self.queue, msg)
            log.info("job processed", extra={"job_id": str(msg.job_id), "outcome": outcome})
        except Exception:  # noqa: BLE001 - message stays invisible; lease expiry or DLQ will resolve it
            log.exception("job crashed", extra={"job_id": str(msg.job_id)})

    def start(self) -> list[threading.Thread]:
        threads = [
            threading.Thread(target=self._loop, args=("dispatcher", self.dispatch, 2), daemon=True),
            threading.Thread(target=self._loop, args=("sweeper", self.sweep, 60), daemon=True),
            threading.Thread(target=self.consume, daemon=True),
        ]
        for t in threads:
            t.start()
        log.info("worker started", extra={"concurrency": self.concurrency})
        return threads


def main():
    configure_logging()
    w = Worker(concurrency=get_settings().worker_concurrency)
    signal.signal(signal.SIGTERM, lambda *_: w.stop.set())
    signal.signal(signal.SIGINT, lambda *_: w.stop.set())
    w.start()
    w.stop.wait()
    log.info("worker stopping")


if __name__ == "__main__":
    main()
