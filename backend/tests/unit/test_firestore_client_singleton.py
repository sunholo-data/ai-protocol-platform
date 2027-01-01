"""get_client() hands every thread the same client, even on first use."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import db.firestore as fs
import db.firestore_inmemory as inmemory


def test_threads_racing_on_first_use_share_one_client(monkeypatch):
    """Two clients in LOCAL_MODE are two empty databases: a document written
    through one is missing from the other (failed the dev build 2026-12-22)."""

    class SlowClient(inmemory.InMemoryFirestoreClient):
        def __init__(self) -> None:
            time.sleep(0.05)  # hold the window open so every thread arrives in it
            super().__init__()

    monkeypatch.setenv("LOCAL_MODE", "1")
    monkeypatch.setattr(inmemory, "InMemoryFirestoreClient", SlowClient)
    monkeypatch.setattr(fs, "_client", None)
    threads = 8
    barrier = threading.Barrier(threads)

    def first_use(_: int) -> object:
        barrier.wait()
        return fs.get_client()

    with ThreadPoolExecutor(threads) as pool:
        clients = list(pool.map(first_use, range(threads)))

    assert len({id(c) for c in clients}) == 1
