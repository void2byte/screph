"""Cross-platform persistence of target receipts without importing Linux owners."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from screph_process.linux_scope_contracts import (
    LinuxScopeTargetExitReceipt,
    LinuxScopeTargetIdentity,
)


@pytest.mark.parametrize("outcome", [
    {"exit_code": 0}, {"exit_code": 255},
    {"termination_signal": 9}, {"termination_signal": 11, "core_dumped": True},
])
def test_persisted_target_exit_retains_exact_status_and_identity(outcome):
    original = LinuxScopeTargetExitReceipt(
        LinuxScopeTargetIdentity(700, 8900, "a" * 32), **outcome,
    )
    encoded = json.dumps(original.to_document())
    restored = LinuxScopeTargetExitReceipt.from_document(json.loads(encoded))
    assert restored == original
    assert restored.returncode == original.returncode


@pytest.mark.parametrize("mutation", [
    lambda document: document.update(extra=True),
    lambda document: document.pop("core_dumped"),
    lambda document: document.update(termination_signal=9),
    lambda document: document.update(exit_code=True),
    lambda document: document["identity"].update(pid=True),
    lambda document: document["identity"].update(start_ticks=1 << 63),
    lambda document: document["identity"].update(launch_nonce="0" * 32),
])
def test_invalid_persisted_receipt_is_rejected(mutation):
    document = LinuxScopeTargetExitReceipt(
        LinuxScopeTargetIdentity(700, 8900, "a" * 32), exit_code=0,
    ).to_document()
    mutation(document)
    with pytest.raises(ValueError):
        LinuxScopeTargetExitReceipt.from_document(document)


def test_portable_receipt_import_has_no_native_owner_dependency():
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import screph_process.linux_scope_contracts; "
        "assert not any(name in sys.modules for name in "
        "('screph_process.linux_scope', 'screph_process.linux_scope_bus', "
        "'screph_process.linux_session'))"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(Path(__file__).resolve().parents[1])],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
