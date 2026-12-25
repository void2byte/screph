"""Inert archive of reviewed owner geometry, never a replayable action request."""
from hashlib import sha256
import json
from pathlib import Path

from application_test_lab.recorded_agent_demo.contracts import (
    MAX_BYTES, RecordedAgentReply, validate_reply_projection, validate_inputs,
)

FORMAT = "screph.intro-film-annotation-recording.v1"
MANIFEST_FORMAT = "screph.intro-film-annotation-manifest.v1"
RECORDING_ID = "film-banana-people"
REPLY_FORMAT = "screph.intro-film-annotation-proposal-reply.v1"


def validate_annotation_reply(reply, *, entry):
    validate_reply_projection(reply, recording_id=RECORDING_ID, entry=entry, expected_format=REPLY_FORMAT)
    if reply["origin_receipt"]["status"] != "awaiting_confirmation":
        raise ValueError("Annotation origin must preserve the actual awaiting_confirmation result")
    if reply["prompt"] != "Выдели бананы и людей":
        raise ValueError("Annotation prompt changed")
    return reply


def relative_file(root, filename):
    if not isinstance(filename, str) or "\\" in filename or ":" in filename:
        raise ValueError("Annotation artifact path is invalid")
    rel = Path(filename)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise ValueError("Annotation artifact must stay in its archive")
    requested = root / rel
    path = requested.resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file() or requested.is_symlink():
        raise ValueError("Annotation artifact escaped its archive")
    return path


def inert_regions(serialized):
    result = []
    for row in serialized:
        props = row["properties"]["agent_region"]
        result.append({"id": str(row["id"]), "name": row["name"],
            "geometry": {key: value for key, value in row["geometry"].items() if key != "source"},
            "purpose": props["purpose"], "class_label": props["class_label"]})
    return result


def validate_regions(rows, size):
    from screen_selector.selector.domain.geometry import GeometryV1
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100 or len({row.get("id") for row in rows}) != len(rows):
        raise ValueError("Annotation archive needs a bounded unique owner region list")
    kinds = set()
    for row in rows:
        if set(row) != {"id", "name", "geometry", "purpose", "class_label"}:
            raise ValueError("Annotation regions must be inert geometry only")
        if not isinstance(row["id"], str) or not row["id"] or row["purpose"] not in {"element", "selection_area", "dataset_area"}:
            raise ValueError("Annotation owner identity is invalid")
        label = row["class_label"]
        if not isinstance(label, str) or len(label) > 256:
            raise ValueError("Annotation class is invalid")
        if label.casefold().strip() in {"банан", "бананы", "banana", "bananas"}: kinds.add("banana")
        elif label.casefold().strip() in {"человек", "люди", "person", "people", "human"}: kinds.add("person")
        else: raise ValueError("Annotation proposal contains an unrequested class")
        geometry = GeometryV1.from_payload(row["geometry"])
        box = geometry.bounds
        if geometry.kind.value != "rect" or not (0 <= box.left < box.right <= size[0] and 0 <= box.top < box.bottom <= size[1]):
            raise ValueError("Annotation box is outside the original pixels")
    if kinds != {"banana", "person"}:
        raise ValueError("Annotation must contain both requested classes")


def verify_inputs(inputs, root):
    validate_inputs(inputs)
    for row in inputs:
        path = relative_file(root, row["file"])
        if path.stat().st_size != row["size_bytes"] or sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Recording input changed after publication")


