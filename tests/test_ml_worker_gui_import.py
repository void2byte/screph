"""Worker contracts remain importable by the GUI without a console."""
import json
from pathlib import Path
import subprocess
import sys

import pytest


MODULES = (
    "training_experiments.ultralytics_detection_worker",
    "training_experiments.ultralytics_segmentation_worker",
)
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("module", MODULES)
def test_worker_import_without_console_does_not_open_or_replace_protocol(module):
    script = f"""
import importlib, sys
original = sys.stdout, sys.stderr
try:
    sys.stdout = sys.stderr = None
    worker = importlib.import_module({module!r})
    assert sys.stdout is None and sys.stderr is None
    try:
        worker._emit('event')
    except RuntimeError as error:
        assert 'stdout pipe' in str(error)
    else:
        raise AssertionError('Missing protocol output must not discard events')
finally:
    sys.stdout, sys.stderr = original
print('imported without console')
"""
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT,
                            capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert result.stdout.strip() == b"imported without console"


@pytest.mark.parametrize("module", MODULES)
def test_training_callback_retains_utf8_protocol_while_logs_are_redirected(module):
    script = f"""
import importlib, sys
from contextlib import redirect_stdout
worker = importlib.import_module({module!r})
with redirect_stdout(sys.stderr):
    print('library diagnostic')
    worker._emit('epoch', message='Проверка', epoch=1)
"""
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT,
                            capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert json.loads(result.stdout.decode("utf-8")) == {
        "event": "epoch", "message": "Проверка", "epoch": 1,
    }
    assert result.stderr.strip() == b"library diagnostic"
