from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from fractions import Fraction
import re
import struct
import zlib

import cv2
import av
import numpy as np
import pytest
from PIL import Image, PngImagePlugin

from camera_calibration.application.sequence_import import import_sequence
from camera_calibration.application.session import CalibrationSession
from vision.calibration import TargetSpec, detect_target
from vision.calibration.targets import target_image
from vision.calibration.target_documents import save_target_document, import_target_document


def test_target_svg_disallows_dtd_and_reports_malformed_xml(tmp_path):
    from vision.calibration.contracts import CalibrationError

    path = tmp_path / "target.svg"
    for text in ('<!DOCTYPE svg><svg xmlns="http://www.w3.org/2000/svg"/>', '<svg>'):
        path.write_text(text, encoding="utf-8")
        with pytest.raises(CalibrationError, match="SVG"):
            import_target_document(path)


@pytest.mark.parametrize("kind", ["checkerboard", "charuco", "circles_symmetric", "circles_asymmetric"])
def test_printable_target_definition_and_detected_geometry(tmp_path, kind):
    target = TargetSpec(kind=kind, columns=7, rows=5, square_size=20, metric=True)
    path = tmp_path / "target.png"
    result = save_target_document(path, target)
    assert import_target_document(path)["target"] == asdict(target)
    observation = detect_target(cv2.imread(str(path)), target, "print").observation
    assert observation is not None
    assert result["metadata"]["design_sha256"]
    if kind == "circles_asymmetric":
        assert observation.object_points[1][0] - observation.object_points[0][0] == 40
        assert observation.object_points[7][0] == 20


def test_scaled_vector_pdf_and_definition_integrity(tmp_path):
    target = TargetSpec(columns=7, rows=5, square_size=20, metric=True)
    svg = tmp_path / "target.svg"
    save_target_document(svg, target)
    assert import_target_document(svg)["target"] == asdict(target)
    text = svg.read_text()
    assert 'width="200mm"' in text and "40 mm" in text
    assert "<rect" in text and "data:image" not in text
    pdf = tmp_path / "target.pdf"
    save_target_document(pdf, target)
    assert pdf.read_bytes().startswith(b"%PDF")
    box = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", pdf.read_bytes())
    assert box is not None
    assert float(box[1]) * 25.4 / 72 == pytest.approx(200, abs=.001)
    assert float(box[2]) * 25.4 / 72 == pytest.approx(180, abs=.001)
    manifest = tmp_path / "target.json"
    save_target_document(manifest, target)
    data = json.loads(manifest.read_text())
    data["target"]["square_size"] = 30
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="integrity"):
        import_target_document(manifest)
    with pytest.raises(ValueError, match="measured"):
        save_target_document(svg, TargetSpec())


def sequence_payload(tmp_path):
    image = target_image(TargetSpec(), pixels_per_square=50)
    source = tmp_path / "frame.png"
    cv2.imwrite(str(source), image)
    ref = {"asset_id": "camera-assets", "asset_revision_id": "r1", "source_frame_ordinal": 0}
    return {"target": asdict(TargetSpec()), "snapshot_id": "snapshot1", "timeline_id": "timeline1", "timeline_revision": 1,
            "entries": [{"source_frame_ref": ref}],
            "sources": [{"asset_id": "camera-assets", "asset_revision_id": "r1", "kind": "image_file",
                         "path": str(source), "fingerprint_algorithm": "sha256",
                         "fingerprint_digest": hashlib.sha256(source.read_bytes()).hexdigest()}]}


def test_frozen_sequence_import_retains_exact_frame_and_bytes(tmp_path):
    payload = sequence_payload(tmp_path)
    workspace = tmp_path / "job"; workspace.mkdir()
    result = import_sequence(payload, workspace)
    assert result["items"][0]["observation"] is not None
    proof = result["items"][0]["sequence_provenance"]
    assert proof["source_file_sha256"] == payload["sources"][0]["fingerprint_digest"]
    assert proof["source_frame_ref"] == payload["entries"][0]["source_frame_ref"]
    session = CalibrationSession()
    session.add(result["items"], automatic=False)
    assert session.samples[0].provenance["origin"] == "capture_sequence"
    assert not list(workspace.glob("source-*"))


