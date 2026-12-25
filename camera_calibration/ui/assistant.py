"""Optional calibration panel and the existing shared Agent workspace."""
from __future__ import annotations

from hashlib import sha256
import json
from threading import Event

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Slot
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit, QPlainTextEdit, QListWidget, QFileDialog

from ai_agent.chat import AgentInvocationContext, AgentWorkspaceStore, AgentWorkspaceStateStore
from ai_agent.chat.workspace_state import default_workspace_state_path
from ai_agent.ui.workspace import AgentWorkspaceWindow
from camera_calibration.assistant import install_camera_agent
from camera_calibration.assistant.guidance import calibration_guidance
from camera_calibration.assistant.port import resolve_camera_agent_runtime
from camera_calibration.assistant.specs import camera_action_specs
from camera_calibration.assistant.photo_jobs import CameraEquipmentPhotoService
from runtime.agent_hosts.general_stop import general_stop


class CameraCalibrationAgentWorkspace(AgentWorkspaceWindow):
    is_general = False

    def __init__(self, *, runtime, port, adapter=None, parent=None, initial_task="", store=None, state_store=None):
        self.camera_port = port
        self._camera_session_id = str(port.revision()[0])
        self._camera_owner_paused = False
        self._photo_jobs = {}
        self._photo_job = ""
        self.camera_adapter = adapter or install_camera_agent(runtime, port, parent=parent)
        session = "camera-" + sha256(str(port.revision()[0]).encode()).hexdigest()[:24]
        store = store or AgentWorkspaceStore(session_id=session)
        state = state_store or AgentWorkspaceStateStore(default_workspace_state_path().with_name("camera_workspace_state.json"))
        super().__init__(runtime=runtime, context=port.capture_snapshot(session_id=session),
                         store=store, state_store=state, parent=parent, initial_task=initial_task)
        jobs = self._photo_jobs
        self.destroyed.connect(lambda *_: [row[0].set() for row in jobs.values()])
        self.photo_service = CameraEquipmentPhotoService(self)
        self.photo_service.completed.connect(self._photo_prepared)
        self.photo_service.finished.connect(self._photo_finished)
        self.photo_button = QPushButton(self)
        self.photo_button.setObjectName("cameraAssistantEquipmentPhoto")
        self.photo_button.clicked.connect(self.choose_equipment_photo)
        self.layout().addWidget(self.photo_button)
        context_tab = QWidget(self)
        context_layout = QVBoxLayout(context_tab)
        self.camera_context_view = QPlainTextEdit(context_tab)
        self.camera_context_view.setReadOnly(True)
        self.camera_context_view.setObjectName("cameraAssistantContext")
        self.context_refresh = QPushButton(context_tab)
        self.context_refresh.setObjectName("cameraAssistantContextRefresh")
        self.context_refresh.clicked.connect(self._refresh_requested)
        context_layout.addWidget(self.context_refresh); context_layout.addWidget(self.camera_context_view)
        self._camera_tab_index = self.views.tabs.addTab(context_tab, "")
        self.views.frame_attachment.capture_action.setVisible(False)
        self.views.frame_attachment.sequence_action.setVisible(False)
        self.retranslate_ui()
        self.refresh_context()

    def _invocation_context_payload(self, context_payload):
        return AgentInvocationContext(surface="camera_calibration", action="chat", project_bound=True,
            safety_scope="calibration_owner", competence="camera_calibration", role_hint="agent",
            allowed_actions=tuple(spec.kind for spec in camera_action_specs()) + ("agent.request_user_input",),
            policy_gates={"enforce_allowed_actions": True})

    def _submit_task(self, text, *, input_channel="text"):
        if self._camera_owner_paused:
            raise ValueError("camera.owner_hidden")
        self.camera_port.require_active()
        if self.is_photo_busy:
            raise ValueError(self.tr("Фото оборудования ещё подготавливается. Дождитесь окончания или остановите подготовку."))
        # A continuation reads the current owner; old chat records do not issue
        # a new source lease, image consent or preview authority.
        if not self.is_chat_busy():
            self.refresh_context(continuation=input_channel == "continuation")
        return super()._submit_task(text, input_channel=input_channel)

    def _refresh_requested(self):
        if self.has_live_task():
            self.views.status_label.setText(self.tr(
                "Состояние не обновлено: помощник ещё работает с прежним. Обновите его после ответа."))
            return
        self.refresh_context()

    def refresh_context(self, *, continuation=False):
        if str(self.camera_port.revision()[0]) != self._camera_session_id:
            raise ValueError("camera.session_changed")
        self.cancel_stale_equipment_photo()
        if self.camera_adapter.refresh_equipment_context():
            self.views.frame_attachment.clear()
        self.set_invocation_context(self.camera_port.capture_snapshot(session_id=self.store.session_id),
                                    _continuation=continuation)
        if hasattr(self, "camera_context_view"):
            self.camera_context_view.setPlainText(json.dumps({"state": self.camera_port.capture_context(),
                "equipment_facts": self.camera_adapter.facts}, ensure_ascii=False, indent=2))

    def set_invocation_context(self, context, *, _continuation: bool = False):
        super().set_invocation_context(context, _continuation=_continuation)
        self.views.frame_attachment.capture_action.setVisible(False)
        self.views.frame_attachment.sequence_action.setVisible(False)

    def retranslate_ui(self):
        super().retranslate_ui()
        self.setWindowTitle(self.tr("Помощник калибровки камеры"))
        if hasattr(self, "photo_button"):
            text = self.tr("Фото оборудования или страницы параметров…")
            if self.is_photo_busy:
                text = self.tr("Остановить подготовку фото") if self._photo_job else self.tr("Завершение подготовки фото…")
            self.photo_button.setText(text)
            self.photo_button.setEnabled(not self.is_photo_busy or bool(self._photo_job))
            self.photo_button.setAccessibleName(self.photo_button.text())
            self.photo_button.setToolTip(self.tr("Передача модели происходит при отправке запроса через общее согласие на изображения."))
        if hasattr(self, "context_refresh"):
            self.context_refresh.setText(self.tr("Обновить состояние и факты"))
            self.context_refresh.setAccessibleName(self.context_refresh.text())
            self.camera_context_view.setAccessibleName(self.tr("Состояние калибровки и происхождение фактов"))
            self.views.tabs.setTabText(self._camera_tab_index, self.tr("Калибровка"))

    def choose_equipment_photo(self):
        if self.is_photo_busy:
            self._cancel_equipment_photo()
            return
        try:
            if self._camera_owner_paused:
                raise ValueError("camera.owner_hidden")
            self.camera_port.require_active()
            revision = self.camera_port.revision()
            path, _ = QFileDialog.getOpenFileName(self, self.tr("Фото оборудования"), "", self.tr("Изображения (*.png *.jpg *.jpeg *.webp)"))
            if not path:
                return
            if self._camera_owner_paused:
                raise ValueError("camera.owner_hidden")
            self.camera_port.require_revision(revision)
            cancelled = Event()
            job_id = self.photo_service.start(path, revision, self.tr("Оборудование / страница параметров"), cancelled)
            self._photo_jobs[job_id] = cancelled, self.photo_service, revision
            self._photo_job = job_id
            self.views.frame_attachment.clear()
            self.views.send_btn.set_available(False)
            self.views.status_label.setText(self.tr("Подготовка фото оборудования…"))
            self.retranslate_ui()
        except (ValueError, RuntimeError) as exc:
            self.views.status_label.setText(self.tr("Фото недоступно: {reason}").format(reason=str(exc)))

    @property
    def is_photo_busy(self):
        return bool(self._photo_jobs)

    def _cancel_equipment_photo(self):
        for cancelled, _signals, _revision in self._photo_jobs.values():
            cancelled.set()
        if hasattr(self, "photo_service"):
            self.photo_service.cancel()
        self._photo_job = ""
        if hasattr(self, "photo_button"):
            self.retranslate_ui()

    def cancel_stale_equipment_photo(self):
        if self._photo_job:
            try:
                self.camera_port.require_revision(self._photo_jobs[self._photo_job][2])
            except ValueError:
                self._cancel_equipment_photo()

    @Slot(str, object, str)
    def _photo_prepared(self, job_id, result, error):
        if job_id != self._photo_job:
            return
        try:
            if self._camera_owner_paused:
                raise ValueError("camera.owner_hidden")
            self.camera_port.require_revision(self._photo_jobs[job_id][2])
            if error:
                raise ValueError(error)
            frame, thumbnail = result
            self.camera_adapter.register_image(frame)
            attachment = self.views.frame_attachment
            attachment.clear(); attachment.frame = frame; attachment.frames = (frame,)
            from PySide6.QtGui import QPixmap
            attachment.thumbnail.setPixmap(QPixmap.fromImage(thumbnail))
            attachment.retranslate_ui()
            self.views.status_label.setText(self.tr("Фото выбрано. Отправка требует общего согласия на изображения."))
        except ValueError as exc:
            self.views.status_label.setText(self.tr("Фото недоступно: {reason}").format(reason=str(exc)))

    @Slot(str)
    def _photo_finished(self, job_id):
        self._photo_jobs.pop(job_id, None)
        if job_id == self._photo_job:
            self._photo_job = ""
        self.retranslate_ui()
        if not self.is_photo_busy and not self._camera_owner_paused:
            self.views.send_btn.set_available(True)

    @Slot()
    def _follow_general_stop(self):
        if general_stop().active():
            self.camera_adapter.cancel_owned_collections()  # They outlive the request that began them.
        super()._follow_general_stop()

    def stop_task(self):
        self._cancel_equipment_photo()
        self.camera_adapter.cancel_owned_collections()
        super().stop_task()
        if self.is_photo_busy:
            self.views.send_btn.set_available(False)

    def closeEvent(self, event):
        self._cancel_equipment_photo()
        self.camera_adapter.cancel_owned_collections()
        super().closeEvent(event)

    def describe_active_shutdown_tasks(self):
        tasks = super().describe_active_shutdown_tasks()
        if self.is_photo_busy:
            tasks.append(self.tr("Фото оборудования подготавливается; выход отменит подготовку."))
        return tasks


