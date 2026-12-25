"""Read-only projection of saved CV subjects through current owner codecs."""

from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class SavedProjectSelection:
    path: str
    project_id: str
    subjects: tuple[dict, ...]
    binding: dict | None


def capture_saved_project_selection(project_path, read_subjects):
    """Capture the selected file identity and its UI projection on one worker."""
    from screen_selector.selector.persistence.current_project_lock import current_project_lock
    from screen_selector.selector.persistence.project_location import safe_project_path
    from ros_integration.project_input import _project_id, read_project_binding

    path = safe_project_path(project_path)
    with current_project_lock(path):
        identity = _project_id(path)
        subjects = tuple(read_subjects(path))
        binding = read_project_binding(path)
        if _project_id(path) != identity:
            raise ValueError("ROS selected project changed")
        return SavedProjectSelection(str(path), identity, subjects, binding)


def list_saved_subjects(project_path):
    from schemas.project_validation import validate_canonical_project_schema
    from screen_selector.selector.persistence.project_geometry_validation import validate_current_project_geometry_payloads
    from screen_selector.selector.persistence.project_location import read_project_document, safe_project_path
    from screen_selector.cv.deferred_binding import PROPERTY_KEY, validate_binding

    project, _digest = read_project_document(safe_project_path(project_path))
    if project.get("json_role") != "canonical_project":
        raise ValueError("ros.cv_saved_project_invalid")
    if (validate_canonical_project_schema(project, max_errors=1)
            or validate_current_project_geometry_payloads(project, max_errors=1)):
        raise ValueError("ros.cv_saved_project_invalid")
    rows = project.get("gui_elements", ())
    identities = Counter(identity for row in rows
                         for identity in {value for value in (row.get("id"), row.get("uuid_val"))
                                          if isinstance(value, str) and value.strip()})
    subjects = []
    for row in rows:
        properties = row.get("properties") or {}
        if PROPERTY_KEY not in properties:
            continue
        try:
            validate_binding(properties[PROPERTY_KEY])
        except ValueError:
            continue
        identity = row.get("id")
        if not isinstance(identity, str) or not identity.strip():
            continue
        if identities[identity] != 1:
            continue
        name = str(row.get("name") or identity)
        subjects.append({"id": identity, "label": name})
    return subjects


def list_saved_subjects_with_code(project_path):
    """Project both object and run lists in the same read-only worker."""
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile
    from screen_selector.selector.persistence.project_location import read_project_document, safe_project_path
    from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery
    from ros_integration.code_subjects import matching_code_subjects

    subjects = list_saved_subjects(project_path)
    project, digest = read_project_document(safe_project_path(project_path))
    if project_cv_delivery_profile(project).mode != "code":
        return subjects
    delivery = load_cv_project_delivery(project_path)
    if digest != delivery.index["canonical_sha256"]:
        raise ValueError("ros_project_changed_during_export")
    sources = delivery.read_source_files()
    for subject in subjects:
        subject["code_subjects"] = matching_code_subjects(project, delivery, sources, subject["id"])
    return subjects
