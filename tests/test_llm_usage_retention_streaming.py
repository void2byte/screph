from dataclasses import replace
import hashlib
import itertools
import json
import random

import pytest

from llm.core import usage
from llm.core.usage import LLMUsageStore, LLMUsageStoreChangedError


def test_retention_matches_policy_for_unsorted_timestamps_and_protected_records(tmp_path):
    rng = random.Random(412)
    now = 100 * 86400
    timestamps = [rng.randrange(now - 3 * 86400, now + 86400) for _ in range(30)]
    records = [(json.dumps({"timestamp": stamp, "event": index}) + "\n").encode()
               for index, stamp in enumerate(timestamps)]
    invalid = b'{"timestamp": "unknown"}\n'
    records.insert(7, invalid)
    timestamps.insert(7, None)
    original = b"".join(records)
    path = tmp_path / "usage.jsonl"
    for age, count, minimum in itertools.product((None, 1), (None, 0, 4), (0, 5, 50)):
        if age is None and count is None:
            continue
        path.write_bytes(original)
        eligible = [i for i, stamp in enumerate(timestamps) if stamp is not None]
        keep_by_count = set(eligible[-count:]) if count else set()
        candidates = [i for i in eligible if
                      (age is not None and timestamps[i] < now - age * 86400)
                      or (count is not None and i not in keep_by_count)]
        removed = set(candidates[:max(0, len(eligible) - minimum)])
        expected = b"".join(record for i, record in enumerate(records) if i not in removed)
        store = LLMUsageStore(path)
        plan = store.preview_prune(max_age_days=age, max_events=count, minimum_retained=minimum, now=now)
        assert plan.candidate_count == len(removed)
        assert plan.candidate_bytes == len(original) - len(expected)
        assert path.read_bytes() == original
        receipt = store.execute_prune(plan, now=now + 1)
        assert path.read_bytes() == expected
        assert receipt.retained_count == len(records) - len(removed)
        assert receipt.protected_invalid_count == 1
        assert receipt.generation_after == "sha256:" + hashlib.sha256(expected).hexdigest()


def test_retention_preserves_oversize_utf8_invalid_and_unterminated_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "_MAX_USAGE_RECORD_BYTES", 4096)
    path = tmp_path / "usage.jsonl"
    protected = b"x" * 150_000 + b'{"timestamp": 0}\n' + b'{"timestamp": "\xff"}\r\n\n'
    unicode_row = json.dumps({"timestamp": 2, "feature": "Признак"}, ensure_ascii=False).encode() + b"\r\n"
    last = b'{"timestamp": 3}'
    path.write_bytes(b'{"timestamp": 1}\n' + protected + unicode_row + last)
    store = LLMUsageStore(path)
    plan = store.preview_prune(max_events=1, now=10)
    assert plan.candidate_count == 2
    assert plan.protected_invalid_count == 3
    receipt = store.execute_prune(plan, now=11)
    assert receipt.removed_count == 2
    assert path.read_bytes() == protected + last
    assert store.tail() == [{"timestamp": 3}]


@pytest.mark.parametrize("phase", ["preview", "execute"])
def test_retention_rejects_concurrent_append_during_scan(tmp_path, monkeypatch, phase):
    path = tmp_path / "usage.jsonl"
    original = b'{"timestamp": 1}\n{"timestamp": 2}\n'
    appended = b'{"timestamp": 3}\n'
    path.write_bytes(original)
    store = LLMUsageStore(path)
    plan = store.preview_prune(max_events=0, now=10)
    select = usage._select_prune_rows

    def append_after_selection(*args, **kwargs):
        result = select(*args, **kwargs)
        with path.open("ab") as stream:
            stream.write(appended)
        return result

    monkeypatch.setattr(usage, "_select_prune_rows", append_after_selection)
    with pytest.raises(LLMUsageStoreChangedError, match="changed during"):
        if phase == "preview":
            store.preview_prune(max_events=0, now=10)
        else:
            store.execute_prune(plan, now=11)
    assert path.read_bytes() == original + appended
    assert not list(tmp_path.glob(".usage.jsonl.*.tmp"))


def test_retention_failed_publication_and_tampered_summary_keep_original(tmp_path, monkeypatch):
    path = tmp_path / "usage.jsonl"
    original = b'{"timestamp": 1}\n{"timestamp": 2}\n'
    path.write_bytes(original)
    store = LLMUsageStore(path)
    plan = store.preview_prune(max_events=1, now=10)
    with pytest.raises(LLMUsageStoreChangedError, match="candidates"):
        store.execute_prune(replace(plan, retained_count=100), now=11)

    def fail(*_args):
        raise OSError("publication failed")

    monkeypatch.setattr(usage.os, "replace", fail)
    with pytest.raises(OSError, match="publication failed"):
        store.execute_prune(plan, now=11)
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".usage.jsonl.*.tmp"))


@pytest.mark.parametrize("field", ["max_age_days", "max_events", "minimum_retained"])
@pytest.mark.parametrize("value", [False, 0.5])
def test_retention_rejects_ambiguous_numeric_limits(tmp_path, field, value):
    with pytest.raises(ValueError, match="non-negative integer"):
        LLMUsageStore(tmp_path / "usage.jsonl").preview_prune(**{"max_events": 0, field: value})


def test_empty_missing_store_cleanup_does_not_create_a_file(tmp_path):
    store = LLMUsageStore(tmp_path / "absent" / "usage.jsonl")
    plan = store.preview_prune(max_events=0, now=10)
    receipt = store.execute_prune(plan, now=11)
    assert receipt.removed_count == receipt.retained_count == 0
    assert receipt.generation_before == receipt.generation_after
    assert not store.path.exists()
