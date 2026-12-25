"""Lightweight translation helper for selector capture tabs."""

from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QScrollArea

logger = logging.getLogger(__name__)


def retranslate_capture_tabs(owner) -> None:
    """Update capture-tab labels without importing the full main-window graph."""

    tabs = getattr(owner, "capture_tabs", None)
    if tabs is None:
        return

    screen_capture_widget = getattr(owner, "screen_capture_widget", None)
    if screen_capture_widget is not None:
        index = tabs.indexOf(screen_capture_widget)
        if index != -1:
            tabs.setTabText(
                index,
                QCoreApplication.translate("MainWindow", "Захват"),
            )

    cv_panel_widget = getattr(owner, "cv_panel_widget", None)
    action_cv_review_widget = getattr(owner, "action_cv_review_widget", None)
    for index in range(tabs.count()):
        widget = tabs.widget(index)
        if (
            isinstance(widget, QScrollArea)
            and cv_panel_widget is not None
            and widget.widget() is cv_panel_widget
        ):
            tabs.setTabText(
                index,
                QCoreApplication.translate("MainWindow", "Компьютерное зрение"),
            )
            retranslate = getattr(cv_panel_widget, "retranslate_ui", None)
            if callable(retranslate):
                try:
                    retranslate()
                except Exception:
                    logger.exception("Failed to retranslate processing panel")
        if action_cv_review_widget is not None and widget is action_cv_review_widget:
            tabs.setTabText(
                index,
                QCoreApplication.translate("MainWindow", "Проверка разметки действий"),
            )

    feature_assets_review_widget = getattr(
        owner,
        "feature_assets_review_widget",
        None,
    )
    if feature_assets_review_widget is not None:
        retranslate = getattr(feature_assets_review_widget, "retranslate_ui", None)
        if callable(retranslate):
            retranslate()
        index = tabs.indexOf(feature_assets_review_widget)
        if index != -1:
            tabs.setTabText(
                index,
                QCoreApplication.translate("MainWindow", "Признаки"),
            )

    sequence_workspace = getattr(owner, "sequence_workspace", None)
    if sequence_workspace is not None:
        retranslate = getattr(sequence_workspace, "retranslate_ui", None)
        if callable(retranslate):
            retranslate()
        tab_page = getattr(
            owner,
            "sequence_workspace_tab_page",
            sequence_workspace,
        )
        index = tabs.indexOf(tab_page)
        if index != -1:
            tabs.setTabText(
                index,
                QCoreApplication.translate("MainWindow", "Последовательности кадров"),
            )
            tabs.setTabToolTip(
                index,
                QCoreApplication.translate(
                    "MainWindow",
                    "Анализировать пары, окна и типизированные результаты "
                    "текущего проекта",
                ),
            )
    sequence_action = getattr(owner, "sequence_tab_action", None)
    if sequence_action is not None:
        sequence_action.setText(
            QCoreApplication.translate(
                "MainWindow",
                "Открыть «Последовательности кадров»",
            )
        )
        sequence_action.setToolTip(
            QCoreApplication.translate(
                "MainWindow",
                "Показать панель «Работа с изображениями» и открыть вкладку "
                "«Последовательности кадров»",
            )
        )
        sequence_action.setStatusTip(sequence_action.toolTip())

    image_analysis_widget = getattr(owner, "image_analysis_widget", None)
    if image_analysis_widget is not None:
        index = tabs.indexOf(image_analysis_widget)
        if index != -1:
            tabs.setTabText(
                index,
                QCoreApplication.translate(
                    "SelectorDockBuilder",
                    "Инспектор изображения",
                ),
            )
        retranslate = getattr(image_analysis_widget, "retranslate_ui", None)
        if callable(retranslate):
            retranslate()

    learning_workspace_tab = getattr(owner, "learning_workspace_tab", None)
    if learning_workspace_tab is not None:
        index = tabs.indexOf(learning_workspace_tab)
        if index != -1:
            tabs.setTabText(
                index,
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Датасеты и обучение",
                ),
            )
            tabs.setTabToolTip(
                index,
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Создание датасета, разметка на Canvas, обучение и оценка модели",
                ),
            )