def test_frozen_sequence_rejects_changed_source(tmp_path):
    payload = sequence_payload(tmp_path)
    payload["sources"][0]["fingerprint_digest"] = "f" * 64
    workspace = tmp_path / "job"; workspace.mkdir()
    with pytest.raises(ValueError, match="fingerprint"):
        import_sequence(payload, workspace)
    assert not list(workspace.glob("source-*"))


def video_payload(tmp_path,*,corrected=False):
    board = target_image(TargetSpec(),pixels_per_square=50)
    frames = [np.roll(board,index*2,axis=1) for index in range(6)]
    source = tmp_path/"board.mkv"
    with av.open(str(source),mode="w") as container:
        if corrected:
            container.metadata["screph.calibration.recipe"]="{}"
        stream = container.add_stream("ffv1",rate=10)
        stream.width,stream.height = board.shape[1],board.shape[0]
        stream.pix_fmt="gray"
        for index,image in enumerate(frames):
            frame=av.VideoFrame.from_ndarray(image,format="gray")
            frame.pts=index;frame.time_base=Fraction(1,10)
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    payload=sequence_payload(tmp_path)
    spec=payload["sources"][0]
    spec.update(kind="video_file",path=str(source),fingerprint_digest=hashlib.sha256(source.read_bytes()).hexdigest())
    entries=[]
    for ordinal in (1,4):
        ref={"asset_id":spec["asset_id"],"asset_revision_id":spec["asset_revision_id"],"source_frame_ordinal":ordinal,"pts_ns":ordinal*100_000_000}
        entries.append({"source_frame_ref":ref,"timeline_placement":{"timeline_id":payload["timeline_id"],
            "timeline_revision":payload["timeline_revision"],"clip_id":"clip-one","timeline_frame_index":ordinal+10,"source_frame_ref":ref}})
    payload["entries"]=entries
    return payload,frames


def test_real_video_import_verifies_ordinal_pts_and_keeps_exact_timeline_placement(tmp_path):
    payload,frames=video_payload(tmp_path)
    workspace=tmp_path/"job";workspace.mkdir()
    result=import_sequence(payload,workspace)
    assert len(result["items"])==2
    for row,entry in zip(result["items"],payload["entries"]):
        proof=row["sequence_provenance"]
        assert proof["source_frame_ref"]==entry["source_frame_ref"]
        assert proof["timeline_placement"]==entry["timeline_placement"]
        assert proof["decoded_timestamp_ns"]==entry["source_frame_ref"]["pts_ns"]
        assert proof["timestamp_quality"]=="exact_pts"
        assert proof["capture_revision_verification"]=="sha256_match"
        assert np.array_equal(cv2.imread(row["path"]),cv2.cvtColor(frames[entry["source_frame_ref"]["source_frame_ordinal"]],cv2.COLOR_GRAY2BGR))
    assert not list(workspace.glob("source-*")) and not list(workspace.glob("frame-*"))


@pytest.mark.parametrize("fault",["pts","placement","ordinal","bool_ordinal","corrected","corrected_video"])
def test_sequence_rejects_invalid_identity_or_raw_pixels_and_releases_pins(tmp_path,fault):
    payload,frames=video_payload(tmp_path,corrected=fault=="corrected_video") if fault in {"pts","corrected_video"} else (sequence_payload(tmp_path),None)
    if fault=="pts":
        payload["entries"][0]["source_frame_ref"]["pts_ns"]+=1
    elif fault=="placement":
        ref=payload["entries"][0]["source_frame_ref"]
        payload["entries"][0]["timeline_placement"]={"timeline_id":"other","timeline_revision":1,"clip_id":"clip-one","timeline_frame_index":0,"source_frame_ref":ref}
    elif fault=="ordinal":
        payload["entries"][0]["source_frame_ref"]["source_frame_ordinal"]=5
    elif fault=="bool_ordinal":
        payload["entries"][0]["source_frame_ref"]["source_frame_ordinal"]=True
    elif fault=="corrected":
        info=PngImagePlugin.PngInfo();info.add_itxt("screph.calibration.recipe","{}")
        path=payload["sources"][0]["path"]
        Image.fromarray(target_image(TargetSpec(),pixels_per_square=50)).save(path,pnginfo=info)
        payload["sources"][0]["fingerprint_digest"]=hashlib.sha256(Path(path).read_bytes()).hexdigest()
    workspace=tmp_path/"job";workspace.mkdir()
    with pytest.raises(ValueError):
        import_sequence(payload,workspace)
    assert not list(workspace.glob("source-*")) and not list(workspace.glob("frame-*"))


