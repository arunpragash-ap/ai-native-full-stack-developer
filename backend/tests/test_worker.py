import threading

from app.workers.main import Worker


class FlakyQueue:
    """Fails the first receives (queue endpoint down), then works."""

    def __init__(self, failures):
        self.failures = failures
        self.calls = 0
        self.recovered = threading.Event()

    def receive(self, **_):
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionError("endpoint down")
        self.recovered.set()
        return []


def test_consumer_survives_queue_outage(monkeypatch):
    w = Worker.__new__(Worker)
    w.queue = FlakyQueue(failures=2)
    w.stop = threading.Event()
    w.concurrency = 1
    monkeypatch.setattr(w.stop, "wait", lambda *_: w.stop.is_set())  # no real sleeping
    t = threading.Thread(target=w.consume, daemon=True)
    t.start()
    assert w.queue.recovered.wait(5), "consumer thread died on queue error"
    w.stop.set()
    t.join(5)
    assert w.queue.calls >= 3
