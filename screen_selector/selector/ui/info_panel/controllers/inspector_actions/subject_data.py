"""Subject data.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from screen_selector.selector.application.feature_status import (
    feature_statuses_for_features,
    feature_validation_context_from_canvas,
)
from screen_selector.selector.application.mode_feature_profiles import (
    feature_profile_for_owner,
)
from screen_selector.selector.application.selector_mode import SelectorCapability
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)


def features_map(controller: InfoPanelController) -> dict:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    features = getattr(canvas, "features_map", {})
    return features if isinstance(features, dict) else {}


def features_for_subject_views(controller: InfoPanelController) -> dict:
    profile = feature_profile_for_owner(
        controller,
        context="InfoPanelController.subject_views",
    )
    if not profile.allows(SelectorCapability.FEATURE_VIEW):
        return {}
    return controller._features_map()


def feature_statuses_for_subject_views(
    controller: InfoPanelController, features: dict
) -> dict:
    if not features:
        return {}
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas is None:
        logger.error("InfoPanelController: canvas is unavailable for feature statuses.")
        return {}
    source_images, current_source_hash = feature_validation_context_from_canvas(canvas)
    return feature_statuses_for_features(
        features,
        elements_map=controller._elements_map(),
        edges_map=controller._edges_map(),
        source_images=source_images,
        current_source_hash=current_source_hash,
    )


def elements_map(controller: InfoPanelController) -> dict:
    canvas = getattr(
        getattr(controller, "main_window", None), "canvas_controller", None
    )
    elements = getattr(canvas, "elements_map", None)
    if isinstance(elements, dict):
        return elements
    elements = getattr(getattr(controller, "selection_manager", None), "elements", None)
    return elements if isinstance(elements, dict) else {}


def edges_map(controller: InfoPanelController) -> dict:
    canvas = getattr(controller.main_window, "canvas_controller", None)
    edges = getattr(canvas, "edges_map", {})
    return edges if isinstance(edges, dict) else {}


def _selected_canvas_element_id(owner: object) -> str | None:
    main_window = getattr(owner, "main_window", owner)
    canvas = getattr(main_window, "canvas_controller", None)
    subject = getattr(canvas, "selection_subject", None)
    if getattr(subject, "kind", None) == SelectionSubjectKind.ELEMENT:
        return str(getattr(subject, "id", "") or "") or None
    return None


def _subject_sort_key(value: object) -> tuple[int, str]:
    text = str(value or "").strip()
    if text.isdigit():
        return int(text), text
    return 10**9, text
