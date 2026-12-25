"""Live ROI owners are authority; durable conversation metadata is navigation only."""
from weakref import WeakValueDictionary

from ..runtime_session import same_history_scope

_windows = WeakValueDictionary()


def register(window):
    _windows[id(window)] = window


def unregister(window):
    _windows.pop(id(window), None)


def focus_session(session_id):
    for window in tuple(_windows.values()):
        if window.store.session_id == session_id:
            window.bring_to_person()
            return True
    return False


def same_roi(left, right):
    return bool(left.get("project_key") and left.get("element_uuid") and
                all(left.get(key) == right.get(key) for key in ("project_key", "element_uuid")))


def with_connected_agent(meta):
    """The conversation service leads the dialogue; a window shows it and never starts a model in it."""
    return meta.get("surface") == "external_agent"


def in_history(current, meta):
    """What the history list shows. Dialogues of an ROI and of connected agents are also opened by this rule."""
    if meta.get("parent_session_id") or not same_history_scope(current, meta):
        return False
    if current.get("category") == "image_processing":
        # The ROI names its project itself: the project path appears with the first save.
        return (meta.get("category") == "image_processing" and
                same_roi(meta.get("roi_target", {}), current.get("roi_target", {})))
    if with_connected_agent(meta) and current.get("surface") not in ("selector", "cv"):
        return False  # The other windows have no part in the project it belongs to.
    if meta.get("category") == "image_processing" or with_connected_agent(meta):
        return meta.get("project_path", "") == current.get("project_path", "")
    return all(meta.get(key, "") == current.get(key, "") for key in ("project_path", "competence"))