def open_camera_calibration_assistant(parent, *, runtime=None, port, initial_task="", adapter=None):
    runtime = runtime or resolve_camera_agent_runtime(parent)
    if runtime is None:
        raise ValueError("camera.agent_runtime_unavailable")
    window = getattr(parent, "camera_agent_workspace", None)
    if (not isinstance(window, CameraCalibrationAgentWorkspace) or window.camera_port is not port
            or window._camera_session_id != str(port.revision()[0])):
        if isinstance(window, CameraCalibrationAgentWorkspace):
            window.close()
        window = CameraCalibrationAgentWorkspace(runtime=runtime, port=port, adapter=adapter,
                                                 initial_task=initial_task, parent=parent)
        parent.camera_agent_workspace = window
    else:
        if not window.has_live_task():
            window.refresh_context()
        if initial_task:
            window.set_initial_task(initial_task)
    if window.parentWidget() is not parent and not window.parentWidget().isVisible():
        # A closed embedded pane returns to the ordinary window entry point.
        window.setParent(parent, Qt.WindowType.Window)
        window.views.history_panel.show()
    window.show(); window.raise_(); window.activateWindow()
    return window


class CameraAssistantPanel(QWidget):
    """Low-action local guide; opening this panel performs no model/network call."""
    def __init__(self, *, port, runtime=None, parent=None, transport=None):
        super().__init__(parent)
        self.port = port
        self._owner_paused = False
        self._chat_window = None
        self.runtime = runtime or resolve_camera_agent_runtime(parent)
        self.adapter = install_camera_agent(self.runtime, port, parent=self, transport=transport) if self.runtime else None
        # Public documents remain available without LLM configuration.
        if self.adapter is None:
            from camera_calibration.assistant.adapter import CameraCalibrationAgentAdapter
            self.adapter = CameraCalibrationAgentAdapter(port, parent=self, transport=transport)
        self.setObjectName("cameraAssistantPanel")
        layout = QVBoxLayout(self)
        self.guidance = QLabel(self); self.guidance.setWordWrap(True)
        self.guidance.setObjectName("cameraAssistantGuidance")
        self.description = QLineEdit(self); self.description.setObjectName("cameraAssistantEquipmentDescription")
        self.open_chat = QPushButton(self); self.open_chat.setObjectName("cameraAssistantOpenChat")
        self.search = QPushButton(self); self.search.setObjectName("cameraAssistantSearch")
        self.read = QPushButton(self); self.read.setObjectName("cameraAssistantReadDocument")
        self.stop = QPushButton(self); self.stop.setObjectName("cameraAssistantStopResearch")
        row = QHBoxLayout(); row.addWidget(self.search); row.addWidget(self.stop)
        self.results = QListWidget(self); self.results.setObjectName("cameraAssistantResearchResults")
        self.evidence = QPlainTextEdit(self); self.evidence.setReadOnly(True)
        self.evidence.setObjectName("cameraAssistantEvidence")
        for widget in (self.guidance, self.description, self.open_chat): layout.addWidget(widget)
        layout.addLayout(row); layout.addWidget(self.results); layout.addWidget(self.read); layout.addWidget(self.evidence, 1)
        self.open_chat.clicked.connect(self._open_chat)
        self.search.clicked.connect(self._search)
        self.read.clicked.connect(self._read)
        self.stop.clicked.connect(self.adapter.cancel_research)
        self.adapter.research.changed.connect(self._research_changed)
        self._research_job = ""
        self.retranslate_ui(); self.refresh_context()

    def retranslate_ui(self):
        self.description.setPlaceholderText(self.tr("Модель камеры и объектива (необязательно)"))
        self.description.setAccessibleName(self.tr("Описание камеры и объектива"))
        self.open_chat.setText(self.tr("Открыть помощника"))
        self.open_chat.setEnabled(True)
        self.search.setText(self.tr("Найти паспорт")); self.read.setText(self.tr("Прочитать выбранный документ"))
        self.stop.setText(self.tr("Стоп"))
        for button in (self.open_chat, self.search, self.read, self.stop):
            button.setAccessibleName(button.text())
        self.results.setAccessibleName(self.tr("Найденные публичные документы"))
        self.evidence.setAccessibleName(self.tr("Источники и ограничения"))
        self.search.setToolTip(self.tr("Публичный поиск DuckDuckGo. Передаётся только введённый текст; маршрут ещё не квалифицирован live."))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui(); self.refresh_context()
        super().changeEvent(event)

    def refresh_context(self):
        try:
            context = self.port.capture_context()
            window = self._chat_window or getattr(self.window(), "camera_agent_workspace", None)
            if window is not None and window._camera_session_id != str(context["session_id"]):
                self._retire_session_window(window)
                window = None
            if window is not None:
                window.cancel_stale_equipment_photo()
            if self.adapter.refresh_equipment_context():
                self._research_job = ""
                self.results.clear()
                self.evidence.clear()
            self.setEnabled(not self._owner_paused)
            guidance = calibration_guidance(context)
            code = guidance["next_pose_code"]
            messages = {"show_target": self.tr("Покажите мишень камере."), "tilt_target": self.tr("Наклоните мишень — текущие виды слишком похожи."),
                "change_target_distance": self.tr("Измените расстояние до мишени."), "collect_training": self.tr("Добавьте новые ракурсы для расчёта."),
                "collect_independent_validation": self.tr("Снимите новые кадры для независимой проверки."), "solve_then_validate": self.tr("Выполните расчёт, затем независимую проверку.")}
            if code == "move_diagnostic_region":
                region = guidance["diagnostic_region"]
                text = self.tr("Добавьте мишень в область {column}×{row} карты 8×6, меняя наклон и расстояние.").format(
                    column=region["column"] + 1, row=region["row"] + 1)
            elif code.startswith("move_target_cell_"):
                position = int(code.rsplit("_", 1)[1])
                positions = [self.tr("верхний левый"), self.tr("верхний"), self.tr("верхний правый"), self.tr("левый"), self.tr("центр"),
                             self.tr("правый"), self.tr("нижний левый"), self.tr("нижний"), self.tr("нижний правый")]
                text = self.tr("Переместите мишень в {position} участок изображения.").format(position=positions[position])
            else:
                text = messages[code]
            uncertainty = (self.tr("Есть условная оценка случайной ошибки при допущениях модели; систематическая ошибка не оценена.")
                           if guidance["uncertainty"] == "conditional_local_linear_model" else self.tr("Неопределённость ещё не оценена."))
            self.guidance.setText(text + "\n" + uncertainty + " " + self.tr("Ручные фиксации: {locks}").format(locks=", ".join(context.get("locks", {})) or "—"))
        except ValueError:
            self.guidance.setText(self.tr("Контекст калибровки недоступен.")); self.setEnabled(False)

    def _retire_session_window(self, window):
        # Clear handles before Stop can synchronously refresh the owner. The
        # closed QObject stays owned until workers drain; its history stays in
        # the ordinary workspace store, without authority for the new set.
        owner = self.window()
        window._camera_owner_paused = True
        if self._chat_window is window:
            self._chat_window = None
        if getattr(owner, "camera_agent_workspace", None) is window:
            owner.camera_agent_workspace = None
        side = getattr(owner, "assistant_side", None)
        if side is not None:
            with QSignalBlocker(side):
                side.setChecked(False)
        host = getattr(owner, "assistant_host", None)
        if host is not None:
            host.hide()
        window.stop_task()
        window.close()

    def _open_chat(self):
        try:
            self._require_panel_active()
            if self.runtime is None:
                self.runtime = resolve_camera_agent_runtime(self.parent(), initialize=True)
                if self.runtime is None:
                    self.evidence.setPlainText(self.tr("Общий runtime помощника недоступен. Локальные подсказки и поиск остаются доступны."))
                    return
                install_camera_agent(self.runtime, self.port, adapter=self.adapter)
            self._chat_window = open_camera_calibration_assistant(self.window(), runtime=self.runtime, port=self.port, adapter=self.adapter,
                                                                 initial_task=self.description.text())
        except ValueError:
            self.evidence.setPlainText(self.tr("Помощник недоступен в текущем состоянии калибровки."))

    def _search(self):
        try:
            self._require_panel_active()
            self._research_job = self.adapter.research.start("search", self.description.text())["job_id"]
            self.evidence.setPlainText(self.tr("Поиск публичной документации…"))
        except ValueError as exc:
            self.evidence.setPlainText(str(exc))

    def _read(self):
        try:
            self._require_panel_active()
        except ValueError:
            self.evidence.setPlainText(self.tr("Исследование недоступно в текущем режиме."))
            return
        item = self.results.currentItem()
        if item is None:
            return
        try:
            self._research_job = self.adapter.research.start("read", item.data(Qt.ItemDataRole.UserRole))["job_id"]
            self.evidence.setPlainText(self.tr("Чтение выбранного документа…"))
        except ValueError as exc:
            self.evidence.setPlainText(str(exc))

    def _research_changed(self):
        if not self._research_job:
            return
        try:
            status = self.adapter.research.status(self._research_job)
        except ValueError:
            return
        if status["state"] != "completed":
            self.evidence.setPlainText(self.tr("Исследование: {state}; {reason}").format(state=status["state"], reason=status.get("error_code", "")))
            return
        output = status["output"]
        if "results" in output:
            self.results.clear()
            for row in output["results"]:
                self.results.addItem(row["url"])
                self.results.item(self.results.count() - 1).setData(Qt.ItemDataRole.UserRole, row["document_ref"])
            self.evidence.setPlainText(self.tr("Найдено ссылок: {count}. Выберите и прочитайте документ; параметры ещё не проверены.").format(count=len(output["results"])))
        else:
            self.adapter._sources[output["sha256"]] = dict(output)
            self.evidence.setPlainText("\n".join((output["url"], "SHA-256: " + output["sha256"], output["locator"], output["text"])))

    def closeEvent(self, event):
        self.pause_for_owner_hide()
        super().closeEvent(event)

    def _require_panel_active(self):
        if self._owner_paused:
            raise ValueError("camera.owner_hidden")
        self.port.require_active()

    @property
    def is_busy(self):
        if self.adapter.research.is_busy:
            return True
        window = self._chat_window or getattr(self.window(), "camera_agent_workspace", None)
        try:
            return bool(window and (window.is_photo_busy or window.is_chat_busy() or window._delegated_execution.waiter.active
                or window._task_state.phase in {"awaiting_confirmation", "awaiting_user_input", "awaiting_job"}))
        except RuntimeError:
            return False

    def pause_for_owner_hide(self):
        self._owner_paused = True
        self.adapter.cancel_research()
        self.adapter.cancel_owned_collections()
        window = self._chat_window or getattr(self.window(), "camera_agent_workspace", None)
        if window is not None:
            window._camera_owner_paused = True
            window.stop_task()
            window.hide()
        self.setEnabled(False)

    def resume_for_owner_show(self):
        self._owner_paused = False
        self.refresh_context()
        window = self._chat_window or getattr(self.window(), "camera_agent_workspace", None)
        if window is not None:
            window._camera_owner_paused = False
            if window.parentWidget().objectName() == "calibrationAssistantHost" and getattr(self.window(), "assistant_side", None).isChecked():
                window.show()
