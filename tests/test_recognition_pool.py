"""Independent callers share the same CV workers, including callers on the same host."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, Barrier
import time

import pytest

from automation_runtime.recognition_pool import RecognitionPool


def caller(name):
    return dict(client="127.0.0.1", session=name, client_pid=112 if name == "a" else 113, request_id=name)


def test_all_lanes_available_and_the_next_free_one_goes_to_another_caller():
    # A occupies the whole pool. B must finish while A still has a native job blocked.
    records, report, release, gate = [], Event(), Event(), Event()

    def observe(row):
        records.append(row)
        report.set()

    pool = RecognitionPool(2, on_wait=observe)
    deadline = time.perf_counter() + 10
    both = Barrier(3)

    def slow(i):
        if i < 2:
            both.wait(5)
        assert (release if i else gate).wait(5)
        return i

    try:
        with ThreadPoolExecutor(2) as clients:
            big = clients.submit(pool.evaluate, caller("a"), list(range(42)), slow, deadline)
            try:
                both.wait(5)
                small = clients.submit(pool.evaluate, caller("b"), [2997], lambda i: "done", deadline)
                assert report.wait(4)
                live = pool.snapshot()
                assert {r["client_pid"] for r in live["busy"]} == {112}
                assert live["waiting_clients"][0]["client_pid"] == 113
                assert live["pending_jobs"] == 41
                (row,) = records
                assert row["waiting_ms"] >= 250 and row["workers"] == 2
                assert row["waiting"]["client_pid"] == 113 and row["waiting"]["subject"] == "2997"
                assert row["occupied_by_one_other_client"]
                assert {h["job"] for h in row["busy"]} == {0, 1}
                assert {h["client_workers"] for h in row["busy"]} == {2}
                gate.set()
                results, wait = small.result(timeout=3)
                assert results == ["done"] and wait >= 0.25 and not big.done()
            finally:
                gate.set()
                release.set()
            assert big.result(5)[0] == list(range(42))
    finally:
        pool.close()


def test_timeout_never_starts_an_expired_job_and_does_not_leave_a_slot_taken():
    entered, finish = Event(), Event()
    pool = RecognitionPool(1)

    def native(index):
        entered.set()
        assert finish.wait(5)
        return index

    try:
        with ThreadPoolExecutor(1) as caller_thread:
            active = caller_thread.submit(pool.evaluate, caller("a"), [1], native, time.perf_counter() + 6)
            try:
                assert entered.wait(4)
                results, wait = pool.evaluate(
                    caller("b"), [2], lambda i: pytest.fail("stale job"), time.perf_counter() + 0.02
                )
                assert results == [{"error": "deadline_exceeded"}] and wait > 0
            finally:
                finish.set()
            assert active.result(5)[0] == [0]
            assert pool.evaluate(caller("b"), [1], str, time.perf_counter() + 1)[0] == ["0"]
    finally:
        pool.close()


def test_failed_job_releases_lane():
    pool = RecognitionPool(2)
    try:
        with pytest.raises(ValueError):
            pool.evaluate(caller("a"), [1, 2], lambda _: int("bad"), time.perf_counter() + 3)
        assert pool.evaluate(caller("b"), [0, 1], lambda n: n, time.perf_counter() + 3)[0] == [0, 1]
    finally:
        pool.close()


def test_slow_computation_is_not_a_stall_when_the_request_has_a_worker():
    records = []
    pool = RecognitionPool(1, on_wait=records.append)

    def slow(index):
        time.sleep(0.28)
        return index

    try:
        assert pool.evaluate(caller("a"), [1], slow, time.perf_counter() + 2)[0] == [0]
        assert not records
    finally:
        pool.close()


def test_slow_initial_thread_creation_never_blames_another_bot(monkeypatch):
    events = []
    pool = RecognitionPool(1, on_wait=events.append)
    submit = pool._threads.submit

    def start_thread(*args):
        time.sleep(0.27)
        return submit(*args)

    monkeypatch.setattr(pool._threads, "submit", start_thread)
    try:
        replies, queued = pool.evaluate(caller("a"), [1], str, time.perf_counter() + 4)
        assert replies == ["0"] and queued >= .250
        assert not events
    finally:
        pool.close()
