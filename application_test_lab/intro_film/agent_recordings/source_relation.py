"""Read-only content equivalence; never rebase an old Capture identity."""
from hashlib import sha256
from pathlib import Path


def source_attachment_relation(source, frame, project_path, project_sha256):
    from PySide6.QtGui import QImage
    from project_core.storage import ArtifactStore
    from screen_selector.selector.persistence.project_location import read_project_document, safe_project_path
    from application_test_lab.guided_tour.recording import image_digest

    source_data = source.path.read_bytes()
    if sha256(source_data).hexdigest() != source.sha256 or frame["sha256"] != source.sha256:
        raise ValueError("Recording source bytes differ from the native frame receipt")
    image = QImage.fromData(source_data)
    size = (source.width, source.height)
    if image.isNull() or (image.width(), image.height()) != size:
        raise ValueError("Recording source dimensions differ from the native input")

    canonical = safe_project_path(project_path)
    document, digest = read_project_document(canonical)
    if digest != project_sha256:
        raise ValueError("Native canonical project changed during source verification")
    matches = [row for row in document["source_images"]
               if row["sha256"] == frame["source_image_sha256"]]
    if len(matches) != 1:
        raise ValueError("Native CV source must identify one saved source image")
    native = matches[0]
    root = safe_project_path(canonical.parent / document["artifact_root"])
    if not root.is_relative_to(canonical.parent):
        raise ValueError("Native source artifact root escapes its canonical project")
    path = safe_project_path(ArtifactStore(root).resolve_ref(native["artifact_ref"]))
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Native source artifact is missing or exceeds its bound")
    data = path.read_bytes()
    if sha256(data).hexdigest() != native["sha256"]:
        raise ValueError("Native source artifact bytes changed")
    native_image = QImage.fromData(data)
    if (native_image.isNull() or (native_image.width(), native_image.height()) != size
            or native["size_px"] != {"w": size[0], "h": size[1]}):
        raise ValueError("Native source artifact dimensions differ from the recording image")
    pixels = image_digest(image)
    if image_digest(native_image) != pixels:
        raise ValueError("Native CV source pixels differ from the recording image")
    return {"input_file": "inputs/" + source.path.name, "rgba_sha256": pixels,
        "relation": "The attached PNG copies the native input bytes (source_sha256/source_size). "
            "Its decoded RGBA pixels and dimensions match the saved CV source artifact "
            "(source_image_sha256). source_ref/frame_ref identify the historical accepted CV run. "
            "Fresh Capture import creates a separate attachment source identity; IDs are not equated. "
            "Before sending, authoring verifies the actual attachment RGBA and dimensions against this PNG. "
            "This content equivalence does not make the historical run current or grant actions."}
