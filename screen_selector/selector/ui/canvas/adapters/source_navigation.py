"""Explicit navigation to the full source of an authored object."""

from ui_common import notifications

from pathlib import Path

from dataclasses import dataclass, replace

from PySide6.QtCore import QCoreApplication, QObject, QTimer
from PySide6.QtWidgets import QFileDialog, QScrollArea

from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.persistence.source_material_identity import (
    SourceMaterialIdentityError, read_verified_source_material,
    source_material_matches_image,
)
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    report_block,
    source_affinity,
)


def navigate_object_source(controller, kind, identifier, on_ready) -> bool:
    """Handle an external selection which needs an exact timeline source.

    False means selection can continue immediately. True means navigation is
    pending or rejected; no geometry is selected on the previous screenshot.
    """
    navigator = getattr(controller, "_object_source_navigation", None)
    if navigator is None:
        items = controller.elements_cache if kind == "element" else controller.features_cache
        if not identifier or not _binding(items.get(identifier))[1]:
            return False
        navigator = ObjectSourceNavigation(controller)
        controller._object_source_navigation = navigator
    return navigator.request(kind, identifier, on_ready)


def _binding(item):
    properties = getattr(item, "properties", {}) or {}
    return (
        str(properties.get("geometry_source_ref") or ""),
        str(properties.get("geometry_source_frame_ref") or ""),
        str(properties.get("geometry_source_sha256")
            or properties.get("geometry_source_revision") or "").removeprefix("sha256:"),
    )


def _matches_bound_image(canvas, source, binding):
    material_ref, frame_ref, digest = binding
    if not digest or source is None:
        return False
    if source.context.source_image_sha256.removeprefix("sha256:") == digest:
        return True
    # Save may re-encode the frame as PNG. A different encoded-file hash is
    # admitted only by verifying those exact bytes and comparing decoded pixels;
    # the durable object/CV provenance remains unchanged.
    if not material_ref or material_ref == frame_ref.rpartition(":")[0]:
        return False
    path = Path(material_ref)
    if not path.is_absolute():
        data = canvas.data_manager
        project = str(getattr(canvas.main_window_logic, "current_project_path", "") or data.current_project_dir or "")
        if not project:   # a project without a name of its own lives in the autosave directory
            return False
        root = Path(project)
        # A later save may have moved the picture; the document knows where it is now.
        moved = next((row["path"] for row in data.get_current_capture_context().get("source_images") or ()
                      if row.get("sha256") == digest and row.get("path")), path)
        path = (root if root.is_dir() else root.parent) / moved
    try:
        encoded = read_verified_source_material(path, file_sha256=digest)
        return source_material_matches_image(encoded, source.image)
    except (OSError, SourceMaterialIdentityError):
        return False


def _present_verified_binding(canvas, source, binding):
    material_ref, _frame_ref, digest = binding
    if source.context.source_image_sha256.removeprefix("sha256:") != digest:
        # The already verified saved representation is the geometry source.
        # Publish its identity through Canvas so visibility/edit guards remain
        # exact token comparisons, rather than introducing digest aliases.
        canvas.set_image_source(source.with_context(replace(source.context,
            source_image_ref=material_ref, source_image_sha256=digest)))


@dataclass(frozen=True)
class _SourceSelection:
    kind: str
    identifier: str
    item: object
    binding: tuple[str, str, str]
    project_generation: int
    manager: object
    timeline_id: str
    timeline_revision: int
    source_generation: int
    frame_index: int
    on_ready: object


