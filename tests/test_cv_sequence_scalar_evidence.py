"""Actual CPU temporal outputs become bounded typed evidence, not previews."""

from dataclasses import replace

import cv2
import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    ImageSequenceTemporalFrameReader, TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec,
)
from screen_selector.capture.application.temporal_source_service import CaptureSourceFrameResolver, RegisteredTemporalSource
from screen_selector.capture.domain.external_sources import MediaSourceSpec, SOURCE_KIND_IMAGE_FOLDER
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.providers import build_default_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.sequences.adapters.scalar_evidence import project_scalar_evidence
from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
from screen_selector.cv.sequences.contracts import SequenceContext, SequenceScope
from screen_selector.cv.temporal import TemporalProjectBinding, TemporalRunSpec
from screen_selector.cv.temporal.service import TemporalRunService
from screen_selector.cv.temporal.processors.activity_event import ActivityEventProcessor, ACTIVITY_EVENT_OUTPUT_KIND
from screen_selector.cv.temporal.processors.optical_flow import FarnebackOpticalFlowProcessor, FARNEBACK_OPTICAL_FLOW_OUTPUT_KIND


@pytest.mark.parametrize("provider_id,output_kind,expected_alignment", [
    (FarnebackOpticalFlowProcessor.processor_id, FARNEBACK_OPTICAL_FLOW_OUTPUT_KIND, "pair"),
    (ActivityEventProcessor.processor_id, ACTIVITY_EVENT_OUTPUT_KIND, "segment"),
])
def test_png_sequence_exposes_real_flow_and_event_values(tmp_path, provider_id, output_kind, expected_alignment):
    registry = build_default_temporal_provider_registry()
    processor = registry.create(provider_id)
    pixels = np.zeros((32, 32, 3), np.uint8)
    pixels[8:16, 8:16] = 255
    images = [pixels, np.roll(pixels, 4, axis=1), pixels, pixels]
    paths = []
    for index, image in enumerate(images):
        path = tmp_path / f"frame-{index}.png"
        assert cv2.imwrite(str(path), image)
        paths.append(str(path))
    entries = []
    for index in range(len(paths)):
        ref = SourceFrameRef("asset", "revision", source_frame_ordinal=index)
        entries.append(TemporalInputEntry(index, ref, TimelinePlacement("timeline", 2, "clip", index, ref)))
    snapshot = TemporalInputSnapshot("input", tuple(entries), "timeline", 2)
    spec = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path=str(tmp_path), asset_id="asset",
                           asset_revision_id="revision", clip_id="clip", frame_count=4, resolved_frame_paths=tuple(paths))
    reader = ImageSequenceTemporalFrameReader(CaptureSourceFrameResolver((RegisteredTemporalSource(spec),)))
    store = TemporalRunStoreService(tmp_path / "runs")
    params = ({"magnitude_threshold": 0.01, "window_size": 9, "grid_step": 8}
              if expected_alignment == "pair" else {"pixel_threshold": 5, "active_ratio": 0.01, "minimum_frames": 1})
    run_spec = TemporalRunSpec("actual", provider_id, snapshot, params=params,
                               project_binding=TemporalProjectBinding("project", 3))
    outcome = TemporalRunService(store).execute(run_spec=run_spec, reader=reader,
                                               read_spec=TemporalReadSpec(snapshot, reader.implementation_id), processor=processor)
    assert outcome.status.value == "completed"
    query = SequenceResultQueryAdapter(store.query_service())
    context = SequenceContext("project", 3, "timeline", 2, 4, SequenceScope(0, 3, 1), "input")
    samples = query.query_context_observation_window(context, "actual", start_frame=0, end_frame=3, output_kind=output_kind)
    rows = [observation.typed_values for sample in samples for observation in sample.observations]
    assert rows and all(row["alignment"] == expected_alignment for row in rows)
    assert all(not row["issue_codes"] and not row["truncated"] for row in rows)
    assert all("sequence_output_alignment_mismatch" not in sample.issue_codes for sample in samples)
    values = [{field["path"]: field["value"] for field in row["fields"]} for row in rows]
    if expected_alignment == "pair":
        assert values[0]["warmup"] is True
        assert values[1]["max_magnitude"] > 0
        assert next(field["unit"] for field in rows[1]["fields"] if field["path"] == "max_magnitude") == "px/frame"
    else:
        assert {value["state"] for value in values} >= {"begin", "end"}


def _flow_contract():
    registry = build_default_temporal_provider_registry()
    schema = registry.descriptor("screph.opencv.optical_flow_farneback.v1").capability.output_schemas[0]
    payload = {"schema_version": schema.schema_version, "coordinate_space": schema.coordinate_space,
               "clock_domain": schema.clock_domain, "units": {field.path: field.unit for field in schema.fields if field.unit},
               "mean_magnitude": 2.0, "max_magnitude": 3.0, "vectors": ["large data"], "secret": "omitted"}
    return schema, payload


@pytest.mark.parametrize("key,value,code", [
    ("units", {"mean_magnitude": "m/s"}, "sequence_output_units_mismatch"),
    ("clock_domain", "wall_clock", "sequence_output_clock_domain_mismatch"),
    ("schema_version", "other", "sequence_output_schema_mismatch"),
])
def test_incompatible_scalar_contract_exposes_no_values(key, value, code):
    schema, payload = _flow_contract()
    payload[key] = value
    result = project_scalar_evidence(schema, payload, empty=False)
    assert result["fields"] == [] and code in result["issue_codes"]


def test_scalar_evidence_omits_raw_payload_and_does_not_coerce_boolean_to_number():
    schema, payload = _flow_contract()
    payload["max_magnitude"] = True
    result = project_scalar_evidence(schema, payload, empty=False)
    assert [field["path"] for field in result["fields"]] == ["mean_magnitude"]
    assert "sequence_output_value_type_mismatch" in result["issue_codes"]
    assert "secret" not in str(result) and "vectors" not in str(result)


def test_long_text_is_omitted_explicitly_instead_of_appearing_exact():
    schema, _payload = _flow_contract()
    from screen_selector.cv.temporal.output_schema import TemporalOutputField, TemporalValueKind
    schema = replace(schema, fields=(TemporalOutputField("text", "Text", TemporalValueKind.TEXT),),
                     presentation_kinds=("table",), preferred_presentation="table")
    result = project_scalar_evidence(schema, {"schema_version": schema.schema_version,
        "coordinate_space": schema.coordinate_space, "clock_domain": schema.clock_domain, "text": "x" * 161}, empty=False)
    assert result["fields"] == [] and result["truncated"]


def test_many_unicode_values_respect_projection_byte_contract_without_clipping():
    import json
    schema, _payload = _flow_contract()
    from screen_selector.cv.temporal.output_schema import TemporalOutputField, TemporalValueKind
    schema = replace(schema, fields=tuple(TemporalOutputField("text_" + str(index), "Text", TemporalValueKind.TEXT)
                                         for index in range(24)),
                     presentation_kinds=("table",), preferred_presentation="table")
    payload = {"schema_version": schema.schema_version, "coordinate_space": schema.coordinate_space,
               "clock_domain": schema.clock_domain,
               **{field.path: "🚗" * 160 for field in schema.fields}}
    result = project_scalar_evidence(schema, payload, empty=False)
    assert result["truncated"] and 0 < len(result["fields"]) < 24
    assert len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()) < 8192
    assert all(field["value"] == "🚗" * 160 for field in result["fields"])
