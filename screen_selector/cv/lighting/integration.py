"""Lighting drafts with full-frame inspection and a separate CV input scope.

Chain/graph traces are bounded thumbnails, so they cannot supply this editor.
Nonrectangular ROI masks are rejected: the workbench does not display the
masked publication semantics of a CV run. Accept changes parameters only.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
from typing import Any, Mapping

import numpy as np
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QDialog

from ..panel.constants import (
    UI_MODE_SINGLE_METHOD, get_current_algo_ui_mode, get_current_single_method_key,
)
from ..panel.roles import CVPanelRole
from ..methods.core.registry import get_method


MAX_LIGHTING_PIXELS = 12_000_000


class LightingContextError(ValueError):
    """The exact source or parameter owner cannot support this draft."""


def lighting_editor_unavailable_reason(editor) -> str:
    panel = editor._panel
    if getattr(panel, "method_params_editor", None) is not editor:
        return QCoreApplication.translate("LightingIntegration", "Редактор доступен только для одиночной операции с точным входным изображением.")
    if get_current_algo_ui_mode(panel) != UI_MODE_SINGLE_METHOD:
        return QCoreApplication.translate("LightingIntegration", "Для шага цепочки или узла графа точное входное изображение недоступно.")
    if get_current_single_method_key(panel) != editor.get_mode():
        return QCoreApplication.translate("LightingIntegration", "Выбранная операция изменилась. Откройте редактор заново.")
    method = get_method(editor.get_mode(), cv_mode=editor._cv_mode)
    if getattr(method, "step_type", "") != "image_lighting":
        return QCoreApplication.translate("LightingIntegration", "Выбранная операция не является настройкой освещения.")
    ports = getattr(panel, "context_ports", None)
    if ports is None or getattr(ports, "input", None) is None:
        return QCoreApplication.translate("LightingIntegration", "Точное входное изображение недоступно.")
    return ""


def _full_image(panel) -> bool:
    role = getattr(getattr(panel, "execution_context", None), "role", None)
    control = getattr(panel, "apply_to_full_image_chk", None)
    return role is CVPanelRole.PRESENTATION_FULL_IMAGE or bool(control and control.isChecked())


def _validate_snapshot(snapshot, *, required=True):
    if snapshot is None:
        if required:
            raise LightingContextError(QCoreApplication.translate("LightingIntegration", "Полное изображение для настройки недоступно."))
        return None
    image = snapshot.image
    if (snapshot.data_kind != "image" or not isinstance(image, np.ndarray)
            or image.size == 0 or image.dtype != np.uint8
            or image.ndim not in (2, 3) or (image.ndim == 3 and image.shape[2] != 3)):
        raise LightingContextError(QCoreApplication.translate("LightingIntegration", "Редактор поддерживает изображения uint8 в оттенках серого или BGR."))
    if image.shape[0] * image.shape[1] > MAX_LIGHTING_PIXELS:
        raise LightingContextError(QCoreApplication.translate("LightingIntegration", "Полное изображение превышает ограничение редактора: 12 мегапикселей. Используйте изображение меньшего размера."))
    mask = snapshot.roi_shape_mask
    if mask is not None and np.count_nonzero(mask) != np.asarray(mask).size:
        raise LightingContextError(QCoreApplication.translate("LightingIntegration", "Для редактора освещения выберите прямоугольную область без маски формы."))
    return snapshot


def _capture(editor, full_image: bool):
    reason = lighting_editor_unavailable_reason(editor)
    if reason:
        raise LightingContextError(reason)
    port = editor._panel.context_ports.input
    snapshot = (port.capture_full_image(editor._panel) if full_image
                else port.capture_selected_roi(editor._panel))
    return _validate_snapshot(snapshot, required=full_image)


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


def _pixel_digest(image: np.ndarray) -> str:
    digest = hashlib.sha256()
    digest.update(str((image.shape, image.dtype.str)).encode("ascii"))
    # Row-wise hashing also handles non-contiguous ROI without a full-size copy.
    for row in image:
        digest.update(np.ascontiguousarray(row).data)
    return digest.hexdigest()


def _source_identity(snapshot) -> tuple | None:
    if snapshot is None:
        return None
    return (
        snapshot.lineage.to_dict(), tuple(snapshot.rect), snapshot.data_kind,
        snapshot.pane_id, _plain(snapshot.roi_input_token), _plain(snapshot.scope_token),
        snapshot.canonical_source_sha256, _plain(snapshot.selection_geometry),
        _pixel_digest(snapshot.image),
    )


def _selection_in_context(selected, context) -> tuple[int, int, int, int]:
    """Accept only an exact crop in the same material and coordinate space."""
    if (selected.lineage != context.lineage or selected.pane_id != context.pane_id
            or selected.canonical_source_sha256 != context.canonical_source_sha256
            or selected.ancestor_execution_recipe != context.ancestor_execution_recipe):
        raise LightingContextError(QCoreApplication.translate("LightingIntegration", "Выделенная область и полный кадр относятся к разным изображениям."))
    cx, cy, cw, ch = context.rect
    sx, sy, width, height = selected.rect
    values = sx - cx, sy - cy, width, height
    if not all(np.isfinite(value) and float(value).is_integer() for value in (*values, cw, ch)):
        raise LightingContextError(QCoreApplication.translate("LightingIntegration", "Координаты выделенной области не соответствуют пикселям полного кадра."))
    x, y, width, height = map(int, values)
    if (context.image.shape[:2] != (ch, cw) or selected.image.shape[:2] != (height, width)
            or min(x, y) < 0 or min(width, height) <= 0 or x + width > cw or y + height > ch
            or not np.array_equal(context.image[y:y + height, x:x + width], selected.image)):
        raise LightingContextError(QCoreApplication.translate("LightingIntegration", "Пиксели выделенной области не совпадают с полным кадром. Откройте редактор заново."))
    return x, y, width, height


class LightingDraftContext:
    """One immutable opening snapshot and a final, explicit acceptance guard."""

    def __init__(self, editor):
        self.editor = editor
        self.panel = editor._panel
        self.mode = editor.get_mode()
        self.cv_mode = editor._cv_mode
        self.method = get_method(self.mode, cv_mode=self.cv_mode)
        execution_context = getattr(self.panel, "execution_context", None)
        self.owner = (getattr(execution_context, "owner_id", ""), getattr(execution_context, "role", None))
        self.baseline_params = deepcopy(editor.get_params())
        self.full_image = _full_image(self.panel)
        snapshot = _capture(editor, self.full_image)
        self.identity = _source_identity(snapshot)
        context = _validate_snapshot(self.panel.context_ports.input.capture_full_material(self.panel))
        self.context_identity = _source_identity(context)
        self.selection_rect = (_selection_in_context(snapshot, context)
                               if snapshot is not None and not self.full_image else None)
        if self.full_image:
            # A full-image execution must still refer to this exact material.
            _selection_in_context(snapshot, context)
        token_getter = getattr(self.panel, "current_selection_context_token", None)
        self.selection_key = getattr(token_getter(), "stable_key", "") if callable(token_getter) else ""
        self.image = np.array(context.image, copy=True, order="C")
        self.image.setflags(write=False)
        # The dialog translates this source on every language change.
        self.source_label = ("Всё изображение" if self.full_image else
                             "Выбранная область" if snapshot is not None else "Область не выбрана")

    def validate(self) -> bool:
        editor = self.editor
        execution_context = getattr(self.panel, "execution_context", None)
        owner = (getattr(execution_context, "owner_id", ""), getattr(execution_context, "role", None))
        if (getattr(self.panel, "method_params_editor", None) is not editor
                or editor.get_mode() != self.mode or editor._cv_mode != self.cv_mode
                or get_method(self.mode, cv_mode=self.cv_mode) is not self.method
                or owner != self.owner
                or editor.get_params() != self.baseline_params
                or _full_image(self.panel) != self.full_image):
            raise LightingContextError(QCoreApplication.translate("LightingIntegration", "Операция, параметры или область обработки изменились. Откройте редактор заново."))
        token_getter = getattr(self.panel, "current_selection_context_token", None)
        selection_key = getattr(token_getter(), "stable_key", "") if callable(token_getter) else ""
        if (selection_key != self.selection_key
                or _source_identity(_capture(editor, self.full_image)) != self.identity
                or _source_identity(_validate_snapshot(
                    self.panel.context_ports.input.capture_full_material(self.panel))) != self.context_identity):
            raise LightingContextError(QCoreApplication.translate("LightingIntegration", "Входное изображение изменилось. Откройте редактор заново."))
        return True


def open_lighting_editor(editor) -> bool:
    """Open a disposable draft; commit only an accepted, still-current draft."""
    from ui_common import notifications
    from .dialog import LightingDialog

    dialog = None
    try:
        context = LightingDraftContext(editor)
        dialog = LightingDialog(
            context.image, deepcopy(context.baseline_params), parent=editor,
            source_label=context.source_label, validate_context=context.validate,
            selection_rect=context.selection_rect,
        )
        dialog.showFullScreen()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        context.validate()
        editor.apply_external_params(dialog.get_params())
        return True
    except (LightingContextError, ValueError, TypeError, RuntimeError) as exc:
        notifications.warning(editor, QCoreApplication.translate("LightingIntegration", "Редактор освещения недоступен"), str(exc))
        return False
    finally:
        if dialog is not None:
            dialog.close()
            dialog.deleteLater()
