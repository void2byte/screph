"""Optional current/reference inspection in existing Canvas panes."""
from hashlib import sha256
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from screen_selector.selector.domain.canvas_presentation import CanvasArtifactMaterial, CanvasPresentationSpec
from screen_selector.selector.application.canvas.workspace.transaction import CanvasWorkspaceTransaction


class TrialCanvasComparison:
    def __init__(self, owner):
        self.owner = owner
        self.enabled = False
        self._bindings = {}
        self._owned = set()
        self._reference = None
        self._current = None
        self._original_layout = None
        self._original_panes = ()
        self._expected_layout = None
        self._expected_panes = ()

    def _services(self):
        window = self.owner.panel.mw
        workspace = getattr(window, "canvas_workspace", None)
        registry = getattr(window, "canvas_presentation_controller", None)
        service = getattr(window, "canvas_comparison_service", None)
        controller = getattr(window, "canvas_controller", None)
        if any(value is None for value in (workspace, registry, service, controller)):
            raise ValueError(QCoreApplication.translate("self.owner", "Сравнение в Canvas недоступно."))
        return workspace, registry, service, controller

    def set_enabled(self, enabled):
        if not enabled:
            self.clear()
            return
        if self.enabled:
            return
        workspace, registry, service, controller = self._services()
        self._original_layout = workspace.layout_mode
        self._original_panes = tuple(pane.pane_id for pane in workspace.panes())
        self.enabled = True
        try:
            self._ensure_panes(False)
            self.show_current()
        except Exception:
            self.clear()
            raise

    def _ensure_panes(self, reference):
        workspace, registry, service, controller = self._services()
        needed = 3 if reference else 2
        if len(workspace.panes()) < needed:
            layout = "three_pane" if reference else "split_vertical"
            with CanvasWorkspaceTransaction(workspace=workspace, presentation_controller=registry,
                                            operation="frame_trial_comparison_layout") as transaction:
                transaction.set_layout(layout)
                transaction.commit()
            self._expected_layout = workspace.layout_mode
            self._expected_panes = tuple(pane.pane_id for pane in workspace.panes())
            for pane in workspace.panes():
                if pane.pane_id not in self._original_panes:
                    current = registry.assignment(pane.pane_id)
                    self._bindings.setdefault(pane.pane_id, (current, current))
        source_id = registry.SOURCE_PRESENTATION_ID
        previous = registry.assignment("primary")
        binding = self._bindings.get("primary")
        if binding is not None and previous != binding[1]:
            raise ValueError(QCoreApplication.translate(
                "self.owner", "Назначение Canvas изменено. Включите сравнение заново."))
        if previous != source_id:
            service.assign_comparison_panes({"primary": source_id})
        original = self._bindings.get("primary", (previous, ""))[0]
        self._bindings["primary"] = (original, source_id)
        return tuple(pane.pane_id for pane in workspace.panes() if pane.pane_id != "primary")

    def _snapshot(self):
        result = self.owner.selected_result
        if result is None:
            return None
        frame = result.frame
        image = frame.preview_qimg
        if isinstance(image, QImage) and not image.isNull():
            image = image.convertToFormat(QImage.Format.Format_RGBA8888)
            rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
            pixels = rows[:, :image.width() * 4].reshape(image.height(), image.width(), 4)[:, :, [2, 1, 0, 3]]
        elif isinstance(frame.image, np.ndarray) and frame.image.dtype == np.uint8:
            pixels = frame.image
        elif isinstance(frame.mask, np.ndarray) and frame.mask.dtype == np.uint8:
            pixels = frame.mask
        else:
            raise ValueError(QCoreApplication.translate(
                "self.owner", "У результата нет растрового представления для сравнения."))
        if pixels.ndim not in (2, 3) or pixels.ndim == 3 and pixels.shape[2] not in (3, 4) or pixels.nbytes > 16 * 1024 * 1024:
            raise ValueError(QCoreApplication.translate("self.owner", "Растр проверки превышает ограничения Canvas."))
        pixels = np.frombuffer(pixels.tobytes(order="C"), np.uint8).reshape(pixels.shape)
        manifest = self.owner.manifest or {}
        frames = manifest.get("frames", [])
        entry = next((entry for entry in frames if entry["frame_index"] == self.owner.frame_index), frames[0] if len(frames) == 1 else {})
        source = entry.get("source", {})
        recipe = source.get("execution_recipe", {})
        trial = recipe.get("execution_settings", {}).get("frame_trial", {})
        lineage = recipe.get("lineage", {})
        source_ref = lineage.get("canonical_source_ref", "") or str(source.get("source_asset_id", ""))
        metadata = manifest.get("metadata", {})
        generation = metadata.get("draft_generation", getattr(self.owner, "_run_generation", 0))
        input_digest = trial.get("input_sha256")
        if not input_digest:
            input_image = getattr(result, "input_image", None)
            if not isinstance(input_image, np.ndarray):
                raise ValueError(QCoreApplication.translate(
                    "self.owner", "У результата нет подтверждённого входа для сравнения."))
            input_digest = sha256(input_image.tobytes(order="C")).hexdigest()
        return pixels, {"source_ref": source_ref, "run_id": self.owner.run_id, "frame_index": self.owner.frame_index,
                        "roi": trial.get("roi_rect", metadata.get("roi_rect", [])),
                        "input_sha256": input_digest,
                        "recipe_hash": result.recipe_hash, "draft_generation": generation}

    def show_current(self):
        if not self.enabled:
            return False
        current = self._snapshot()
        self._current = current
        panes = self._ensure_panes(self._reference is not None)
        if current is None:
            self._release_pane(panes[0])
        else:
            self._assign(panes[0], current, reference=False)
        if self._reference is not None:
            self._assign(panes[1], self._reference, reference=True)
        self._cleanup()
        return current is not None

    def retain_current(self):
        current = self._snapshot()
        if current is None:
            raise ValueError(QCoreApplication.translate("self.owner", "Сначала рассчитайте текущий результат."))
        self._reference = current
        if not self.enabled:
            self.set_enabled(True)
        else:
            self.show_current()

    def _assign(self, pane, frozen, *, reference):
        workspace, registry, service, controller = self._services()
        pixels, info = frozen
        if any(any(pane not in self._bindings or self._bindings[pane][1] != presentation
                   for pane in registry.assigned_panes(presentation)) for presentation in self._owned):
            raise ValueError(QCoreApplication.translate(
                "self.owner",
                "Пробное представление используется другой областью Canvas. Закройте его перед обновлением сравнения."))
        current = registry.assignment(pane)
        binding = self._bindings.get(pane)
        if binding is not None and current != binding[1]:
            raise ValueError(QCoreApplication.translate(
                "self.owner", "Назначение Canvas изменено. Включите сравнение заново."))
        key = uuid4().hex
        ref = "cv.frame_trial.inspection." + key
        space = "frozen_input:frame_trial:" + key + ":pixels"
        stale = info["draft_generation"] != getattr(self.owner, "_draft_generation", info["draft_generation"])
        provenance = {**info, "material_sha256": sha256(pixels.tobytes()).hexdigest(), "adapter_id": "default",
                      "inspection_binding": "project_view_generation", "recipe_stale": stale,
                      "promotion_allowed": False, "purpose": "frame_trial_review"}
        label = (QCoreApplication.translate("self.owner", "Опорный результат") if reference
                 else QCoreApplication.translate("self.owner", "Текущий пробный результат"))
        label += f" · {info['source_ref']} · {info['run_id'][:8]} · ROI {info['roi']}"
        if stale:
            label += " · " + QCoreApplication.translate("self.owner", "устаревшие настройки")
        geometry = (pixels.shape[1], pixels.shape[0])
        material = CanvasArtifactMaterial(pixels, "image", "gray8" if pixels.ndim == 2 else "bgr8" if pixels.shape[2] == 3 else "bgra8",
                                          geometry, space, material_revision=1, artifact_revision=1,
                                          source_revision=controller.source_revision, context_revision=controller.context_revision,
                                          provenance=provenance)
        spec = CanvasPresentationSpec("frame-trial:" + key, "frozen_inspection", label,
                                      source_revision=controller.source_revision, context_revision=controller.context_revision,
                                      artifact_ref=ref, run_ref=info["run_id"], frame_ref=str(info["frame_index"]),
                                      source_space=space, presentation_space=space, mapping_ref="frozen_input_identity",
                                      provenance=provenance, frame_transform_summary={"frozen_input_rect": info["roi"],
                                      "display_space": space, "policy": "exact_crop_pixels_no_resize"})
        previous = registry.assignment(pane)
        service.assign_comparison_panes({pane: spec}, artifact_materials={ref: material})
        original = self._bindings.get(pane, (previous, ""))[0]
        self._bindings[pane] = (original, spec.presentation_id)
        self._owned.add(spec.presentation_id)

    def _release_pane(self, pane):
        workspace, registry, service, controller = self._services()
        previous = self._bindings.get(pane)
        if previous is not None and registry.assignment(pane) == previous[1]:
            restore = previous[0] if registry.spec(previous[0]) is not None else registry.SOURCE_PRESENTATION_ID
            service.assign_comparison_panes({pane: restore})
            self._bindings[pane] = (previous[0], restore)

    def _cleanup(self):
        workspace, registry, service, controller = self._services()
        for presentation in tuple(self._owned):
            if not registry.assigned_panes(presentation):
                if registry.remove(presentation).ok:
                    self._owned.discard(presentation)

    def clear(self):
        if not self.enabled:
            self._reference = self._current = None
            return
        workspace, registry, service, controller = self._services()
        owned_layout = (self._expected_layout is not None and workspace.layout_mode == self._expected_layout
                        and tuple(pane.pane_id for pane in workspace.panes()) == self._expected_panes
                        and all(registry.assignment(pane) == expected for pane, (_, expected) in self._bindings.items()
                                if workspace.pane(pane) is not None))
        for pane in tuple(self._bindings):
            if workspace.pane(pane) is not None:
                self._release_pane(pane)
        if owned_layout:
            with CanvasWorkspaceTransaction(workspace=workspace, presentation_controller=registry,
                                            operation="frame_trial_comparison_restore") as transaction:
                transaction.retain_panes(self._original_panes)
                transaction.set_layout(self._original_layout)
                transaction.commit()
        self._bindings.clear()
        self._cleanup()
        self._reference = self._current = None
        self.enabled = False
        self._original_layout = self._expected_layout = None
        self._original_panes = self._expected_panes = ()

    def close(self):
        self.clear()
