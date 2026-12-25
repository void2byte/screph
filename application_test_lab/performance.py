"""Bounded operation measurements; owned by the lab, never the application."""

from contextlib import contextmanager
from functools import wraps
from math import ceil, isfinite
from statistics import median
from time import perf_counter, process_time


class PerformanceRecorder:
    MAX_METRICS = 128
    MAX_SAMPLES = 5000

    def __init__(self):
        self._metrics = {}

    def observe(self, name, value, *, unit="ms", failed=False, budget=None):
        value = float(value)
        if not isfinite(value):
            raise ValueError("Performance measurements must be finite")
        if name not in self._metrics:
            if len(self._metrics) >= self.MAX_METRICS:
                raise RuntimeError("Performance metric budget exceeded")
            self._metrics[name] = {"name": name, "unit": unit, "samples": [], "count": 0,
                                   "failed": 0, "sum": 0.0, "min": value, "max": value, "budget": budget}
        item = self._metrics[name]
        if item["unit"] != unit or item["budget"] != budget:
            raise ValueError(f"Inconsistent performance metric: {name}")
        item["count"] += 1
        item["failed"] += int(failed)
        item["sum"] += value
        item["min"], item["max"] = min(item["min"], value), max(item["max"], value)
        if len(item["samples"]) < self.MAX_SAMPLES:
            item["samples"].append(value)

    @contextmanager
    def measure(self, name):
        """Wall/CPU during the operation; caller decides whether to include awaits."""
        wall, cpu, failed = perf_counter(), process_time(), False
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            self.observe(name, (perf_counter()-wall)*1000, failed=failed)
            self.observe(name+".cpu", (process_time()-cpu)*1000, failed=failed)

    def report(self):
        metrics = []
        for item in self._metrics.values():
            samples = sorted(item["samples"])
            complete = item["count"] == len(samples)
            p95 = samples[ceil(len(samples)*.95)-1] if complete else None
            budget = item["budget"]
            metrics.append({"name": item["name"], "unit": item["unit"], "count": item["count"],
                            "failed": item["failed"], "retained": len(samples),
                            "p50": median(samples) if complete else None, "p95": p95,
                            "mean": item["sum"]/item["count"], "min": item["min"], "max": item["max"],
                            "samples": list(item["samples"]), "budget": budget,
                            "within_budget": (p95 <= budget) if budget is not None and complete else None})
        return {"format": "screph.performance.v1", "metrics": metrics}


def measured_action(name):
    """Explicit lab fixture methods only; no production monkeypatches."""
    def decorate(method):
        @wraps(method)
        def call(self, *args, **kwargs):
            with self.performance.measure(name):
                return method(self, *args, **kwargs)
        return call
    return decorate
