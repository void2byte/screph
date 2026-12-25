"""Sequence owner values and widgets for the shared applied-action presenter."""
from __future__ import annotations

from copy import deepcopy
import json

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from ui_common.action_presentation import ActionPresentationStep



def _value(value):
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 180 else text[:177] + "…"


class SequenceActionPresentation:
    def __init__(self, panel):
        self.panel = panel
        self.workspace = panel.mw.sequence_workspace
        self.video = panel.video_cv_workspace

    def capture(self, kind):
        snapshot = self.workspace.snapshot
        if snapshot is None:
            return None
        scope = snapshot.context.scope
        return {
            "context": snapshot.context.digest,
            "provider_id": snapshot.selected_provider_id,
            "run_id": snapshot.selected_run_id,
            "baseline_run_id": snapshot.baseline_ref.run_id if snapshot.baseline_ref else "",
            "experiment_digest": snapshot.experiment_library.content_hash if snapshot.experiment_library else "",
            "scope": deepcopy(scope.to_dict()) if scope else None,
            "configuration": deepcopy(self.video.sequence_configuration()),
            "method_text": self.video.provider_box.currentText(),
            "direction_text": self.video.direction_box.currentText(),
        }

    def describe(self, kind, before, result):
        if before is None:
            return []
        after = self.capture(kind)
        if after is None:
            return []
        workspace, video = self.workspace, self.video

        def current():
            return (isValid(self.panel) and isValid(workspace)
                    and self.panel.mw.sequence_workspace is workspace
                    and self.panel.video_cv_workspace is video
                    and self.capture(kind) == after)

        steps = []

        def add(resolve, text):
            widget = resolve()
            if isinstance(widget, QWidget) and isValid(widget):
                steps.append(ActionPresentationStep(widget.window(), resolve, text, current))

        if before["provider_id"] != after["provider_id"]:
            add(lambda: workspace.method_list,
                QCoreApplication.translate('AgentSequencePresentation', "Операция последовательности кадров") + f": {before['method_text']} → {after['method_text']}")
        if before["run_id"] != after["run_id"]:
            add(lambda: workspace.run_table,
                QCoreApplication.translate('AgentSequencePresentation', "Выбранный запуск") + f": {before['run_id']} → {after['run_id']}")
        if before["baseline_run_id"] != after["baseline_run_id"]:
            add(lambda: workspace.compare_baseline_label,
                QCoreApplication.translate('AgentSequencePresentation', "Базовый запуск") + f": {before['baseline_run_id'] or '—'} → {after['baseline_run_id'] or '—'}")
            add(lambda: workspace.compare_table, QCoreApplication.translate('AgentSequencePresentation', "Сравнение выбранного запуска с базовым"))
        if before["experiment_digest"] != after["experiment_digest"]:
            add(lambda: workspace.experiment_table, QCoreApplication.translate('AgentSequencePresentation', "Сохранён исследовательский эксперимент без оценки качества"))
        before_config, after_config = before["configuration"], after["configuration"]
        for name, value in after_config["params"].items():
            old_value = before_config["params"].get(name)
            if old_value == value:
                continue
            control = video.sequence_parameter_widget(name)
            label = control.accessibleName().strip() if isinstance(control, QWidget) and isValid(control) else ""
            if name == "seed_bbox":
                label = QCoreApplication.translate('AgentSequencePresentation', "Начальная рамка в координатах изображения")
            add(lambda name=name: video.sequence_parameter_widget(name),
                f"{label or name}: {_value(old_value)} → {_value(value)}")
        if before_config["stride"] != after_config["stride"]:
            add(lambda: video.stride_spin,
                QCoreApplication.translate('AgentSequencePresentation', "Шаг по кадрам") + f": {before_config['stride']} → {after_config['stride']}")
        if before_config["direction"] != after_config["direction"]:
            add(lambda: video.direction_box,
                QCoreApplication.translate('AgentSequencePresentation', "Направление обработки") + f": {before['direction_text']} → {after['direction_text']}")
        if before["scope"] != after["scope"]:
            previous, scope = before["scope"], after["scope"]
            if previous and scope:
                if (previous["start_frame"], previous["end_frame"]) != (scope["start_frame"], scope["end_frame"]):
                    add(lambda: workspace.scope_label, QCoreApplication.translate('AgentSequencePresentation', "Диапазон обработки")
                        + f": {previous['start_frame']}–{previous['end_frame']} → {scope['start_frame']}–{scope['end_frame']}")
                if previous["anchor_frame"] != scope["anchor_frame"]:
                    add(lambda: workspace.active_input_label, QCoreApplication.translate('AgentSequencePresentation', "Текущий кадр")
                        + f": {previous['anchor_frame']} → {scope['anchor_frame']}")
            else:
                add(lambda: workspace.scope_label, QCoreApplication.translate('AgentSequencePresentation', "Диапазон обработки")
                    + f": {_value(previous)} → {_value(scope)}")
        if not steps:
            targets = {"cv.sequence.run": "run_button", "cv.sequence.cancel": "cancel_run_button",
                       "cv.sequence.publish_recipe": "method_list"}
            widget = getattr(workspace, targets.get(kind, "status_label"), None)
            # Embedded Workbench hides duplicate run controls; its real owner
            # status remains visible. Presentation does not unhide controls.
            if not isinstance(widget, QWidget) or widget.isHidden():
                widget = workspace.status_label
            text = str(result.message or kind)
            if kind == "cv.sequence.run":
                text = QCoreApplication.translate('AgentSequencePresentation', "Запуск последовательности кадров передан на обработку")
                text += "\n" + str(result.output_payload.get("runtime_run_id", ""))[:80]
            elif kind == "cv.sequence.cancel" and result.output_payload.get("cancellation_requested"):
                text = QCoreApplication.translate('AgentSequencePresentation', "Запрошена отмена запуска последовательности кадров")
            elif kind == "cv.sequence.prepare_replay_program":
                text = QCoreApplication.translate('AgentSequencePresentation', "Подготовка воспроизводимой программы передана на обработку")
            elif kind == "cv.sequence.verify_source":
                text = QCoreApplication.translate('AgentSequencePresentation', "Проверка содержимого источника кадров передана на обработку")
            elif kind == "cv.sequence.cancel_source_verification" and result.output_payload.get("cancellation_requested"):
                text = QCoreApplication.translate('AgentSequencePresentation', "Запрошена отмена проверки источника кадров")
            elif kind == "cv.sequence.cancel_replay" and result.output_payload.get("cancellation_requested"):
                text = QCoreApplication.translate('AgentSequencePresentation', "Запрошена отмена подготовки воспроизводимой программы")
            add(lambda: widget, text)
        return steps[:12]
