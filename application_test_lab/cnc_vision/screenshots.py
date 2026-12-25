"""Collect real Qt frames without blocking the live freshness-sensitive loop."""
import json


def _save(rows):
    for path, value in rows:
        if isinstance(value, dict):
            path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        elif not value.save(str(path)):
            raise OSError(f"Unable to save live screenshot: {path}")


def _queue(ex):
    if not hasattr(ex, "_cnc_screenshots"):
        ex._cnc_screenshots = []
        # Preserve failure evidence too. Normal completion flushes after all
        # application workers are drained; this is only the cleanup fallback.
        ex.defer(lambda: _save(ex._cnc_screenshots))
    if len(ex._cnc_screenshots) >= 48:
        raise RuntimeError("CNC screenshot evidence exceeded its bounded queue")
    return ex._cnc_screenshots


def capture(ex, window, path):
    rows = _queue(ex)
    image = window.grab().toImage()
    if image.isNull():
        raise OSError("The live window returned an empty image")
    rows.append((path, image))


def document(ex, path, value):
    from copy import deepcopy
    _queue(ex).append((path, deepcopy(value)))


def flush(ex):
    from application_test_lab.journeys.local_tasks import worker
    rows = getattr(ex, "_cnc_screenshots", [])
    if rows:
        yield from worker(ex, lambda: _save(rows), operation="cnc.screenshot_evidence", timeout_seconds=30)
        rows.clear()
