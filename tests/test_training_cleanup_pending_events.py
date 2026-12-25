from copy import deepcopy

import pytest

from tests.test_learning_run_control_store import _running_store
from training_experiments.run_control import RunControlConflictError
from training_experiments.run_control.store import require_valid_run_event


def test_cleanup_pending_is_durable_deduplicated_and_keeps_run_nonterminal(tmp_path):
    store, lease = _running_store(tmp_path)
    before = store.snapshot()
    first = store.append_cleanup_pending(["tree_pending", "reader_pending"], lease_nonce=lease)
    assert first["payload"]["reasons"] == ["reader_pending", "tree_pending"]
    assert store.append_cleanup_pending(["reader_pending", "tree_pending"], lease_nonce=lease) is None
    reopened = type(store).open(store.path)
    assert reopened.append_cleanup_pending(["tree_pending", "reader_pending"], lease_nonce=lease) is None
    second = reopened.append_cleanup_pending(["reader_pending"], lease_nonce=lease)
    third = reopened.append_cleanup_pending(["tree_pending", "reader_pending"], lease_nonce=lease)
    assert [second["sequence"], third["sequence"]] == [first["sequence"] + 1, first["sequence"] + 2]
    after = reopened.snapshot()
    assert after.run_revision == before.run_revision
    assert after.run_state == before.run_state and after.attempt_state == before.attempt_state
    assert after.execution.cleanup is None and not after.is_terminal


@pytest.mark.parametrize("reasons", [[], ["raw/path"], ["tree_pending", "tree_pending"], [1], "tree_pending"])
def test_cleanup_pending_rejects_invalid_reason_codes(tmp_path, reasons):
    store, lease = _running_store(tmp_path)
    with pytest.raises(ValueError):
        store.append_cleanup_pending(reasons, lease_nonce=lease)


def test_cleanup_pending_requires_owner_and_schema_rejects_unbounded_details(tmp_path):
    store, lease = _running_store(tmp_path)
    with pytest.raises(RunControlConflictError):
        store.append_cleanup_pending(["tree_pending"], lease_nonce="lease:other")
    event = store.append_cleanup_pending(["stdio_close_unconfirmed"], lease_nonce=lease)
    require_valid_run_event(event)
    for payload in (
        {"kind": "execution_cleanup_pending", "reasons": ["unknown"]},
        {"kind": "execution_cleanup_pending", "reasons": ["tree_pending", "tree_pending"]},
        {"kind": "execution_cleanup_pending", "reasons": ["tree_pending"], "error": "/private/path"},
    ):
        invalid = deepcopy(event)
        invalid["payload"] = payload
        with pytest.raises(ValueError):
            require_valid_run_event(invalid)
