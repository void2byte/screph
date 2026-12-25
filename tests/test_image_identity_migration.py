"""One-way migration of stored PNG identities to pixel identities (ADR-050)."""

from copy import deepcopy
import hashlib
from types import SimpleNamespace

from PySide6.QtGui import QColor, QImage

from screen_selector.selector.persistence.image_identity_migration import (
    migrate_project_image_identities, needs_image_identity_migration,
)
from screen_selector.selector.persistence.project_cv_store import qimage_to_png_bytes
from screen_selector.selector.persistence.source_material_identity import (
    IMAGE_IDENTITY_SCHEME, decode_source_material, image_identity,
)

FRAME_REF = "asset_a@rev_a:0"


def _image(seed, width=10, height=8):
    """Translucent pixels: premultiplied and RGB32 encodings differ from RGBA8888."""
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    for y in range(height):
        for x in range(width):
            image.setPixelColor(x, y, QColor((seed + x * 29) % 256, (seed * 3 + y * 41) % 256,
                                             (x * y * 7) % 256, 3 + (x + y) % 5))
    return image


def _legacy(image, fmt=QImage.Format.Format_RGBA8888):
    """PNG identity of a decoded image as Screph computed it before ADR-050."""
    return hashlib.sha256(qimage_to_png_bytes(image.convertToFormat(fmt))).hexdigest()


def _project(tmp_path):
    frame_path = tmp_path / "frames" / "frame_a.png"
    frame_path.parent.mkdir()
    frame_path.write_bytes(qimage_to_png_bytes(_image(11), png_quality=100))
    frame = decode_source_material(frame_path.read_bytes())
    material_path = tmp_path / "project_artifacts" / "context" / "material.png"
    material_path.parent.mkdir(parents=True)
    material_path.write_bytes(qimage_to_png_bytes(_image(90), png_quality=50))
    material = decode_source_material(material_path.read_bytes())
    material_file_sha = hashlib.sha256(material_path.read_bytes()).hexdigest()
    legacy_frame, legacy_material = _legacy(frame), _legacy(material)
    foreign = _legacy(decode_source_material(qimage_to_png_bytes(_image(200))))
    timeline = SimpleNamespace(clips=[{
        "source_kind": "image_file", "frame_count": 1, "asset_id": "asset_a",
        "asset_revision_id": "rev_a", "source_start_frame": 0, "source_path": str(frame_path),
    }])
    imported = {"source_image_sha256": legacy_frame, "geometry_source_sha256": legacy_frame,
                "preview_image_sha256": legacy_material}
    payload = {
        "json_role": "canonical_project",
        "source_images": [{
            "id": "material", "path": "project_artifacts/context/material.png",
            "sha256": material_file_sha, "preview_image_sha256": legacy_material,
            "preview_image_metadata": {"dots_per_meter_x": 3780, "dots_per_meter_y": 3780},
        }],
        "gui_elements": [
            {"id": "proved", "properties": {
                "geometry_source_frame_ref": FRAME_REF,
                "geometry_source_sha256": legacy_frame,
                "geometry_source_revision": legacy_frame,
                "cv_compute_binding": {"source_sha256": "sha256:" + legacy_frame},
                "cv_compute_lifecycle": {"intent": {"source_identity": legacy_frame}},
                "project_import": deepcopy(imported),
            }, "geometry": {"source": {"revision": legacy_frame}}},
            {"id": "unproved", "properties": {
                "geometry_source_frame_ref": FRAME_REF, "geometry_source_sha256": foreign,
            }},
        ],
        "project_import": deepcopy(imported),
    }
    return SimpleNamespace(payload=payload, timeline=timeline, frame=frame, material=material,
                           material_file_sha=material_file_sha, legacy_frame=legacy_frame,
                           legacy_material=legacy_material, foreign=foreign, imported=imported)


