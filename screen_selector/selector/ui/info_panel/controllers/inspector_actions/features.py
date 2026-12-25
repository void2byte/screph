"""Features.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QPixmap

from project_core.storage import ArtifactStore
from screen_selector.selector.application.feature_issue_service import validate_feature
from screen_selector.selector.domain.features import FeatureKind, FeatureMatch
from screen_selector.selector.domain.models import Edge
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.persistence.project_cv_store import get_artifact_storage
from screen_selector.selector.persistence.serializers import (
    feature_asset_envelope_for_slot,
    image_primitive_feature_to_dict,
    project_image_primitive_feature_dict,
)

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)

from .subject_data import _selected_canvas_element_id


def current_feature(controller: InfoPanelController):
    feature_id = controller.current_selected_feature_id
    if not feature_id:
        return None
    return controller._features_map().get(feature_id)


def feature_matches_map(controller: InfoPanelController) -> dict:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    matches = getattr(canvas, "feature_matches_map", {})
    return matches if isinstance(matches, dict) else {}


def matches_for_feature(
    controller: InfoPanelController, feature_id: str | None
) -> list[FeatureMatch]:
    resolved_feature_id = str(feature_id or "").strip()
    matches: list[FeatureMatch] = []
    for match in controller._feature_matches_map().values():
        if (
            isinstance(match, FeatureMatch)
            and str(match.feature_id or "").strip() == resolved_feature_id
        ):
            matches.append(match)
    return sorted(matches, key=lambda item: str(item.created_at or item.id))


def relations_for_feature(
    controller: InfoPanelController, feature_id: str | None
) -> list[Edge]:
    resolved_feature_id = str(feature_id or "").strip()
    if not resolved_feature_id:
        return []
    relations = [
        edge
        for edge in controller._edges_map().values()
        if isinstance(edge, Edge)
        and (
            (
                edge.source.kind == SelectionSubjectKind.FEATURE
                and edge.source.id == resolved_feature_id
            )
            or (
                edge.target.kind == SelectionSubjectKind.FEATURE
                and edge.target.id == resolved_feature_id
            )
        )
    ]
    return sorted(relations, key=lambda edge: edge.id)


def issues_for_feature(controller: InfoPanelController, feature_id: str | None) -> list:
    feature = controller._features_map().get(str(feature_id or "").strip())
    return validate_feature(
        feature,
        elements_map=controller._elements_map(),
        features_map=controller._features_map(),
        edges_map=controller._edges_map(),
        source_images=controller._current_source_images(),
        current_source_hash=controller._current_source_image_hash(),
    )


def current_source_images(controller: InfoPanelController) -> list[dict]:
    context = controller._current_capture_context()
    raw_sources = context.get("source_images")
    if isinstance(raw_sources, list):
        return [dict(item) for item in raw_sources if isinstance(item, dict)]
    return []


def current_source_image_hash(controller: InfoPanelController) -> str:
    return str(
        controller._current_capture_context().get("source_image_hash") or ""
    ).strip()


def current_match(controller: InfoPanelController) -> FeatureMatch | None:
    match_id = str(controller.current_selected_match_id or "").strip()
    match = controller._feature_matches_map().get(match_id)
    return match if isinstance(match, FeatureMatch) else None


def feature_output_profile_payload(controller: InfoPanelController) -> dict:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    data_manager = getattr(canvas, "data_manager", None)
    save_profile_payload = {}
    if data_manager and hasattr(data_manager, "get_current_save_profile_payload"):
        try:
            save_profile_payload = data_manager.get_current_save_profile_payload()
        except Exception:
            save_profile_payload = {}
    if not save_profile_payload:
        action_handler = getattr(controller.main_window, "action_handler", None)
        getter = getattr(action_handler, "get_save_profile", None)
        if callable(getter):
            try:
                profile = getter()
                feature_profile = getattr(
                    profile,
                    "feature_output_profile",
                    None,
                )
                if isinstance(feature_profile, dict):
                    return dict(feature_profile)
                if feature_profile is not None:
                    return dict(getattr(feature_profile, "__dict__", {}) or {})
            except Exception:
                pass
    return dict(save_profile_payload.get("feature_output_profile") or {})


def feature_json_preview(controller: InfoPanelController, feature) -> str:
    if not feature:
        return ""
    try:
        canvas = getattr(controller.main_window, "canvas_controller", None)
        data_manager = getattr(canvas, "data_manager", None)
        capture_context = controller._current_capture_context()
        feature_output_profile = controller._feature_output_profile_payload()
        if data_manager and hasattr(
            data_manager,
            "build_feature_output_projection_for_feature",
        ):
            projected = data_manager.build_feature_output_projection_for_feature(
                feature,
                feature_output_profile,
                capture_context,
            )
        else:
            payload = image_primitive_feature_to_dict(feature)
            projected = project_image_primitive_feature_dict(
                payload,
                feature_output_profile,
                capture_context,
            )
        return json.dumps(projected, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.debug("Failed to build the JSON preview for feature: %s", e)
        return ""


def feature_asset_previews(controller: InfoPanelController, feature) -> dict:
    if not feature:
        return {}

    previews: dict[str, dict] = {}
    project_file_path = getattr(
        getattr(controller.main_window, "canvas_controller", None),
        "current_project_file_path",
        None,
    )
    artifact_store = None
    if project_file_path:
        try:
            _artifact_dir_name, artifact_dir_path = get_artifact_storage(
                project_file_path
            )
            artifact_store = ArtifactStore(artifact_dir_path)
        except Exception:
            artifact_store = None

    data_manager = getattr(
        getattr(controller.main_window, "canvas_controller", None),
        "data_manager",
        None,
    )
    live_bundle = {}
    if data_manager and hasattr(data_manager, "build_feature_asset_preview_bundle"):
        try:
            live_bundle = data_manager.build_feature_asset_preview_bundle(feature)
        except Exception:
            live_bundle = {}

    for key, ref_attr in (
        ("crop", "asset_ref"),
        ("mask", "mask_ref"),
        ("preview", "preview_ref"),
    ):
        entry: dict[str, object] = {}
        envelope = feature_asset_envelope_for_slot(feature, key)
        ref = str(
            envelope.get("ref")
            or envelope.get("artifact_ref")
            or getattr(feature, ref_attr, "")
            or ""
        ).strip()
        if ref:
            entry["ref"] = ref
            try:
                if artifact_store is not None:
                    resolved_path = artifact_store.resolve_ref(ref)
                    if resolved_path.exists():
                        entry["path"] = str(resolved_path)
                        pixmap = QPixmap(str(resolved_path))
                        if not pixmap.isNull():
                            entry["pixmap"] = pixmap
                        entry["status"] = QCoreApplication.translate(
                            "InfoPanelController", "Сохранено в артефактах проекта"
                        )
            except Exception:
                pass
        envelope_path = str(envelope.get("path") or "").strip()
        if "pixmap" not in entry and envelope_path:
            try:
                resolved_path = Path(envelope_path)
                if resolved_path.exists():
                    entry["path"] = str(resolved_path)
                    pixmap = QPixmap(str(resolved_path))
                    if not pixmap.isNull():
                        entry["pixmap"] = pixmap
                    entry["status"] = QCoreApplication.translate(
                        "InfoPanelController", "Сохранено в артефактах проекта"
                    )
            except Exception:
                pass
        if "pixmap" not in entry and key in live_bundle:
            entry["image"] = live_bundle[key]
            entry["status"] = QCoreApplication.translate(
                "InfoPanelController",
                "Локальный preview. Будет сохранен при следующем сохранении.",
            )
        if entry:
            previews[key] = entry
    return previews


def update_feature_fields(
    owner: InfoPanelController,
    feature_id: str,
    *,
    refresh_tree: bool = True,
    refresh_details: bool = True,
    **changes,
) -> bool:
    canvas = getattr(owner.main_window, "canvas_controller", None)
    controller = getattr(canvas, "feature_controller", None)
    update_fields = getattr(controller, "update_feature_fields", None)
    if not callable(update_fields):
        logger.error(
            "InfoPanelController: guarded feature field update API is unavailable."
        )
        owner._set_status(
            QCoreApplication.translate(
                "InfoPanelController",
                "Изменение признака недоступно: API обновления не подключен.",
            )
        )
        return False
    if not update_fields(feature_id, **changes):
        owner._set_status(
            QCoreApplication.translate(
                "InfoPanelController",
                "Изменение признака отклонено режимом, блокировкой или проверкой данных.",
            )
        )
        return False
    owner.current_selected_feature_id = str(feature_id)
    if refresh_tree:
        owner.refresh_element_tree()
        owner.update_for_new_feature_selection(str(feature_id))
    elif refresh_details:
        owner.update_for_new_feature_selection(str(feature_id))
    return True


def on_feature_name_changed(controller: InfoPanelController, new_text: str) -> None:
    feature = controller._current_feature()
    if not feature:
        return
    text = str(new_text or "").strip()
    if feature.name != text:
        controller._update_feature_fields(feature.id, name=text)


def on_feature_description_changed(
    controller: InfoPanelController, new_text: str
) -> None:
    feature = controller._current_feature()
    if not feature:
        return
    text = str(new_text or "").strip()
    if feature.description_human != text:
        if controller._update_feature_fields(
            feature.id,
            description_human=text,
            refresh_tree=False,
            refresh_details=False,
        ):
            controller.view.feature_properties.set_json_preview(
                controller._feature_json_preview(feature)
            )


def on_feature_owner_attach_requested(owner: InfoPanelController) -> None:
    feature_id = str(owner.current_selected_feature_id or "").strip()
    canvas = getattr(owner.main_window, "canvas_controller", None)
    controller = getattr(canvas, "feature_controller", None)
    attach = getattr(controller, "attach_feature_to_selected_element", None)
    if not feature_id or not callable(attach):
        owner._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "Признак не выбран: владелец не назначен."
            )
        )
        return
    selected_element_id = str(
        (
            owner._canvas_selected_element_id()
            if hasattr(owner, "_canvas_selected_element_id")
            else _selected_canvas_element_id(owner)
        )
        or ""
    ).strip()
    if not selected_element_id:
        owner._set_status(
            QCoreApplication.translate(
                "InfoPanelController",
                "Элемент не выбран: владелец признака не назначен.",
            )
        )
        return
    if attach(feature_id):
        owner.update_for_new_feature_selection(feature_id)
        owner._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "Владелец признака назначен: {owner_id}"
            ).format(
                owner_id=selected_element_id,
            )
        )
        return
    owner._set_status(
        QCoreApplication.translate(
            "InfoPanelController",
            "Владелец признака не назначен: операция отклонена режимом или блокировкой.",
        )
    )


def on_feature_owner_detach_requested(owner: InfoPanelController) -> None:
    feature_id = str(owner.current_selected_feature_id or "").strip()
    canvas = getattr(owner.main_window, "canvas_controller", None)
    controller = getattr(canvas, "feature_controller", None)
    detach = getattr(controller, "detach_feature_owner", None)
    if not feature_id or not callable(detach):
        owner._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "Признак не выбран: владелец не отвязан."
            )
        )
        return
    feature = owner._features_map().get(feature_id)
    if not str(getattr(feature, "owner_element_id", "") or ""):
        owner._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "У признака нет владельца."
            )
        )
        return
    if detach(feature_id):
        owner.update_for_new_feature_selection(feature_id)
        owner._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "Владелец признака отвязан."
            )
        )
        return
    owner._set_status(
        QCoreApplication.translate(
            "InfoPanelController",
            "Владелец признака не отвязан: операция отклонена режимом или блокировкой.",
        )
    )


def set_status(controller: InfoPanelController, text: str) -> None:
    status = getattr(controller.main_window, "update_status_bar", None)
    if callable(status):
        status(str(text or ""))


def on_feature_source_attach_current_requested(controller: InfoPanelController) -> None:
    feature = controller._current_feature()
    if not feature:
        controller._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "Признак не выбран: источник не назначен."
            )
        )
        return
    source_payload = controller._current_feature_source_payload()
    if not source_payload:
        controller._set_status(
            QCoreApplication.translate(
                "InfoPanelController",
                "Текущий источник изображения не найден: источник признака не назначен.",
            )
        )
        return
    if dict(getattr(feature, "source", {}) or {}) == source_payload:
        controller.update_for_new_feature_selection(feature.id)
        controller._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "Источник признака уже актуален."
            )
        )
        return
    if not controller._update_feature_fields(
        feature.id,
        source=source_payload,
        stale_reason="source_changed",
    ):
        return
    controller._set_status(
        QCoreApplication.translate("InfoPanelController", "Источник признака назначен.")
    )


def on_feature_source_clear_requested(controller: InfoPanelController) -> None:
    feature = controller._current_feature()
    if not feature:
        controller._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "Признак не выбран: источник не очищен."
            )
        )
        return
    if not dict(getattr(feature, "source", {}) or {}):
        controller._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "У признака нет источника."
            )
        )
        return
    if not controller._update_feature_fields(feature.id, source={}):
        return
    controller._set_status(
        QCoreApplication.translate("InfoPanelController", "Источник признака очищен.")
    )


def on_feature_issue_action_requested(
    controller: InfoPanelController, issue_code: str
) -> None:
    feature_id = str(controller.current_selected_feature_id or "").strip()
    code = str(issue_code or "").strip()
    if not feature_id:
        logger.error(
            "InfoPanelController: feature issue action requested without feature: %s",
            code,
        )
        controller._set_status(
            QCoreApplication.translate(
                "InfoPanelController",
                "Признак не выбран: исправление проблемы не выполнено.",
            )
        )
        return
    if code in controller._source_repair_issue_codes():
        repair = getattr(controller.main_window, "refresh_source_image_snapshots", None)
        if not callable(repair):
            logger.error(
                "InfoPanelController: source snapshot repair API is unavailable."
            )
            controller._set_status(
                QCoreApplication.translate(
                    "InfoPanelController", "Восстановление исходников недоступно."
                )
            )
            return
        result = repair()
        controller.update_for_new_feature_selection(feature_id)
        controller._set_feature_repair_result(result, feature_id)
        if controller._select_next_asset_repair_issue():
            controller._set_status(
                QCoreApplication.translate(
                    "InfoPanelController",
                    "Следующий шаг: пересохраните артефакты выбранного признака.",
                )
            )
        return
    if code in controller._asset_repair_issue_codes():
        if not controller._require_object_unlocked(
            "feature",
            feature_id,
            "repair_feature_assets_from_issue",
        ):
            return
        repair = getattr(controller.main_window, "resave_feature_assets", None)
        if not callable(repair):
            logger.error(
                "InfoPanelController: feature asset resave API is unavailable."
            )
            controller._set_status(
                QCoreApplication.translate(
                    "InfoPanelController",
                    "Пересохранение артефактов признака недоступно.",
                )
            )
            return
        result = repair(feature_id)
        controller.update_for_new_feature_selection(feature_id)
        controller._set_feature_repair_result(result, feature_id)
        return
    logger.error(
        "InfoPanelController: unsupported feature issue action code: %s",
        code,
    )
    controller._set_status(
        QCoreApplication.translate(
            "InfoPanelController", "Для этой проблемы нет автоматического исправления."
        )
    )


def asset_repair_issue_codes() -> set[str]:
    return {
        "feature_asset_ref_missing",
        "feature_asset_stale",
        "feature_asset_source_bbox_missing",
        "feature_asset_source_hash_mismatch",
        "feature_asset_source_hash_missing",
        "feature_asset_geometry_mismatch",
        "feature_pattern_crop_missing",
    }


def source_repair_issue_codes() -> set[str]:
    return {
        "feature_source_image_hash_mismatch",
        "feature_source_image_missing",
        "feature_source_snapshot_missing",
    }


def select_next_asset_repair_issue(controller: InfoPanelController) -> bool:
    feature_properties = getattr(controller.view, "feature_properties", None)
    selector = getattr(feature_properties, "select_first_issue_code", None)
    if not callable(selector):
        logger.error(
            "InfoPanelController: feature issue guided selection API is unavailable."
        )
        return False
    return bool(selector(controller._asset_repair_issue_codes()))


def set_feature_repair_result(
    controller: InfoPanelController, result: object, feature_id: str
) -> None:
    feature_properties = getattr(controller.view, "feature_properties", None)
    setter = getattr(feature_properties, "set_repair_result", None)
    if not callable(setter):
        logger.error(
            "InfoPanelController: feature repair result display API is unavailable."
        )
        return
    setter(result, controller._issues_for_feature(feature_id))


def current_feature_source_payload(controller: InfoPanelController) -> dict:
    context = controller._current_capture_context()
    if not context:
        return {}
    source_images = [
        dict(item)
        for item in list(context.get("source_images") or [])
        if isinstance(item, dict)
    ]
    primary_id = str(context.get("primary_source_image_id") or "").strip()
    primary_source = {}
    if primary_id:
        primary_source = next(
            (
                source
                for source in source_images
                if str(source.get("id") or "").strip() == primary_id
            ),
            {},
        )
    if not primary_source and source_images:
        primary_source = source_images[0]
    source_id = str(
        primary_source.get("id")
        or primary_source.get("source_image_id")
        or primary_id
        or ""
    ).strip()
    source_hash = str(
        primary_source.get("sha256")
        or primary_source.get("source_image_sha256")
        or primary_source.get("source_image_hash")
        or context.get("source_image_sha256")
        or context.get("source_image_hash")
        or ""
    ).strip()
    source_ref = str(
        primary_source.get("path")
        or primary_source.get("source_image_ref")
        or primary_source.get("ref")
        or context.get("source_image_ref")
        or context.get("base_screenshot_path")
        or ""
    ).strip()
    screenshot_id = str(
        context.get("source_screenshot_id") or context.get("screenshot_id") or ""
    ).strip()
    if not any((source_id, source_hash, source_ref, screenshot_id)):
        return {}
    return {
        "source_image_id": source_id,
        "screenshot_id": screenshot_id,
        "source_image_sha256": source_hash,
        "source_image_ref": source_ref,
    }


def current_capture_context(controller: InfoPanelController) -> dict:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    data_manager = getattr(canvas, "data_manager", None)
    if data_manager and hasattr(data_manager, "get_current_capture_context"):
        try:
            context = data_manager.get_current_capture_context()
        except Exception:
            logger.exception(
                "InfoPanelController: failed to read current capture context."
            )
            return {}
        if isinstance(context, dict):
            return dict(context)
    return {}


def on_feature_pattern_similarity_changed(
    controller: InfoPanelController, value: float
) -> None:
    feature = controller._current_feature()
    if not feature:
        return
    pattern = dict(feature.pattern or {})
    pattern["similarity"] = float(value)
    controller._update_feature_fields(feature.id, pattern=pattern)


def on_feature_pattern_exact_changed(
    controller: InfoPanelController, checked: bool
) -> None:
    feature = controller._current_feature()
    if not feature:
        return
    pattern = dict(feature.pattern or {})
    pattern["exact"] = bool(checked)
    if checked:
        pattern["similarity"] = max(float(pattern.get("similarity", 0.8) or 0.8), 0.99)
    controller._update_feature_fields(feature.id, pattern=pattern)


def on_feature_pattern_resize_changed(
    controller: InfoPanelController, value: float
) -> None:
    feature = controller._current_feature()
    if not feature:
        return
    pattern = dict(feature.pattern or {})
    pattern["resize_factor"] = float(value)
    controller._update_feature_fields(feature.id, pattern=pattern)


def on_feature_grid_rows_changed(controller: InfoPanelController, rows: int) -> None:
    controller._update_grid_feature(rows=rows)


def on_feature_grid_cols_changed(controller: InfoPanelController, cols: int) -> None:
    controller._update_grid_feature(cols=cols)


def update_grid_feature(
    controller: InfoPanelController, *, rows: int | None = None, cols: int | None = None
) -> None:
    feature = controller._current_feature()
    if (
        not feature
        or feature.kind != FeatureKind.REGION_GRID
        or feature.geometry is None
    ):
        return
    changes = {
        key: value
        for key, value in (
            ("grid_rows", rows),
            ("grid_cols", cols),
        )
        if value is not None
    }
    controller._update_feature_fields(
        feature.id,
        **changes,
        stale_reason="grid_changed",
    )


def on_feature_match_selected(
    controller: InfoPanelController, match_id: Optional[str]
) -> None:
    resolved_match_id = str(match_id or "").strip() or None
    feature_id = controller.current_selected_feature_id
    valid_ids = {match.id for match in controller._matches_for_feature(feature_id)}
    if resolved_match_id not in valid_ids:
        resolved_match_id = None
    controller.current_selected_match_id = resolved_match_id
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is not None:
        setattr(canvas, "selected_feature_match_id", resolved_match_id)
        canvas.update_view()


def on_feature_match_create_requested(owner: InfoPanelController) -> None:
    feature_id = owner.current_selected_feature_id
    canvas = getattr(owner.main_window, "canvas_controller", None)
    controller = getattr(canvas, "feature_controller", None)
    if not feature_id or controller is None:
        return
    create_match = getattr(controller, "create_match_from_feature", None)
    if not callable(create_match):
        return
    match_id = create_match(feature_id)
    if match_id:
        owner.current_selected_match_id = match_id
        owner.update_for_new_feature_selection(feature_id)


def on_feature_match_create_from_element_requested(owner: InfoPanelController) -> None:
    feature_id = owner.current_selected_feature_id
    canvas = getattr(owner.main_window, "canvas_controller", None)
    controller = getattr(canvas, "feature_controller", None)
    if not feature_id or controller is None:
        return
    create_match = getattr(controller, "create_match_from_selected_element", None)
    if not callable(create_match):
        return
    match_id = create_match(feature_id)
    if match_id:
        owner.current_selected_match_id = match_id
        owner.update_for_new_feature_selection(feature_id)


def on_feature_match_delete_requested(
    owner: InfoPanelController, match_id: str
) -> None:
    canvas = getattr(owner.main_window, "canvas_controller", None)
    controller = getattr(canvas, "feature_controller", None)
    delete_match = getattr(controller, "delete_match", None)
    if not callable(delete_match):
        return
    result = delete_match(match_id)
    if result:
        if owner.current_selected_match_id == match_id:
            owner.current_selected_match_id = None
        if owner.current_selected_feature_id:
            owner.update_for_new_feature_selection(owner.current_selected_feature_id)
        owner._set_status(
            QCoreApplication.translate(
                "InfoPanelController", "Совпадение признака удалено."
            )
        )
        return
    owner._set_status(
        QCoreApplication.translate(
            "InfoPanelController", "Совпадение признака не удалено: {error}."
        ).format(
            error=str(getattr(result, "error", "") or "unknown_error"),
        )
    )


def on_feature_match_kind_changed(
    controller: InfoPanelController, match_id: str, kind: str
) -> None:
    controller._update_feature_match(
        match_id, kind=str(kind or "").strip() or "manual_match"
    )


def on_feature_match_score_changed(
    controller: InfoPanelController, match_id: str, score: float
) -> None:
    controller._update_feature_match(match_id, score=float(score))


def on_feature_match_description_changed(
    controller: InfoPanelController, match_id: str, text: str
) -> None:
    controller._update_feature_match(
        match_id, description_human=str(text or "").strip()
    )


def update_feature_match(owner: InfoPanelController, match_id: str, **changes) -> None:
    canvas = getattr(owner.main_window, "canvas_controller", None)
    controller = getattr(canvas, "feature_controller", None)
    update_match = getattr(controller, "update_match", None)
    if not callable(update_match):
        return
    if update_match(match_id, **changes):
        if owner.current_selected_feature_id:
            owner.update_for_new_feature_selection(owner.current_selected_feature_id)
