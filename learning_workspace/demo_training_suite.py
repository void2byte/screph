"""One-key sequential training scenarios for the bundled editable demo dataset."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QCoreApplication, QObject, QT_TRANSLATE_NOOP, QTimer, Signal

from training_experiments.execution import (
    LOCAL_ATTACHED,
    LOCAL_EXECUTOR,
)


@dataclass(frozen=True, slots=True)
class DemoTrainingScenario:
    name: str
    augmentation: bool
    learning_rate: float
    seed: int
    epochs: int = 1
    batch_size: int = 4
    image_size: int = 64


DEFAULT_DEMO_SCENARIOS = (
    DemoTrainingScenario(
        name=QT_TRANSLATE_NOOP("LearningMessages", "CPU baseline · без аугментаций"),
        augmentation=False,
        learning_rate=0.001,
        seed=1701,
    ),
    DemoTrainingScenario(
        name=QT_TRANSLATE_NOOP("LearningMessages", "CPU augmentation · безопасные преобразования"),
        augmentation=True,
        learning_rate=0.0005,
        seed=1702,
    ),
)


class DemoTrainingSuiteRunner(QObject):
    """Drive real panel buttons and the real controller, one scenario at a time."""

    started = Signal(int)
    scenario_started = Signal(int, int, str)
    scenario_completed = Signal(int, int, str)
    status_changed = Signal(str)
    completed = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    running_changed = Signal(bool)

    def __init__(
        self,
        *,
        panel,
        controller_provider: Callable[[], object | None],
        prepare_dataset: Callable[[], bool],
        scenarios: tuple[DemoTrainingScenario, ...] = DEFAULT_DEMO_SCENARIOS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        if not scenarios:
            raise ValueError("Demo training suite requires at least one scenario")
        self._panel = panel
        self._controller_provider = controller_provider
        self._prepare_dataset = prepare_dataset
        self._scenarios = tuple(scenarios)
        self._controller = None
        self._index = -1
        self._results: list[object] = []
        self._running = False
        self._readiness_attempts = 0
        self._readiness_timer = QTimer(self)
        self._readiness_timer.setInterval(200)
        self._readiness_timer.timeout.connect(self._try_start_current_scenario)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def scenarios(self) -> tuple[DemoTrainingScenario, ...]:
        return self._scenarios

    def start(self) -> bool:
        if self._running:
            return False
        try:
            if not self._prepare_dataset():
                raise RuntimeError(QCoreApplication.translate(
                    "LearningMessages",
                    "Учебный датасет не удалось открыть",
                ))
            controller = self._controller_provider()
            if controller is None:
                raise RuntimeError(QCoreApplication.translate(
                    "LearningMessages",
                    "Контроллер обучения недоступен",
                ))
            if bool(getattr(controller, "is_running", False)):
                raise RuntimeError(QCoreApplication.translate(
                    "LearningMessages",
                    "Другое обучение уже выполняется",
                ))
            self._controller = controller
            controller.preprocessing_preview_ready.connect(self._accept_preview)
            controller.completed.connect(self._on_scenario_completed)
            controller.failed.connect(self._on_failed)
            controller.cancelled.connect(self._on_cancelled)
            self._results.clear()
            self._index = 0
            self._running = True
            self.running_changed.emit(True)
            self.started.emit(len(self._scenarios))
            self._prepare_current_scenario()
            return True
        except Exception as error:
            self._finish_failed(str(error))
            return False

    def _prepare_current_scenario(self) -> None:
        scenario = self._scenarios[self._index]
        self._set_combo(self._panel.architecture_combo, "mobilenet_v3_small")
        self._set_combo(self._panel.device_combo, "cpu")
        self._set_combo(self._panel.executor_combo, LOCAL_EXECUTOR)
        self._set_combo(self._panel.local_lifecycle_combo, LOCAL_ATTACHED)
        self._panel.pretrained_checkbox.setChecked(False)
        self._panel.epochs_spin.setValue(scenario.epochs)
        self._panel.batch_spin.setValue(scenario.batch_size)
        self._panel.learning_rate_spin.setValue(scenario.learning_rate)
        self._panel.image_size_spin.setValue(scenario.image_size)
        self._panel.validation_spin.setValue(0.20)
        self._panel.test_fraction_spin.setValue(0.20)
        self._panel.seed_spin.setValue(scenario.seed)
        self._panel.augmentation_checkbox.setChecked(scenario.augmentation)
        self._readiness_attempts = 0
        self.scenario_started.emit(
            self._index + 1,
            len(self._scenarios),
            QCoreApplication.translate("LearningMessages", scenario.name),
        )
        self.status_changed.emit(
            QCoreApplication.translate(
                "LearningMessages",
                "Demo {value}/{count} · готовим {name}",
            ).format(
                value=self._index + 1,
                count=len(self._scenarios),
                name=QCoreApplication.translate('LearningMessages', scenario.name),
            )
        )
        self._readiness_timer.start()
        self._try_start_current_scenario()

    @staticmethod
    def _set_combo(combo, value: str) -> None:
        index = combo.findData(value)
        if index < 0:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "В интерфейсе нет обязательного значения: {value}",
            ).format(value=value))
        combo.setCurrentIndex(index)

    def _try_start_current_scenario(self) -> None:
        if not self._running:
            self._readiness_timer.stop()
            return
        controller = self._controller
        if controller is None or bool(getattr(controller, "is_running", False)):
            return
        self._readiness_attempts += 1
        readiness = self._panel.refresh_readiness()
        if readiness.can_start and self._panel.start_button.isEnabled():
            self._readiness_timer.stop()
            self.status_changed.emit(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Demo {value}/{count} · фиксируем DatasetVersion",
                ).format(value=self._index + 1, count=len(self._scenarios))
            )
            self._panel.start_button.click()
            return
        if self._readiness_attempts >= 300:
            blockers = "; ".join(readiness.blockers) or QCoreApplication.translate(
                "LearningMessages",
                "неизвестная причина",
            )
            self._finish_failed(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Учебный сценарий не стал готов за 60 секунд: ",
                ) + blockers
            )

    def _accept_preview(self, _payload: object) -> None:
        if not self._running:
            return
        self.status_changed.emit(
            QCoreApplication.translate(
                "LearningMessages",
                "Demo {value}/{count} · предпросмотр проверен, запускаем обучение",
            ).format(value=self._index + 1, count=len(self._scenarios))
        )
        QTimer.singleShot(0, self._panel.training_continue_button.click)

    def _on_scenario_completed(self, result: object) -> None:
        if not self._running:
            return
        self._results.append(result)
        run_id = str(getattr(result, "run_id", "") or "unknown")
        self.scenario_completed.emit(
            self._index + 1,
            len(self._scenarios),
            run_id,
        )
        if self._index + 1 >= len(self._scenarios):
            QTimer.singleShot(0, self._finish_completed_when_idle)
            return
        self._index += 1
        QTimer.singleShot(0, self._prepare_next_when_idle)

    def _prepare_next_when_idle(self) -> None:
        if not self._running:
            return
        controller = self._controller
        if controller is not None and bool(getattr(controller, "is_running", False)):
            QTimer.singleShot(100, self._prepare_next_when_idle)
            return
        self._prepare_current_scenario()

    def _finish_completed_when_idle(self) -> None:
        if not self._running:
            return
        controller = self._controller
        if controller is not None and bool(getattr(controller, "is_running", False)):
            QTimer.singleShot(100, self._finish_completed_when_idle)
            return
        results = tuple(self._results)
        self._disconnect_controller()
        self._running = False
        self.running_changed.emit(False)
        self.status_changed.emit(
            QCoreApplication.translate(
                "LearningMessages",
                "Demo завершён · {count} сценария обучения прошли последовательно",
            ).format(count=len(results))
        )
        self.completed.emit(results)

    def _on_failed(self, message: str) -> None:
        if self._running:
            self._finish_failed(str(message))

    def _on_cancelled(self) -> None:
        if not self._running:
            return
        self._readiness_timer.stop()
        self._disconnect_controller()
        self._running = False
        self.running_changed.emit(False)
        self.status_changed.emit(QCoreApplication.translate("LearningMessages", "Demo остановлен"))
        self.cancelled.emit()

    def _finish_failed(self, message: str) -> None:
        self._readiness_timer.stop()
        self._disconnect_controller()
        was_running = self._running
        self._running = False
        if was_running:
            self.running_changed.emit(False)
        self.status_changed.emit(QCoreApplication.translate(
            "LearningMessages",
            "Demo завершён с ошибкой: ",
        ) + str(message))
        self.failed.emit(str(message))

    def _disconnect_controller(self) -> None:
        controller = self._controller
        self._controller = None
        if controller is None:
            return
        for signal, callback in (
            (controller.preprocessing_preview_ready, self._accept_preview),
            (controller.completed, self._on_scenario_completed),
            (controller.failed, self._on_failed),
            (controller.cancelled, self._on_cancelled),
        ):
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass


__all__ = [
    "DEFAULT_DEMO_SCENARIOS",
    "DemoTrainingScenario",
    "DemoTrainingSuiteRunner",
]