class ObjectSourceNavigation(QObject):
    """Transient selection continuation owned by the existing Canvas."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.pending = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(15000)
        self.timer.timeout.connect(self._expired)
        canvas.source_image_changed.connect(self._source_changed)
        canvas.project_data_loaded.connect(self.cancel)
        canvas.selection_subject_changed.connect(self.cancel)

    def cancel(self, *_args):
        self.pending = None
        self.timer.stop()

    def _blocked(self, text):
        self.cancel()
        report_block(self.canvas, text)
        return True

    def request(self, kind, identifier, on_ready):
        self.cancel()
        items = self.canvas.elements_cache if kind == "element" else self.canvas.features_cache
        item = items.get(identifier)
        if item is None:
            return False
        binding = _binding(item)
        material_ref, frame_ref, digest = binding
        if not frame_ref:
            # Standalone images retain their explicit Open Source action. A
            # missing frame identity never authorizes guessing a timeline frame.
            return False
        # Save publishes geometry_source_ref as a material path, while the
        # durable frame ref continues to identify its Capture asset/revision.
        timeline_ref, separator, ordinal = frame_ref.rpartition(":")
        source = self.canvas.image_source
        capture = getattr(self.canvas.main_window_logic, "screen_capture_widget", None)
        active_group = next((group for group in capture.controller.get_clip_groups()
                             if group["group_id"] == capture.controller.active_clip_group_id), None) if capture is not None else None
        source_matches = (source is not None and source.source_ref in {material_ref, timeline_ref}
                          and source.frame_ref == frame_ref
                          and _matches_bound_image(self.canvas, source, binding))
        if source_matches and active_group is None:
            _present_verified_binding(self.canvas, source, binding)
            return False
        if capture is None:
            return self._blocked(self.tr("Таймлайн источника объекта недоступен."))
        state = capture.controller.recording_state()
        busy = state in {"starting", "recording", "paused", "stopping"} or capture.is_media_import_pending()
        if busy and not source_matches:
            return self._blocked(self.tr("Дождитесь окончания записи или импорта, чтобы перейти к кадру объекта."))
        from screen_selector.capture.domain.temporal_identity import SourceFrameRef

        try:
            asset, at, revision = timeline_ref.rpartition("@")
            if not separator or not at or not digest:
                raise ValueError("Object has no exact timeline binding")
            ref = SourceFrameRef(asset, revision, int(ordinal))
            manager = capture.controller.model.frame_manager
            mapping = manager.timeline_mapping_service()
            placements = mapping.project_source_ref(ref)
        except (ValueError, LookupError, TypeError):
            return self._blocked(self.tr("Привязка объекта к исходному кадру недоступна."))
        if not placements:
            return self._blocked(self.tr("Исходный кадр объекта отсутствует в текущем таймлайне."))
        if active_group is not None:
            grouped = [p for p in placements if p.clip_id in active_group["member_clip_ids"]]
            if grouped:
                placements = grouped
        current = [p for p in placements if p.timeline_frame_index == manager.current_frame]
        if len(placements) > 1 and not current:
            return self._blocked(self.tr("Исходный кадр встречается в таймлайне несколько раз. Выберите нужный кадр и повторите выбор объекта."))
        placement = current[0] if current else placements[0]
        if current and source_matches:
            _present_verified_binding(self.canvas, source, binding)
            return False
        if busy:
            return self._blocked(self.tr("Дождитесь окончания записи или импорта, чтобы перейти к кадру объекта."))
        self.pending = _SourceSelection(
            kind, identifier, item, binding, self.canvas._project_generation,
            manager, mapping.timeline_id, mapping.timeline_revision,
            manager.external_source_generation, placement.timeline_frame_index, on_ready,
        )
        self.timer.start()
        if current:
            if not capture.show_current_frame():
                return self._blocked(self.tr("Не удалось показать исходный кадр объекта."))
        else:
            capture.go_to_frame(placement.timeline_frame_index)
        return True

    def _source_changed(self, source):
        pending = self.pending
        if pending is None:
            return
        canvas = self.canvas
        capture = getattr(canvas.main_window_logic, "screen_capture_widget", None)
        manager = capture.controller.model.frame_manager if capture is not None else None
        items = canvas.elements_cache if pending.kind == "element" else canvas.features_cache
        if (canvas._project_generation != pending.project_generation
                or manager is not pending.manager or items.get(pending.identifier) is not pending.item
                or _binding(pending.item) != pending.binding
                or manager.timeline_id != pending.timeline_id
                or manager.timeline_revision != pending.timeline_revision
                or manager.external_source_generation != pending.source_generation
                or manager.current_frame != pending.frame_index):
            self.cancel()
            return
        _material_ref, frame_ref, digest = pending.binding
        timeline_ref = frame_ref.rpartition(":")[0]
        if (source is None or source.source_ref != timeline_ref or source.frame_ref != frame_ref
                or not _matches_bound_image(canvas, source, pending.binding)):
            self._blocked(self.tr("Источник изменился во время перехода. Повторите выбор объекта."))
            return
        self.cancel()
        _present_verified_binding(canvas, source, pending.binding)
        pending.on_ready()

    def _expired(self):
        self._blocked(self.tr("Исходный кадр ещё не загружен. Повторите выбор объекта после загрузки."))


def open_object_source(controller, item, *, exact_material=False):
    if exact_material or source_affinity(controller, item) != "current":
        generation = controller._project_generation
        binding = _binding(item)
        properties = getattr(item, "properties", {}) or {}
        digest = str(
            properties.get("geometry_source_sha256")
            or properties.get("geometry_source_revision")
            or ""
        ).removeprefix("sha256:")
        ref = str(properties.get("geometry_source_ref") or "")
        path = Path(ref) if ref else None
        project = str(
            getattr(controller.main_window_logic, "current_project_path", "") or ""
        )
        if path is not None and not path.is_absolute() and project:
            root = Path(project)
            path = (root if root.is_dir() else root.parent) / path
        if path is None or not path.is_file():
            if exact_material:
                # The map selected a particular material, even if a copy has identical pixels.
                return False
            selected, _ = QFileDialog.getOpenFileName(
                controller.view,
                QCoreApplication.translate(
                    "CanvasAuthoring", "Укажите исходное изображение области"
                ),
                "",
                QCoreApplication.translate(
                    "CanvasAuthoring",
                    "Изображения (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff)",
                ),
            )
            if not selected:
                return False
            path = Path(selected)
        from screen_selector.cv.image_artifacts.qt import load_qimage

        try:
            image = load_qimage(path, verify=True)
        except (OSError, ValueError):
            return False
        actual = (
            controller.data_manager.build_capture_context(base_image=image)
            if not image.isNull()
            else {}
        )
        actual_digest = str(
            actual.get("source_image_hash") or actual.get("source_image_sha256") or ""
        ).removeprefix("sha256:")
        if not digest or actual_digest != digest:
            notifications.warning(
                controller.view,
                QCoreApplication.translate("CanvasAuthoring", "Исходное изображение"),
                QCoreApplication.translate(
                    "CanvasAuthoring",
                    "Изображение не совпадает с источником области. Геометрия не изменена.",
                ),
            )
            return False
        if generation != controller._project_generation or binding != _binding(item):
            return False
        source_ref = ref if exact_material else str(path)
        context = CanvasImageContext.from_capture_context(
            {
                **actual,
                "source_image_ref": source_ref,
                "source_image_sha256": digest,
            },
            image_size_px={"w": image.width(), "h": image.height()},
        )
        controller.set_image_source(
            CanvasImageSource(
                image=image,
                context=context,
                source_ref=source_ref,
                frame_ref=str(properties.get("geometry_source_frame_ref") or ""),
            )
        )
    geometry = getattr(item, "geometry_v1", None)
    if geometry is None:
        geometry = getattr(getattr(item, "geometry", None), "geometry_v1", None)
    if geometry is not None:
        bounds = geometry.bounds
        center_x, center_y = (bounds.left + bounds.right) / 2, (
            bounds.top + bounds.bottom
        ) / 2
    else:
        point = getattr(item, "point", None) or getattr(item, "target_point", None)
        center_x, center_y = (point.x, point.y) if point is not None else (0, 0)
    scroll_to_point(controller, center_x, center_y)
    controller.update_view()
    return True


def scroll_to_point(controller, x, y):
    parent = controller.view.parentWidget()
    while parent is not None and not isinstance(parent, QScrollArea):
        parent = parent.parentWidget()
    if parent is not None:
        scale = float(controller.view.scale_factor)
        parent.ensureVisible(int(x * scale), int(y * scale), 80, 80)
