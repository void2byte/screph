"""Own exactly three synchronous image-file imports in an empty native Capture."""
from pathlib import Path
from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
from screen_selector.capture.domain.external_sources import media_source_spec_from_path, SOURCE_KIND_IMAGE_FILE


class PartsCaptureScope(OwnedPhotoCaptureScope):
    def replace_images(self, paths):
        if self.closed or self._requested_path is not None:
            raise RuntimeError("Parts Capture scope has already been used")
        self._require_idle()
        self._require_empty()
        paths = [Path(value).resolve(strict=True) for value in paths]
        if len(paths) != 3 or any(media_source_spec_from_path(path).kind != SOURCE_KIND_IMAGE_FILE for path in paths):
            raise ValueError("Parts Capture requires exactly three real image files")
        self._requested_path = paths[0]
        accepted = self.source.replace_media_sources([str(path) for path in paths])
        self._owned_source_settings = self._settings_binding()
        specs = self.frames.get_timeline_media_source_specs()
        if (accepted and [Path(spec.path).resolve() for spec in specs] == paths
                and self.widget.get_frame_count() == 3 and not self.source.is_media_update_pending):
            self._owned_binding = self._binding()
            return True
        raise RuntimeError("Capture did not confirm the synchronous three-image import")
