"""Own only the validated single-photo timeline imported by Canvas.load_project."""
import json
from pathlib import Path

from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
from screen_selector.capture.domain.project_timeline_state import (
    normalize_project_timeline_state, project_timeline_state_path, read_project_timeline_state,
)


def relocate_photo_timeline(canonical, image):
    """Relocate the working sidecar, retaining the recorded timeline/asset identities."""
    state = read_project_timeline_state(canonical)
    if (state is None or state.kind != "media" or state.frame_count != 1
            or state.current_frame != 0 or len(state.sources) != 1
            or state.sources[0].kind != "image_file" or len(state.clips) != 1):
        raise ValueError("Annotation replay requires the recorded single-photo project timeline")
    payload = state.to_dict()
    payload["sources"][0]["path"] = str(image.resolve(strict=True))
    payload["clips"][0]["source_path"] = str(image.resolve(strict=True))
    relocated = normalize_project_timeline_state(payload)
    project_timeline_state_path(canonical).write_text(
        json.dumps(relocated.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return relocated


class OwnedReplayCaptureScope(OwnedPhotoCaptureScope):
    """Reuse exact cleanup guards without preimporting a competing photo source."""
    def load_project(self, entry, state):
        if self.closed or self._requested_path is not None:
            raise RuntimeError("Annotation project Capture scope was already used")
        self._require_idle()
        self._require_empty()
        image = Path(state.sources[0].path).resolve(strict=True)
        if not image.is_relative_to(self.ex.output.resolve()):
            raise ValueError("Annotation project source must belong to the replay working copy")
        accepted = self.ex.canvas.load_project(str(entry))
        self._require_idle()
        specs = self.frames.get_timeline_media_source_specs()
        expected = state.sources[0]
        if (len(specs) != 1 or self.widget.get_frame_count() != 1
                or self.frames.timeline_id != state.timeline_id
                or (specs[0].asset_id, specs[0].asset_revision_id, specs[0].clip_id,
                    Path(specs[0].path).resolve()) !=
                   (expected.asset_id, expected.asset_revision_id, expected.clip_id, image)):
            raise RuntimeError("Canvas did not import the exact recorded project timeline")
        self._requested_path = image
        self._owned_binding = self._binding()
        self._owned_source_settings = self._settings_binding()
        if not accepted:
            raise ValueError("Current Canvas owner could not reopen the annotation project")
        return True
