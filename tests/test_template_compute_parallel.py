import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest

from vision import template_compute


def test_overlapping_maps_use_separate_buffers_and_close_each_queue_once(monkeypatch):
    barrier = threading.Barrier(2)
    created = []

    class Queue:
        device = SimpleNamespace(key="test")

        def __init__(self):
            created.append(self)
            self.closed = 0

        def accepts(self, *args):
            return True

        def correlate(self, search, template):
            barrier.wait(timeout=4)
            return search[0, 0, 0]

        def close(self):
            self.closed += 1

    monkeypatch.setattr(template_compute, "open_correlator", lambda _: Queue())
    compute = template_compute.TemplateCompute("auto", correlator=Queue())
    compute.share_device(2)
    assert len(created) == 1

    def run(i):
        im = np.full((10, 10, 3), i, dtype=np.uint8)
        return compute.scores(im, im)

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(run, range(8))) == list(range(8))
    assert compute.device_maps == 8 and len(created) == 2
    compute.close()
    assert [c.closed for c in created] == [1, 1]


def test_device_parallel_setup_failure_keeps_first_queue(monkeypatch):
    class Proven:
        device = SimpleNamespace(key="first")

        def accepts(self, *args):
            return True

        def correlate(self, src, template):
            held.set()
            assert release.wait(5)
            return 7

        def close(self):
            pass

    held, release, attempted = threading.Event(), threading.Event(), threading.Event()

    def unavailable(*a):
        attempted.set()
        raise OSError("second command queue unavailable")

    monkeypatch.setattr(template_compute, "open_correlator", unavailable)
    compute = template_compute.TemplateCompute("auto", correlator=Proven())
    compute.share_device(2)
    im = np.zeros((4, 4, 3), np.uint8)
    with ThreadPoolExecutor(2) as service:
        first = service.submit(compute.scores, im, im)
        try:
            assert held.wait(4)
            second = service.submit(compute.scores, im, im)
            assert attempted.wait(4)
        finally:
            release.set()
        assert first.result(4) == second.result(4) == 7
        assert compute.device_maps == 2
    compute.close()


def test_an_unexpected_allocator_error_does_not_strand_close(monkeypatch):
    attempted, release = threading.Event(), threading.Event()

    class Primary:
        device = SimpleNamespace(key="test")

        def accepts(self, *args):
            return True

        def correlate(self, frame, template):
            attempted.set()
            assert release.wait(5)
            return 15

        def close(self):
            pass

    def unexpected(_):
        raise ValueError("unexpected failure")

    monkeypatch.setattr(template_compute, "open_correlator", unexpected)
    compute = template_compute.TemplateCompute("auto", correlator=Primary())
    compute.share_device(2)
    image = np.zeros((4, 4, 3), np.uint8)
    with ThreadPoolExecutor(1) as work:
        first = work.submit(compute.scores, image, image)
        try:
            assert attempted.wait(4)
            with pytest.raises(ValueError):
                compute.scores(image, image)
        finally:
            release.set()
        assert first.result(5) == 15
    compute.close()