def test_proved_png_identities_become_pixel_identities(tmp_path):
    project = _project(tmp_path)
    payload = project.payload
    assert needs_image_identity_migration(payload)

    report = migrate_project_image_identities(payload, project_dir=tmp_path,
                                              timeline_state=project.timeline, workers=2)

    frame_identity, material_identity = image_identity(project.frame), image_identity(project.material)
    assert frame_identity != project.legacy_frame and material_identity != project.legacy_material
    proved = payload["gui_elements"][0]
    properties = proved["properties"]
    assert properties["geometry_source_sha256"] == frame_identity
    assert properties["geometry_source_revision"] == frame_identity
    assert properties["cv_compute_binding"]["source_sha256"] == "sha256:" + frame_identity
    assert properties["cv_compute_lifecycle"]["intent"]["source_identity"] == frame_identity
    assert proved["geometry"]["source"]["revision"] == frame_identity
    # Historical evidence keeps what it recorded.
    assert properties["project_import"] == project.imported
    assert payload["project_import"] == project.imported
    row = payload["source_images"][0]
    assert row["preview_image_sha256"] == material_identity
    assert row["sha256"] == project.material_file_sha
    assert "preview_image_metadata" not in row
    # A value that never was the PNG identity of its frame stays and is reported.
    assert payload["gui_elements"][1]["properties"]["geometry_source_sha256"] == project.foreign
    assert report.unmapped_count == 1
    assert [(item["value"], item["reason"]) for item in report.unmapped] == [(project.foreign, "not_proved")]
    assert report.unmapped[0]["sources"] == [["frame", FRAME_REF]]
    assert report.mapped_values == 2 and report.replaced_fields == 6
    assert report.decoded_images == 2 and report.png_encodes >= 1
    assert payload["image_identity_scheme"] == IMAGE_IDENTITY_SCHEME
    assert report.to_dict()["scheme"] == IMAGE_IDENTITY_SCHEME

    migrated = deepcopy(payload)
    assert not needs_image_identity_migration(payload)
    assert migrate_project_image_identities(payload, project_dir=tmp_path,
                                            timeline_state=project.timeline) is None
    assert payload == migrated


def test_legacy_premultiplied_png_identity_of_a_frame_is_proved(tmp_path):
    project = _project(tmp_path)
    premultiplied = _legacy(project.frame, QImage.Format.Format_ARGB32_Premultiplied)
    assert premultiplied != project.legacy_frame
    properties = project.payload["gui_elements"][1]["properties"]
    properties["geometry_source_sha256"] = premultiplied
    properties["cv_compute_binding"] = {"source_sha256": "sha256:" + premultiplied}

    report = migrate_project_image_identities(project.payload, project_dir=tmp_path,
                                              timeline_state=project.timeline, workers=1)

    identity = image_identity(project.frame)
    assert properties["geometry_source_sha256"] == identity
    assert properties["cv_compute_binding"]["source_sha256"] == "sha256:" + identity
    assert report.unmapped == [] and report.unmapped_count == 0


def test_value_of_a_frame_outside_the_timeline_is_reported(tmp_path):
    project = _project(tmp_path)
    properties = project.payload["gui_elements"][1]["properties"]
    properties["geometry_source_frame_ref"] = "asset_missing@rev:0"
    elsewhere = _legacy(project.material, QImage.Format.Format_RGB32)
    properties["geometry_source_sha256"] = elsewhere

    report = migrate_project_image_identities(project.payload, project_dir=tmp_path,
                                              timeline_state=project.timeline, workers=1)

    assert properties["geometry_source_sha256"] == elsewhere
    assert [(item["value"], item["reason"], item["errors"]) for item in report.unmapped] == [
        (elsewhere, "not_proved", ["frame_not_in_timeline"])]


_SCRIPT_KEYS = frozenset({
    "geometry_source_sha256", "geometry_source_revision", "source_sha256", "source_identity",
    "from_source_sha256", "source_image_sha256", "source_image_hash", "preview_image_sha256",
    "canonical_source_sha256",
})