def test_shared_pyav_reader_enforces_consumer_pixel_limit_before_raster_conversion(tmp_path):
    from pathlib import Path
    from screen_selector.capture.application.temporal_reader import (PyAvVideoTemporalFrameReader,ResolvedFrameSource,
        TemporalInputSnapshot,TemporalInputEntry,TemporalReadSpec)
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef
    payload,_frames=video_payload(tmp_path)
    source=payload["sources"][0]
    class Resolver:
        def resolve(self,ref):
            return ResolvedFrameSource(Path(source["path"]),ref.asset_revision_id,"video_file")
    reader=PyAvVideoTemporalFrameReader(Resolver(),max_pixels=100)
    snapshot=TemporalInputSnapshot("limit",(TemporalInputEntry(0,SourceFrameRef("asset","r1",0)),))
    try:
        reader.open(TemporalReadSpec(snapshot,reader.implementation_id))
        packet=reader.read_next()
        assert not packet.has_image and "pixel limit" in packet.gap.message
    finally:
        reader.close("test")
    assert reader._container is None


def test_sequence_failed_reader_open_drains_container_and_owned_pins(tmp_path,monkeypatch):
    from screen_selector.capture.application import temporal_reader
    payload,_frames=video_payload(tmp_path)
    instances=[]
    class FailingOpen(temporal_reader.PyAvVideoTemporalFrameReader):
        def open(self,spec):
            super().open(spec)
            instances.append(self)
            raise RuntimeError("injected failure after native open")
    monkeypatch.setattr(temporal_reader,"PyAvVideoTemporalFrameReader",FailingOpen)
    workspace=tmp_path/"job";workspace.mkdir()
    with pytest.raises(RuntimeError,match="after native open"):
        import_sequence(payload,workspace)
    assert instances and instances[0]._container is None
    assert not list(workspace.glob("source-*"))


def test_source_alias_cannot_bypass_its_own_capture_fingerprint(tmp_path):
    payload=sequence_payload(tmp_path)
    alias={**payload["sources"][0],"asset_id":"alias","fingerprint_digest":"f"*64}
    payload["sources"].append(alias)
    payload["entries"].append({"source_frame_ref":{"asset_id":"alias","asset_revision_id":"r1","source_frame_ordinal":0}})
    workspace=tmp_path/"job";workspace.mkdir()
    with pytest.raises(ValueError,match="fingerprint"):
        import_sequence(payload,workspace)
    assert not list(workspace.glob("source-*"))
    assert Path(alias["path"]).exists()


def test_target_import_rejects_oversized_png_header_and_non_svg_or_entity_document(tmp_path):
    from vision.calibration.target_documents import target_manifest
    def chunk(kind,data):
        return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
    raw=b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",6000,6000,8,0,0,0,0))
    raw+=chunk(b"tEXt",b"screph.calibration.target\x00"+json.dumps(target_manifest(TargetSpec())).encode())+chunk(b"IEND",b"")
    path=tmp_path/"large.png";path.write_bytes(raw)
    with pytest.raises(ValueError,match="dimensions"):
        import_target_document(path)
    svg=tmp_path/"fake.svg"
    svg.write_text('<wrong xmlns="http://www.w3.org/2000/svg"><metadata>{}</metadata></wrong>')
    with pytest.raises(ValueError,match="SVG"):
        import_target_document(svg)
    svg.write_text('<!DOCTYPE svg [<!ENTITY x "foo">]><svg xmlns="http://www.w3.org/2000/svg"><metadata>&x;</metadata></svg>')
    with pytest.raises(ValueError,match="entities"):
        import_target_document(svg)


def test_export_rejects_footer_that_would_exceed_raster_budget(tmp_path,monkeypatch):
    from vision.calibration import target_documents
    monkeypatch.setattr(target_documents,"MAX_PIXELS",1200*960)
    with pytest.raises(ValueError,match="ruler"):
        save_target_document(tmp_path/"target.png",TargetSpec(columns=7,rows=5,metric=True,square_size=20))
