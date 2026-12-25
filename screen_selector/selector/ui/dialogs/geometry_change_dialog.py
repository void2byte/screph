"""Single commit dialog for a multi-pass Selector geometry edit."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from screen_selector.geometry_change_settings import geometry_change_refresh_defaults
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ui_common.palette import make_secondary


TARGET_CV = "cv"
TARGET_VIDEO_CV = "video_cv"
TARGET_MODE_WORKSPACES = "mode_workspaces"


@dataclass(frozen=True, slots=True)
class GeometryChangeDecision:
    commit: bool
    refresh_targets: tuple[str, ...] = ()


class GeometryChangeDialog(QDialog):
    def __init__(
        self,
        *,
        element_name: str,
        impacts: dict[str, bool] | None = None,
        refresh_defaults: dict[str, bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("canvasGeometryChangeDialog")
        self.setWindowTitle(
            QCoreApplication.translate(
                "GeometryChangeDialog",
                "Изменение геометрии рамки",
            )
        )
        self.setModal(True)
        self.setMinimumWidth(520)
        impacts = dict(impacts or {})
        self._element_name = element_name
        defaults = geometry_change_refresh_defaults() if refresh_defaults is None else refresh_defaults

        layout = QVBoxLayout(self)
        title = QLabel(
            QCoreApplication.translate(
                "GeometryChangeDialog",
                "Границы «{name}» изменены.",
            ).format(name=element_name),
            self,
        )
        self.title = title
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        title.setStyleSheet("font-weight: 600;")
        layout.addWidget(title)

        explanation = QLabel(
            QCoreApplication.translate(
                "GeometryChangeDialog",
                "Существующие результаты относятся к предыдущей геометрии. "
                "Выберите, какие представления обновить сейчас. Ресурсоёмкие операции обработки "
                "не будут запускаться автоматически.",
            ),
            self,
        )
        self.explanation = explanation
        explanation.setWordWrap(True)
        layout.addWidget(explanation)

        self.cv_checkbox = QCheckBox(
            QCoreApplication.translate(
                "GeometryChangeDialog",
                "Обновить изображение области обработки и очистить предпросмотр шагов",
            ),
            self,
        )
        self.cv_checkbox.setObjectName("canvasGeometryRefreshCvCheck")
        self.cv_checkbox.setChecked(bool(defaults.get(TARGET_CV, False)) and bool(impacts.get(TARGET_CV, True)))
        self.cv_checkbox.setEnabled(bool(impacts.get(TARGET_CV, True)))
        layout.addWidget(self.cv_checkbox)

        self.video_checkbox = QCheckBox(
            QCoreApplication.translate(
                "GeometryChangeDialog",
                "Сбросить область обработки, seed и маски обработки видео",
            ),
            self,
        )
        self.video_checkbox.setObjectName("canvasGeometryResetVideoCheck")
        self.video_checkbox.setChecked(bool(defaults.get(TARGET_VIDEO_CV, False)) and bool(impacts.get(TARGET_VIDEO_CV, True)))
        self.video_checkbox.setEnabled(bool(impacts.get(TARGET_VIDEO_CV, True)))
        layout.addWidget(self.video_checkbox)

        self.mode_checkbox = QCheckBox(
            QCoreApplication.translate(
                "GeometryChangeDialog",
                "Обновить рабочие области режимов обработки",
            ),
            self,
        )
        self.mode_checkbox.setObjectName("canvasGeometryRefreshModesCheck")
        self.mode_checkbox.setChecked(bool(defaults.get(TARGET_MODE_WORKSPACES, False)) and bool(impacts.get(TARGET_MODE_WORKSPACES, True)))
        self.mode_checkbox.setEnabled(bool(impacts.get(TARGET_MODE_WORKSPACES, True)))
        layout.addWidget(self.mode_checkbox)

        hint = QLabel(
            QCoreApplication.translate(
                "GeometryChangeDialog",
                "Если ничего не выбрано, старая обработка останется видимой с "
                "пометкой «устарело» и её нельзя будет применить как актуальную.",
            ),
            self,
        )
        self.hint = hint
        hint.setWordWrap(True)
        make_secondary(hint)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(self)
        self.commit_button = buttons.addButton(
            QCoreApplication.translate(
                "GeometryChangeDialog",
                "Сохранить геометрию",
            ),
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        self.rollback_button = buttons.addButton(
            QCoreApplication.translate(
                "GeometryChangeDialog",
                "Отменить изменения",
            ),
            QDialogButtonBox.ButtonRole.RejectRole,
        )
        self.commit_button.setObjectName("canvasGeometryCommitButton")
        self.rollback_button.setObjectName("canvasGeometryRollbackButton")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.retranslate_ui()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "commit_button"):
            self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Изменение геометрии рамки"))
        self.title.setText(self.tr("Границы «{name}» изменены.").format(name=self._element_name))
        self.explanation.setText(self.tr(
            "Выбраны действия из настроек разметки. Они обновляют представления; "
            "ресурсоёмкие операции обработки запускаются отдельно."
        ))
        self.cv_checkbox.setText(self.tr("Обновить изображение области обработки и очистить предпросмотр шагов"))
        self.video_checkbox.setText(self.tr("Сбросить область обработки, seed и маски обработки видео"))
        self.video_checkbox.setToolTip(self.tr(
            "Удаляет подготовленные ROI, seed и маски. По умолчанию выключено."
        ))
        self.mode_checkbox.setText(self.tr("Обновить рабочие области режимов обработки"))
        self.hint.setText(self.tr(
            "Без обновления результаты останутся с пометкой «устарело». "
            "Действия и показ этого вопроса настраиваются: Настройки разметки → "
            "Интерфейс → После изменения геометрии."
        ))
        self.commit_button.setText(self.tr("Сохранить геометрию"))
        self.rollback_button.setText(self.tr("Отменить изменения"))

    def decision(self) -> GeometryChangeDecision:
        if self.result() != QDialog.DialogCode.Accepted:
            return GeometryChangeDecision(commit=False)
        targets: list[str] = []
        if self.cv_checkbox.isChecked() and self.cv_checkbox.isEnabled():
            targets.append(TARGET_CV)
        if self.video_checkbox.isChecked() and self.video_checkbox.isEnabled():
            targets.append(TARGET_VIDEO_CV)
        if self.mode_checkbox.isChecked() and self.mode_checkbox.isEnabled():
            targets.append(TARGET_MODE_WORKSPACES)
        return GeometryChangeDecision(commit=True, refresh_targets=tuple(targets))


def ask_geometry_change_decision(
    parent: QWidget | None,
    *,
    element_name: str,
    impacts: dict[str, bool] | None = None,
    settings_manager=None,
) -> GeometryChangeDecision:
    dialog = GeometryChangeDialog(
        element_name=element_name,
        impacts=impacts,
        refresh_defaults=geometry_change_refresh_defaults(settings_manager),
        parent=parent,
    )
    dialog.exec()
    return dialog.decision()