def _legacify(node, mapping, parent=""):
    """Put pre-ADR-050 values where the migration looks for identities."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("project_import", "import_origins", "metadata"):
                continue
            if isinstance(value, str) and (key in _SCRIPT_KEYS or (key == "revision" and parent == "source")):
                digest = value.removeprefix("sha256:")
                if digest in mapping:
                    node[key] = value.replace(digest, mapping[digest])
            else:
                _legacify(value, mapping, key)
    elif isinstance(node, list):
        for value in node:
            _legacify(value, mapping, parent)


def test_command_migrates_a_copy_in_its_json_format_and_reopens_it(tmp_path, qapp, capsys):
    """scripts/dev/migrate_project_image_identity.py on a project built in tmp_path only."""
    import importlib.util
    import json
    from pathlib import Path

    from screen_selector.selector.persistence.project_merge.contracts import MergeInput
    from screen_selector.selector.persistence.project_merge.service import (
        plan_project_merge, publish_project_merge,
    )
    from tests.test_selector_project_merge import source_project

    first = source_project(tmp_path, "first", "red", with_binding=True)
    second = source_project(tmp_path, "second", "blue")
    path = tmp_path / "merged" / "project.json"
    publish_project_merge(plan_project_merge([MergeInput(first, "First"), MergeInput(second, "Second")],
                                             path, project_name="Two frames"))
    current = path.read_bytes()
    payload = json.loads(current)
    assert payload["image_identity_scheme"] == IMAGE_IDENTITY_SCHEME
    mapping = {}
    for row in payload["source_images"]:
        if row.get("preview_image_sha256"):
            material = decode_source_material((path.parent / row["path"]).read_bytes(),
                                              image_identity_sha256=row["preview_image_sha256"])
            # Capture hashed RGB32 in earlier versions. The RGBA8888 PNG identity
            # of these fixtures equals the material file SHA, which the
            # migration never rewrites.
            mapping[row["preview_image_sha256"]] = _legacy(material, QImage.Format.Format_RGB32)
    file_shas = {row["sha256"] for row in payload["source_images"]}
    assert len(set(mapping.values())) == 2 and not file_shas & set(mapping.values())
    _legacify(payload, mapping)
    del payload["image_identity_scheme"]
    legacy = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    assert legacy != current
    path.write_bytes(legacy)

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "migrate_project_image_identity", root / "scripts" / "dev" / "migrate_project_image_identity.py")
    command = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(command)

    capsys.readouterr()
    assert command.main([str(path), "--dry-run"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["status"] == "dry_run" and dry["json_layout"] == "compact"
    assert dry["mapped_values"] == 2 and dry["unmapped_count"] == 0
    assert path.read_bytes() == legacy

    backup = tmp_path / "backup" / "project.json"
    assert command.main([str(path), "--backup", str(backup)]) == 0
    migrated = json.loads(capsys.readouterr().out)
    assert migrated["status"] == "migrated" and migrated["reopened"]["errors"] == 0
    assert backup.read_bytes() == legacy
    written = path.read_bytes()
    assert written == json.dumps(json.loads(written), ensure_ascii=False, allow_nan=False,
                                 separators=(",", ":")).encode("utf-8")  # same layout
    # Every proved value is back to the pixel identity the merge wrote.
    assert json.loads(written) == json.loads(current)

    assert command.main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "already_migrated"


def test_value_equal_to_a_material_file_sha_is_kept_and_reported(tmp_path):
    """A save at maximum compression makes a frame's PNG identity equal to a file SHA."""
    project = _project(tmp_path)
    element = project.payload["gui_elements"][0]["properties"]
    element["geometry_source_sha256"] = project.material_file_sha
    element["geometry_source_revision"] = project.material_file_sha
    report = migrate_project_image_identities(project.payload, project_dir=tmp_path,
                                              timeline_state=project.timeline)
    assert report.file_sha_values_kept == 1
    assert report.to_dict()["file_sha_values_kept"] == 1
    assert element["geometry_source_sha256"] == project.material_file_sha
    assert project.payload["source_images"][0]["sha256"] == project.material_file_sha
