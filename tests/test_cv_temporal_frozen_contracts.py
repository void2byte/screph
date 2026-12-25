"""Frozen input and execution config do not retain caller-owned containers."""

import pytest

from screen_selector.capture.application.temporal_reader import (
    TemporalInputSnapshot,
    TemporalReadSpec,
)
from screen_selector.cv.temporal import TemporalExecutionContext, TemporalRunSpec
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.temporal.service import TemporalRunService, stable_config_hash
from tests.test_cv_temporal_runner import _Processor, _Reader, _run, _snapshot


def test_input_snapshot_copies_mutable_entry_container_before_decode():
    entries = list(_snapshot(2).entries)
    snapshot = TemporalInputSnapshot("frozen-list", entries)
    reader, processor = _Reader(snapshot), _Processor()
    entries.pop()
    outcome = _run(snapshot, reader, processor)
    assert outcome.requested_count == 2
    assert [row.source_frame_ref.source_frame_ordinal for row in outcome.observations] == [0, 1]
    assert isinstance(snapshot.entries, tuple)


@pytest.mark.parametrize("field", ["params", "source_verification", "execution_definition", "capability_plan"])
def test_run_spec_freezes_nested_execution_configuration(field):
    original = {"settings": {"values": [1, 2]}}
    spec = TemporalRunSpec("frozen-config", _Processor.processor_id, _snapshot(1), **{field: original})
    original["settings"]["values"][0] = 99
    frozen = getattr(spec, field)
    assert tuple(frozen["settings"]["values"]) == (1, 2)
    with pytest.raises(TypeError):
        frozen["settings"]["values"][0] = 99
    with pytest.raises(TypeError):
        frozen["settings"]["values"] = [99]


def test_execution_context_freezes_nested_parameters():
    original = {"settings": {"values": [1, 2]}}
    context = TemporalExecutionContext("frozen-context", original)
    original["settings"]["values"][0] = 99
    assert tuple(context.params["settings"]["values"]) == (1, 2)
    with pytest.raises(TypeError):
        context.params["settings"]["values"][0] = 99


def test_frozen_config_preserves_hash_and_json_readback_through_real_store(tmp_path):
    snapshot, processor = _snapshot(1), _Processor()
    params = {"settings": {"values": [1, 2]}}
    verification = {"asset": {"revision": "first"}}
    definition = {"steps": [{"setting": 1}]}
    capability = {"provider": {"directions": ["forward", "backward"]}}
    spec = TemporalRunSpec(
        "frozen-store", processor.processor_id, snapshot, params=params,
        source_verification=verification, execution_definition=definition,
        capability_plan=capability,
    )
    expected_hash = stable_config_hash(spec)
    params["settings"]["values"][0] = 99
    verification["asset"]["revision"] = "changed"
    definition["steps"][0]["setting"] = 99
    capability["provider"]["directions"].clear()
    store = TemporalRunStoreService(tmp_path / "runs")
    outcome = TemporalRunService(store).execute(
        run_spec=spec, reader=_Reader(snapshot),
        read_spec=TemporalReadSpec(snapshot, "test.reader"), processor=processor,
    )
    assert outcome.status.value == "completed"
    query = store.query_service()
    assert query.get_run(spec.run_id).config_hash == expected_hash
    config = query.get_run_config(spec.run_id)
    assert config["params"]["settings"]["values"] == [1, 2]
    assert config["execution_definition"]["steps"] == [{"setting": 1}]
    assert config["capability_plan"]["provider"]["directions"] == ["forward", "backward"]
    assert query.get_run_input_snapshot(spec.run_id)["source_verification"] == {"asset": {"revision": "first"}}