def verify_document(document, root):
    if not isinstance(document, dict) or set(document) != {"format", "reply", "source_size", "regions", "owner_receipt", "project"} or document["format"] != FORMAT:
        raise ValueError("Unknown annotation recording format")
    reply = document["reply"]
    validate_annotation_reply(reply, entry=reply)
    verify_inputs(reply["inputs"], root)
    size = document["source_size"]
    if not isinstance(size, list) or len(size) != 2 or any(type(n) is not int or n <= 0 for n in size):
        raise ValueError("Invalid original pixel dimensions")
    validate_regions(document["regions"], size)
    receipt = document["owner_receipt"]
    if (not isinstance(receipt, dict) or set(receipt) != {"kind", "status", "created_ids", "count", "reviewed"}
            or receipt["kind"] != "canvas.create_regions" or receipt["status"] != "applied"
            or receipt["reviewed"] is not True or receipt["created_ids"] != [row["id"] for row in document["regions"]]
            or type(receipt["count"]) is not int or receipt["count"] != len(document["regions"])):
        raise ValueError("No exact owner-applied annotation receipt")
    project = document["project"]
    if not isinstance(project, dict) or set(project) != {"entry_file", "canonical_file", "canonical_sha256", "pixel_sha256", "files"}:
        raise ValueError("Invalid annotation project archive")
    files = project["files"]
    if not isinstance(files, list) or not 1 <= len(files) <= 512:
        raise ValueError("Invalid bounded project file list")
    names = set()
    total = 0
    for row in files:
        if not isinstance(row, dict) or set(row) != {"file", "sha256", "size_bytes"} or row["file"] in names:
            raise ValueError("Invalid immutable project file receipt")
        path = relative_file(root, row["file"])
        if type(row["size_bytes"]) is not int or not 0 <= row["size_bytes"] <= 50_000_000:
            raise ValueError("Invalid project file size")
        total += row["size_bytes"]
        if total > 64_000_000 or path.stat().st_size != row["size_bytes"] or sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Annotation project changed")
        names.add(row["file"])
    if not {project["entry_file"], project["canonical_file"]} <= names:
        raise ValueError("Project entry points are outside the immutable closure")
    canonical = relative_file(root, project["canonical_file"])
    if sha256(canonical.read_bytes()).hexdigest() != project["canonical_sha256"]:
        raise ValueError("Annotation canonical project changed")
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    from application_test_lab.guided_tour.recording import image_digest
    from PySide6.QtGui import QImage
    package = ProjectPackageReader().read(str(relative_file(root, project["entry_file"])))
    if not package.ok or package.payload.get("json_role") != "canonical_project":
        raise ValueError("Annotation archive is not a canonical owner project")
    ids = receipt["created_ids"]
    by_id = {str(row["id"]): row for row in package.payload["gui_elements"]}
    if any(identity not in by_id for identity in ids) or inert_regions([by_id[identity] for identity in ids]) != document["regions"]:
        raise ValueError("Saved owner geometry differs from the applied boxes")
    source = QImage(str(Path(package.project_dir) / package.base_screenshot_rel_path))
    if source.isNull() or [source.width(), source.height()] != size or image_digest(source) != project["pixel_sha256"]:
        raise ValueError("Saved annotation source pixels changed")
    return document


def load_annotation(root):
    root = Path(root).resolve(strict=True)
    raw = (root / "manifest.json").read_bytes()
    if len(raw) > MAX_BYTES: raise ValueError("Annotation manifest exceeds bound")
    manifest = json.loads(raw)
    if set(manifest) != {"format", "file", "sha256", "size_bytes"} or manifest["format"] != MANIFEST_FORMAT:
        raise ValueError("Unknown annotation manifest")
    path = relative_file(root, manifest["file"])
    if path.stat().st_size > MAX_BYTES: raise ValueError("Annotation recording exceeds bound")
    data = path.read_bytes()
    digest = sha256(data).hexdigest()
    if len(data) != manifest["size_bytes"] or digest != manifest["sha256"]:
        raise ValueError("Annotation recording integrity mismatch")
    document = verify_document(json.loads(data), root)
    row = document["reply"]
    reply = RecordedAgentReply(RECORDING_ID, row["prompt"], row["answer"], row["provenance"],
                               tuple(row["inputs"]), row["origin_receipt"], digest)
    return reply, document
