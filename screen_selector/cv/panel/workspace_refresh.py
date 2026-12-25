from __future__ import annotations

import logging
from collections.abc import Callable

logger = logging.getLogger(__name__)


def _refresh_single_method_catalog(panel: object) -> None:
    from screen_selector.cv.panel.method_catalog import refresh_single_method_catalog

    refresh_single_method_catalog(panel)


def _refresh_point_prompt_catalog(panel: object) -> None:
    refresh = getattr(panel, "refresh_point_prompt_catalog", None)
    if not callable(refresh):
        raise RuntimeError("CV point-prompt catalog refresh API is unavailable.")
    refresh()
    from screen_selector.cv.panel.mode import update_visible_groups_for_mode

    update_visible_groups_for_mode(panel)


def _refresh_pipeline_draft_context(panel: object) -> None:
    workspace = getattr(panel, "pipeline_editor", None)
    refresh = getattr(workspace, "refresh_program_mode_context", None)
    if not callable(refresh):
        raise RuntimeError("CV pipeline program-mode refresh API is unavailable.")
    refresh()


def _refresh_task_catalog(panel: object) -> None:
    from screen_selector.cv.task_catalog.ui import CVTaskCatalogWidget

    finder = getattr(panel, "findChildren", None)
    surfaces = tuple(finder(CVTaskCatalogWidget)) if callable(finder) else ()
    installed = getattr(panel, "task_catalog_widget", None)
    if installed is not None and installed not in surfaces:
        surfaces = (*surfaces, installed)
    for surface in surfaces:
        surface.refresh_program_mode_context()


def _refresh_video_workspace(panel: object) -> None:
    from screen_selector.cv.panel.video_workspace import refresh_video_cv_workspace

    refresh_video_cv_workspace(panel)


def _refresh_general_image_workspace(panel: object) -> None:
    from screen_selector.cv.panel.general_image_workspace import (
        refresh_general_image_cv_workspace,
    )

    refresh_general_image_cv_workspace(panel)


def _refresh_extensions(panel: object) -> None:
    from mode_plugins.qt_host import refresh_panel_extensions

    refresh_panel_extensions(panel)


CV_MODE_WORKSPACE_REFRESHERS: tuple[tuple[str, Callable[[object], None]], ...] = (
    ("refresh_single_method_catalog", _refresh_single_method_catalog),
    ("refresh_point_prompt_catalog", _refresh_point_prompt_catalog),
    ("refresh_pipeline_draft_context", _refresh_pipeline_draft_context),
    ("refresh_task_catalog", _refresh_task_catalog),
    ("refresh_video_cv_workspace", _refresh_video_workspace),
    ("refresh_general_image_cv_workspace", _refresh_general_image_workspace),
    ("refresh_panel_extensions", _refresh_extensions),
)



def refresh_cv_mode_workspaces(
    panel: object | None,
    *,
    context: str,
) -> tuple[str, ...]:
    if panel is None:
        logger.error(
            "cv.mode_workspace_refresh.panel_missing context=%s",
            context,
        )
        return ("cv_panel_missing",)

    failures: list[str] = []
    for refresher_name, refresh in CV_MODE_WORKSPACE_REFRESHERS:
        try:
            refresh(panel)
        except Exception:
            logger.exception(
                "cv.mode_workspace_refresh.failed context=%s refresher=%s",
                context,
                refresher_name,
            )
            failures.append(refresher_name)
    return tuple(failures)
