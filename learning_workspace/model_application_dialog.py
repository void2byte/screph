"""GUI for describing a promoted model's role in the final program."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from training_experiments.model_application import (
    ModelApplicationProfile,
    ModelApplicationProfileValues,
)
from ui_common.voice_input import VoiceInputRow

from .help import LearningHelpButton, LearningHelpTopic


class ModelApplicationProfileDialog(QDialog):
    """Edits model-level application intent; it never edits Canvas annotations."""

    voice_input_requested = Signal(object)
    save_requested = Signal(object)

    def __init__(
        self,
        *,
        model_name: str,
        task_ref: str,
        values: ModelApplicationProfileValues,
        profile: ModelApplicationProfile | None,
        saved_values: ModelApplicationProfileValues | None = None,
        evaluation_status: str = "",
        confidence_threshold: float | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        if not isinstance(values, ModelApplicationProfileValues):
            raise TypeError("values must be ModelApplicationProfileValues")
        self.setWindowTitle(
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Описание модели для конечной программы",
            )
        )
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMinimumSize(720, 680)
        self._profile = profile
        self._save_authority_revoked = False
        self._discard_confirmation: QMessageBox | None = None
        persisted_values = saved_values or values
        self._initial_state = self._state_from_values(persisted_values)
        self._field_metadata: dict[QPlainTextEdit, tuple[str, int, QLabel]] = {}
        root_layout = QVBoxLayout(self)

        task_label = {
            "classification.single_label.v1": QCoreApplication.translate(
                "ModelApplicationProfileDialog", "классификация"
            ),
            "detection.axis_aligned_boxes.v1": QCoreApplication.translate(
                "ModelApplicationProfileDialog", "поиск объектов"
            ),
            "segmentation.instance_masks.v1": QCoreApplication.translate(
                "ModelApplicationProfileDialog", "точные маски объектов"
            ),
        }.get(str(task_ref), str(task_ref))
        title = QLabel(
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Модель: {name} · задача: {task}",
            ).format(name=str(model_name), task=task_label),
            self,
        )
        title.setObjectName("modelApplicationProfileTitle")
        title.setWordWrap(True)
        root_layout.addWidget(title)
        evidence_text = (
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Проверена на locked test",
            )
            if evaluation_status == "final_test_completed"
            else QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "ЭКСПЕРИМЕНТАЛЬНО · прототип проверен только на validation",
            )
        )
        if confidence_threshold is not None:
            evidence_text += QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                " · порог уверенности {threshold:.2f}",
            ).format(threshold=float(confidence_threshold))
        self.evidence_label = QLabel(evidence_text, self)
        self.evidence_label.setObjectName("modelApplicationEvidence")
        self.evidence_label.setWordWrap(True)
        root_layout.addWidget(self.evidence_label)
        explanation = QLabel(
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Опишите саму готовую модель и её место в создаваемой программе. "
                "Это описание не относится к изображениям датасета или областям Canvas.",
            ),
            self,
        )
        explanation.setWordWrap(True)
        explanation.setObjectName("modelApplicationProfileExplanation")
        explanation_row = QHBoxLayout()
        explanation_row.addWidget(explanation, 1)
        self.help_button = LearningHelpButton(
            LearningHelpTopic.APPLICATION_PROFILE,
            object_name="modelApplicationProfileHelpButton",
            tooltip=QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Зачем нужны описание и роль модели и где их можно указать позже",
            ),
            parent=self,
        )
        explanation_row.addWidget(
            self.help_button,
            0,
            Qt.AlignmentFlag.AlignTop,
        )
        root_layout.addLayout(explanation_row)

        self.include_checkbox = QCheckBox(
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Включать основную модель в конечную программу",
            ),
            self,
        )
        self.include_checkbox.setObjectName("modelApplicationIncludeCheckbox")
        self.include_checkbox.setChecked(values.include_in_final_program)
        root_layout.addWidget(self.include_checkbox)
        include_explanation = QLabel(
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Когда эта модель выбрана основной для своей задачи, Screph передаст "
                "её веса, техническое описание и указания кодовому агенту.",
            ),
            self,
        )
        include_explanation.setWordWrap(True)
        root_layout.addWidget(include_explanation)

        scroll = QScrollArea(self)
        scroll.setObjectName("modelApplicationProfileScroll")
        scroll.setWidgetResizable(True)
        content = QWidget(scroll)
        content.setMinimumWidth(620)
        fields = QVBoxLayout(content)
        fields.setContentsMargins(8, 8, 8, 8)
        fields.setSpacing(10)

        self.model_description_edit = self._add_field(
            fields,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Описание готовой модели (необязательно)",
            ),
            values.model_description,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Что модель распознаёт, на каких данных применима и что означает её результат.",
            ),
            minimum_height=92,
            object_name="modelApplicationDescription",
            maximum=4000,
        )
        self.program_role_edit = self._add_field(
            fields,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Роль модели в конечной программе (необязательно)",
            ),
            values.program_role,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Например: определяет тип детали перед выбором дальнейшего сценария.",
            ),
            minimum_height=92,
            object_name="modelApplicationProgramRole",
            maximum=4000,
        )
        self.input_source_edit = self._add_field(
            fields,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Откуда программа передаёт изображение модели * при включении",
            ),
            values.input_source,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Камера, кадр экрана, файл, конкретная ROI или результат CV-процесса.",
            ),
            minimum_height=76,
            object_name="modelApplicationInputSource",
            maximum=4000,
        )
        self.output_usage_edit = self._add_field(
            fields,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Как программа использует результат модели * при включении",
            ),
            values.output_usage,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Что показать пользователю, сохранить или передать следующему шагу.",
            ),
            minimum_height=92,
            object_name="modelApplicationOutputUsage",
            maximum=4000,
        )
        self.uncertainty_policy_edit = self._add_field(
            fields,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Что делать при низкой уверенности",
            ),
            values.uncertainty_policy,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Например: запросить подтверждение, пропустить кадр или показать предупреждение.",
            ),
            minimum_height=76,
            object_name="modelApplicationUncertaintyPolicy",
            maximum=4000,
        )
        self.execution_constraints_edit = self._add_field(
            fields,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Ограничения выполнения",
            ),
            values.execution_constraints,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Нужны ли офлайн-режим, GPU, ограничение задержки или конкретная платформа.",
            ),
            minimum_height=76,
            object_name="modelApplicationExecutionConstraints",
            maximum=4000,
        )
        self.agent_notes_edit = self._add_field(
            fields,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Дополнительные указания кодовому агенту",
            ),
            values.agent_notes,
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Не повторяйте здесь технические параметры: Screph приложит их автоматически.",
            ),
            minimum_height=92,
            object_name="modelApplicationAgentNotes",
            maximum=8000,
        )
        fields.addStretch(1)
        scroll.setWidget(content)
        root_layout.addWidget(scroll, 1)

        self._revision_text = (
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Профиль ещё не сохранён.",
            )
            if profile is None
            else QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Сохранённая версия профиля: {revision}.",
            ).format(revision=profile.revision)
        )
        self.status_label = QLabel(self._revision_text, self)
        self.status_label.setObjectName("modelApplicationProfileStatus")
        self.status_label.setWordWrap(True)
        root_layout.addWidget(self.status_label)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        self.buttons.accepted.connect(self._request_save)
        self.buttons.rejected.connect(self.reject)
        root_layout.addWidget(self.buttons)

        self.include_checkbox.toggled.connect(self._sync_accept)
        for editor in self._field_metadata:
            editor.textChanged.connect(self._sync_accept)
        self._sync_accept()

    @staticmethod
    def _state_from_values(
        values: ModelApplicationProfileValues,
    ) -> tuple[object, ...]:
        return (
            values.include_in_final_program,
            values.model_description,
            values.program_role,
            values.input_source,
            values.output_usage,
            values.uncertainty_policy,
            values.execution_constraints,
            values.agent_notes,
        )

    @property
    def saved_profile(self) -> ModelApplicationProfile | None:
        return self._profile

    def _add_field(
        self,
        layout: QVBoxLayout,
        label_text: str,
        value: str,
        placeholder: str,
        *,
        minimum_height: int,
        object_name: str,
        maximum: int,
    ) -> QPlainTextEdit:
        label = QLabel(label_text)
        label.setWordWrap(True)
        editor = QPlainTextEdit()
        editor.setObjectName(object_name)
        editor.setAccessibleName(label_text.replace("*", "").strip())
        editor.setPlainText(value)
        editor.setPlaceholderText(placeholder)
        editor.setMinimumHeight(minimum_height)
        label.setBuddy(editor)
        layout.addWidget(label)
        row = VoiceInputRow(
            editor,
            tooltip=QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Ввести содержимое поля голосом",
            ),
            accessible_name=QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Голосовой ввод: {field}",
            ).format(field=label_text.replace("*", "").strip()),
            parent=self,
        )
        row.requested.connect(self.voice_input_requested)
        layout.addWidget(row)
        counter = QLabel()
        counter.setObjectName(f"{object_name}Counter")
        counter.setAlignment(Qt.AlignmentFlag.AlignRight)
        layout.addWidget(counter)
        self._field_metadata[editor] = (label_text, maximum, counter)
        return editor

    def values(self) -> ModelApplicationProfileValues:
        return ModelApplicationProfileValues(
            include_in_final_program=self.include_checkbox.isChecked(),
            model_description=self.model_description_edit.toPlainText().strip(),
            program_role=self.program_role_edit.toPlainText().strip(),
            input_source=self.input_source_edit.toPlainText().strip(),
            output_usage=self.output_usage_edit.toPlainText().strip(),
            uncertainty_policy=self.uncertainty_policy_edit.toPlainText().strip(),
            execution_constraints=(
                self.execution_constraints_edit.toPlainText().strip()
            ),
            agent_notes=self.agent_notes_edit.toPlainText().strip(),
        )

    def _sync_accept(self) -> None:
        over_limit: tuple[str, int, int] | None = None
        for editor, (label, maximum, counter) in self._field_metadata.items():
            length = len(editor.toPlainText().strip())
            counter.setText(f"{length} / {maximum}")
            if length > maximum and over_limit is None:
                over_limit = (label.replace("*", "").strip(), length, maximum)
        integration_ready = all(
            editor.toPlainText().strip()
            for editor in (
                self.input_source_edit,
                self.output_usage_edit,
            )
        )
        include = self.include_checkbox.isChecked()
        dirty = self._current_state() != self._initial_state
        valid = (
            over_limit is None
            and (not include or integration_ready)
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(
            valid and dirty and not self._save_authority_revoked
        )
        if self._save_authority_revoked:
            self.status_label.setText(self.tr(
                "Проект изменился. Сохранение из этого окна отключено; введённый текст сохранён в форме. "
                "Откройте описание модели в текущем проекте."))
        elif over_limit is not None:
            label, length, maximum = over_limit
            self.status_label.setText(
                QCoreApplication.translate(
                    "ModelApplicationProfileDialog",
                    "Поле «{field}» слишком длинное: {length} из {maximum} символов.",
                ).format(field=label, length=length, maximum=maximum)
            )
        elif include and not integration_ready:
            self.status_label.setText(
                QCoreApplication.translate(
                    "ModelApplicationProfileDialog",
                    "Чтобы передать модель агенту, укажите источник входа и использование результата.",
                )
            )
        elif not dirty:
            self.status_label.setText(
                QCoreApplication.translate(
                    "ModelApplicationProfileDialog",
                    "Нет несохранённых изменений. {revision}",
                ).format(revision=self._revision_text)
            )
        else:
            self.status_label.setText(
                QCoreApplication.translate(
                    "ModelApplicationProfileDialog",
                    "Есть несохранённые изменения. {revision}",
                ).format(revision=self._revision_text)
            )

    def _current_state(self) -> tuple[object, ...]:
        return (
            self.include_checkbox.isChecked(),
            self.model_description_edit.toPlainText().strip(),
            self.program_role_edit.toPlainText().strip(),
            self.input_source_edit.toPlainText().strip(),
            self.output_usage_edit.toPlainText().strip(),
            self.uncertainty_policy_edit.toPlainText().strip(),
            self.execution_constraints_edit.toPlainText().strip(),
            self.agent_notes_edit.toPlainText().strip(),
        )

    def _request_save(self) -> None:
        self._sync_accept()
        if not self.buttons.button(
            QDialogButtonBox.StandardButton.Save
        ).isEnabled():
            return
        self.save_requested.emit(self.values())

    def show_save_conflict(self, profile: ModelApplicationProfile) -> None:
        if not isinstance(profile, ModelApplicationProfile):
            raise TypeError("profile must be a ModelApplicationProfile")
        self._profile = profile
        self._initial_state = self._state_from_values(profile.values)
        self._revision_text = QCoreApplication.translate(
            "ModelApplicationProfileDialog",
            "Сохранённая версия профиля: {revision}.",
        ).format(revision=profile.revision)
        self._sync_accept()
        self.status_label.setText(
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Профиль изменён в другом месте. Ваш текст остался в форме; "
                "проверьте его и сохраните поверх версии {revision}.",
            ).format(revision=profile.revision)
        )
        self.show()
        self.raise_()
        self.activateWindow()

    def show_save_error(self, message: str) -> None:
        self._sync_accept()
        self.status_label.setText(
            QCoreApplication.translate(
                "ModelApplicationProfileDialog",
                "Не удалось сохранить профиль: {error}",
            ).format(error=str(message))
        )
        self.show()
        self.raise_()
        self.activateWindow()

    def revoke_save_authority(self) -> None:
        """Keep unsaved text visible while permanently withdrawing this editor's save."""
        self._save_authority_revoked = True
        self._sync_accept()

    def mark_saved(self, profile: ModelApplicationProfile) -> None:
        if not isinstance(profile, ModelApplicationProfile):
            raise TypeError("profile must be a ModelApplicationProfile")
        self._profile = profile
        self._initial_state = self._state_from_values(profile.values)
        QDialog.accept(self)

    def force_close(self) -> None:
        confirmation = self._discard_confirmation
        self._discard_confirmation = None
        if confirmation is not None:
            confirmation.close()
        QDialog.reject(self)

    def reject(self) -> None:
        dirty = self._current_state() != self._initial_state
        if dirty:
            confirmation = self._discard_confirmation
            if confirmation is None:
                confirmation = QMessageBox(
                    QMessageBox.Icon.Question,
                    QCoreApplication.translate(
                        "ModelApplicationProfileDialog",
                        "Отменить изменения?",
                    ),
                    QCoreApplication.translate(
                        "ModelApplicationProfileDialog",
                        "Несохранённое описание модели будет потеряно.",
                    ),
                    QMessageBox.StandardButton.Discard
                    | QMessageBox.StandardButton.Cancel,
                    self,
                )
                confirmation.setObjectName(
                    "modelApplicationDiscardConfirmation"
                )
                confirmation.setModal(False)
                confirmation.setWindowModality(Qt.WindowModality.NonModal)
                confirmation.setDefaultButton(QMessageBox.StandardButton.Cancel)
                confirmation.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
                confirmation.finished.connect(self._on_discard_finished)
                self._discard_confirmation = confirmation
            confirmation.show()
            confirmation.raise_()
            confirmation.activateWindow()
            return
        QDialog.reject(self)

    def _on_discard_finished(self, result: int) -> None:
        self._discard_confirmation = None
        if result == int(QMessageBox.StandardButton.Discard):
            QDialog.reject(self)


__all__ = ["ModelApplicationProfileDialog"]
