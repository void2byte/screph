"""Workbench companion window. A journal is evidence, never authority to run an action."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QFileDialog, QHeaderView, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from application_plugins.window_kinds import mark_window
from runtime.program.control import ProgramControl
from runtime.program.history import ActivityReader, HistoryView
from ..activity import ProjectLink, read_activity
from .activity_details import ActivityDetails
from .observed_frame import ObservedFrame, verified_image

_ROLE = Qt.ItemDataRole.UserRole


def _label(parent):
    label = QLabel(parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _button(layout, name, slot):
    button = QPushButton()
    button.setObjectName(name)
    button.clicked.connect(slot)
    layout.addWidget(button)
    return button


def _column(parent):
    container = QWidget(parent)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    return layout


class _MapJobs:
    """Serialize map work and reader disposal on one thread, even on parent destruction."""

    def __init__(self, source):
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="project-map")
        self._pending = []
        self.reader = ActivityReader(source) if source is not None else None

    def submit(self, fn, *args, **kwargs):
        self._pending = [job for job in self._pending if not job.done()]
        job = self._pool.submit(fn, *args, **kwargs)
        self._pending.append(job)
        return job

    def set_source(self, source):
        if self.reader is not None:
            # Cleanup must survive cancellation of queued reads, images and catalogs.
            self._pool.submit(self.reader.close)
        self.reader = ActivityReader(source) if source is not None else None

    def close(self):
        if self._pool is None:
            return
        for job in self._pending:
            job.cancel()
        self._pending.clear()
        self.set_source(None)
        self._pool.shutdown(wait=False)
        self._pool = None


class ProjectMapWindow(QMainWindow):
    """Pass a control only to a dedicated view of the same run."""

    def __init__(self, parent=None, *, source: HistoryView | None = None,
                 project: ProjectLink | None = None, control: ProgramControl | None = None, frame_provider=None):
        super().__init__(parent, Qt.WindowType.Window)
        if control and (not source or control.run_id != source.run_id):
            raise ValueError("program.control_run_changed")
        self.setObjectName("runtimeProjectMap")
        mark_window(self, "project_map")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(1240, 730)
        self.control, self.project = control, project
        self._frame_provider, self._picture_job = frame_provider, None
        self._picture_key, self._image = None, QImage()
        self.activity = None
        self._before, self._step, self._pages = None, None, []
        self._version = 0
        self._job = self._catalog_job = self._catalog = None
        self._stage, self._refresh = 0, True
        self._jobs = _MapJobs(source)
        self.destroyed.connect(lambda *_, jobs=self._jobs: jobs.close())
        self._build()
        self.retranslate_ui()
        self._timer = QTimer(self)
        self._timer.setInterval(160)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._tick()

    def _build(self):
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(12)
        top = QHBoxLayout()
        root.addLayout(top)
        self.open_file = _button(top, "openProgramHistory", self._choose)
        self.open_file.setVisible(self.control is None)
        self.headline = _label(central)
        top.addWidget(self.headline, 1)
        self.follow = QCheckBox(central)
        self.follow.setObjectName("followLatestStep")
        self.follow.setChecked(True)
        self.follow.toggled.connect(self._follow)
        top.addWidget(self.follow)
        self.refresh = _button(top, "refreshProgramMap", self._reload)

        strip = QHBoxLayout()
        self.stages = QButtonGroup(self)
        for index in range(6):
            if index:
                strip.addWidget(QLabel("→", central))
            node = QPushButton(central)
            node.setObjectName(("markupStage", "frameStage", "visionStage", "decisionStage",
                                "executorStage", "verificationStage")[index])
            node.setCheckable(True)
            self.stages.addButton(node, index)
            strip.addWidget(node, 1)
        self.stages.button(0).setChecked(True)
        self.stages.idClicked.connect(self._select_stage)
        root.addLayout(strip)

        parts = QSplitter(Qt.Orientation.Horizontal, central)
        parts.setChildrenCollapsible(False)
        root.addWidget(parts, 1)
        left = _column(parts)
        self.steps = QTreeWidget()
        self.steps.setObjectName("programMapSteps")
        self.steps.setRootIsDecorated(False)
        self.steps.setColumnCount(2)
        self.steps.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.steps.currentItemChanged.connect(self._select_step)
        left.addWidget(self.steps)
        pages = QHBoxLayout()
        left.addLayout(pages)
        self.newer = _button(pages, "newerProgramSteps", self._newer)
        self.older = _button(pages, "olderProgramSteps", self._older)

        center = _column(parts)
        self.search = QLineEdit()
        self.search.setObjectName("runtimeElementFilter")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        center.addWidget(self.search)
        self.elements = QTreeWidget()
        self.elements.setObjectName("programMapElements")
        self.elements.setColumnCount(2)
        self.elements.header().setStretchLastSection(False)
        self.elements.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.elements.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.elements.setColumnWidth(1, self.fontMetrics().horizontalAdvance("Template-Match   "))
        self.elements.setRootIsDecorated(False)
        self.elements.setUniformRowHeights(True)
        self.elements.setTextElideMode(Qt.TextElideMode.ElideLeft)
        self.elements.currentItemChanged.connect(self._inspect_element)
        center.addWidget(self.elements)
        actions = QHBoxLayout()
        center.addLayout(actions)
        self.all_elements = _button(actions, "programMapCatalog", self._toggle_catalog)
        self.reveal = _button(actions, "revealProgramElement", self._reveal)
        self.picture = ObservedFrame(central)
        center.addWidget(self.picture, 1)
        center.setStretch(1, 2)
        frame_bar = QHBoxLayout()
        center.addLayout(frame_bar)
        self.png = _button(frame_bar, "chooseRecordedFrame", self._choose_png)
        self.after = QCheckBox()
        self.after.setObjectName("showVerificationFrame")
        self.after.toggled.connect(self._display_frame)
        self.zoom = QCheckBox()
        self.zoom.setObjectName("zoomRecordedElement")
        self.zoom.toggled.connect(self._display_frame)
        frame_bar.addWidget(self.after)
        frame_bar.addWidget(self.zoom)

        right = _column(parts)
        self.details = ActivityDetails(parts)
        right.addWidget(self.details)
        parts.setSizes([225, 445, 540])
        self.message = _label(central)
        self.message.setWordWrap(True)
        root.addWidget(self.message)
        if self.control:
            bar = QHBoxLayout()
            root.addLayout(bar)
            self.state = _label(central)
            bar.addWidget(self.state, 1)
            self.pause = _button(bar, "pauseProgram", self.control.pause)
            self.advance = _button(bar, "advanceProgram", lambda: self._permit(self.control.advance))
            self.resume = _button(bar, "resumeProgram", lambda: self._permit(self.control.resume))
            self.stop = _button(bar, "stopProgram", self.control.stop)

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Карта проекта · Screph"))
        self.open_file.setText(self.tr("Открыть журнал…"))
        self.follow.setText(self.tr("Следить за последним шагом"))
        self.refresh.setText(self.tr("Обновить"))
        self.steps.setHeaderLabels([self.tr("Событие"), self.tr("Итог шага")])
        self.newer.setText(self.tr("Новее"))
        self.older.setText(self.tr("Раньше"))
        self.search.setPlaceholderText(self.tr("Найти элемент или метод"))
        self.picture.setAccessibleName(self.tr("Проверенный кадр и области распознавания"))
        self.after.setText(self.tr("После команды"))
        self.zoom.setText(self.tr("Приблизить"))
        self.png.setText(self.tr("Выбрать PNG…"))
        self.png.setToolTip(self.tr("Кадр откроется, если его размер и контрольная сумма пикселей совпадут с записью."))
        self.elements.setHeaderLabels([self.tr("Элементы Canvas"), self.tr("Метод")])
        self.reveal.setText(self.tr("Показать на Canvas"))
        self.reveal.setToolTip(self.tr("Открыть объект в текущем проекте Selector. Черновик может отличаться от записи."))
        if self.control:
            self.pause.setText(self.tr("Пауза"))
            self.pause.setToolTip(self.tr("Приостановить на следующей границе. Текущая операция завершится."))
            self.advance.setText(self.tr("Один этап"))
            self.resume.setText(self.tr("Продолжить"))
            self.stop.setText(self.tr("Остановить"))
            self.stop.setToolTip(self.tr("Запретить следующие операции. Уже отправленная команда не отменяется."))
        self._render()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "details"):
            self.retranslate_ui()

    def _choose(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Журнал запуска"), "",
                                               self.tr("Журналы выполнения (*.sqlite3 *.db)"))
        if path:
            self.open_history(Path(path))

    def open_history(self, path: Path):
        if self.control is not None:
            raise ValueError("program.control_bound")
        self._jobs.set_source(Path(path))
        self.activity, self._catalog = None, None
        self._step, self._before, self._pages = None, None, []
        with QSignalBlocker(self.follow):
            self.follow.setChecked(True)
        self._render()
        self._reload()

    def _follow(self, checked):
        if checked:
            self._step, self._before, self._pages = None, None, []
        elif self.activity:
            self._step = self.activity.step_id
        self._reload()

    def _select_step(self, current, previous):
        if current:
            with QSignalBlocker(self.follow):
                self.follow.setChecked(False)
            self._step = current.data(0, _ROLE)
            self._reload()

    def _older(self):
        if self.activity and self.activity.page["older"]:
            self._pages.append(self._before)
            self._page(self.activity.page["older"])

    def _newer(self):
        if self._pages:
            self._page(self._pages.pop())

    def _page(self, before):
        with QSignalBlocker(self.follow):
            self.follow.setChecked(False)
        self._before, self._step = before, None
        self._reload()

    def _reload(self):
        self._version += 1
        self._refresh = True
        self._tick()

    def _tick(self):
        self._controls()
        if self._picture_job and self._picture_job[0].done():
            future, key = self._picture_job
            self._picture_job = None
            if self._picture_key == key:
                try:
                    self._image = future.result()
                    self.message.clear()
                except Exception:
                    self.message.setText(self.tr("Кадр отсутствует или не совпадает с записью."))
                self._display_frame()
        if self._catalog_job and self._catalog_job[0].done():
            future, scope, source = self._catalog_job
            self._catalog_job = None
            if self.activity and self.activity.scope == scope and self._jobs.reader is source:
                try:
                    self._catalog = future.result()
                    self._render_elements()
                    self.message.clear()
                except Exception:
                    self._catalog = None
                    self.message.setText(self.tr("Снимок проекта недоступен или версия отличается. Показаны данные журнала."))
                self._actions()
        if self._job:
            future, generation = self._job
            if not future.done():
                return
            self._job = None
            if generation == self._version:
                try:
                    activity = future.result()
                    if activity:
                        if not self.activity or self.activity.scope != activity.scope:
                            self._catalog = None
                        self.activity = activity
                        self._refresh = False
                        if not self.follow.isChecked() and self._step is None:
                            self._step = activity.step_id
                        self.message.clear()
                        self._render()
                except Exception:
                    self._jobs.set_source(None)
                    self.activity, self._catalog = None, None
                    self._render()
                    self.message.setText(self.tr("Не удалось прочитать журнал. Проверьте его целостность и версию."))
                return
        if self._jobs.reader is not None:
            self._job = (self._jobs.submit(read_activity, self._jobs.reader, step_id=self._step,
                                           before=self._before, refresh=self._refresh), self._version)

    def _permit(self, action):
        action(self._displayed)
        self._controls()

    def _controls(self):
        if not self.control:
            return
        state = self.control.state
        mode = {"paused": self.tr("Пауза запрошена"), "running": self.tr("Выполняется"),
                "advance": self.tr("Переход"), "stopped": self.tr("Останов запрошен"),
                "finished": self.tr("Запуск завершён")}[state.mode]
        if state.mode == "paused" and state.checkpoint:
            mode = {"capture": self.tr("Пауза перед получением кадра"),
                    "decision": self.tr("Пауза перед решением"),
                    "dispatch": self.tr("Пауза перед отправкой команды")}[state.checkpoint]
        self.state.setText(mode)
        self.pause.setEnabled(state.mode == "running")
        phase = {"capture": "begin", "decision": "observation", "dispatch": "intent"}.get(state.checkpoint)
        bound = bool(self.activity and self.activity.step_id == state.step_id and phase
                     and self.activity.page["events"][-1]["phase"] == phase)
        self._displayed = state if bound else None
        self.advance.setEnabled(state.mode == "paused" and bound)
        self.resume.setEnabled(state.mode == "paused" and bound)
        self.stop.setEnabled(state.mode not in {"stopped", "finished"})

    def _render(self):
        a = self.activity
        if not a or len(a.observations) < 2:
            with QSignalBlocker(self.after):
                self.after.setChecked(False)
        self.headline.setText(self.tr("Выберите журнал запуска, чтобы увидеть его шаги.") if not a else
                              self.tr("Запуск {run}  ·  Событий {n}  ·  {access}").format(
                                  run=a.run_id[:12], n=a.page["seq"],
                                  access=self.tr("Управление") if self.control else self.tr("Только просмотр")))
        self.headline.setToolTip(a.run_id if a else "")
        self.refresh.setEnabled(self._jobs.reader is not None)
        self.older.setEnabled(bool(a and a.page["older"]))
        self.newer.setEnabled(bool(self._pages))
        self.follow.setEnabled(self._jobs.reader is not None)
        labels = self.details.labels(a) if a else ["—"] * 6
        for index, title in enumerate(self.details.titles()):
            node = self.stages.button(index)
            node.setText(title + "\n" + labels[index])
            node.setEnabled(bool(a and a.step_id))
        with QSignalBlocker(self.steps):
            self.steps.clear()
            for step in (a.page["steps"] if a else []):
                text = self.details.status(step["status"])
                if step["issue"] and step["status"] != "incomplete":
                    text = "!  " + text
                item = QTreeWidgetItem(self.steps, [str(step["seq"]), text])
                item.setData(0, _ROLE, step["step_id"])
                item.setToolTip(1, step["issue"] or step["step_id"])
                if step["step_id"] == a.step_id:
                    self.steps.setCurrentItem(item)
        self._render_elements()
        self._controls()

    def _render_elements(self):
        a = self.activity
        declared = a.context.get("elements", []) if a else []
        with QSignalBlocker(self.elements):
            previous = self._element()
            self.elements.clear()
            rows = {e["id"]: e for e in declared}
            for element in self._catalog or ():
                rows.setdefault(element["id"], element)
            for record in sorted(rows.values(), key=lambda e: e["id"] not in a.used):
                name = record["name"]
                used = record["id"] in a.used
                item = QTreeWidgetItem(self.elements, [name, record.get("method") or "—"])
                item.setData(0, _ROLE, record)
                if used:
                    font = item.font(0)
                    font.setBold(True)
                    item.setFont(0, font)
                item.setToolTip(0, name)
                if previous and previous["id"] == record["id"]:
                    self.elements.setCurrentItem(item)
            self._filter(self.search.text())
        self._select_stage(self._stage)

    def _filter(self, text):
        query = text.casefold()
        first = None
        for i in range(self.elements.topLevelItemCount()):
            item = self.elements.topLevelItem(i)
            item.setHidden(query not in (item.text(0) + " " + item.text(1)).casefold())
            if not first and not item.isHidden():
                first = item
        current = self.elements.currentItem()
        if not current or current.isHidden():
            self.elements.setCurrentItem(first)
        self._actions()

    def _element(self):
        item = self.elements.currentItem()
        return item.data(0, _ROLE) if item and not item.isHidden() else None

    def _inspect_element(self, current, previous):
        self._select_stage(0)

    def _select_stage(self, index):
        self._stage = index
        self.stages.button(index).setChecked(True)
        self.details.show_stage(self.activity, index, self._element())
        if index in (1, 2, 5):
            with QSignalBlocker(self.after):
                self.after.setChecked(index == 5)
        self._display_frame()
        self._actions()

    def _observation(self):
        observations = self.activity.observations if self.activity else []
        if not observations:
            return {}
        return observations[-1] if self.after.isChecked() and len(observations) > 1 else observations[0]

    def _choose_png(self):
        observation = self._observation()
        filename, _ = QFileDialog.getOpenFileName(self, self.tr("Исходный кадр"), "", "PNG (*.png)")
        if filename and observation is self._observation():
            self._load_image(Path(filename), observation["frame"])

    def _load_image(self, provider, frame):
        if self._picture_job:
            self._picture_job[0].cancel()
        self._picture_job = self._jobs.submit(verified_image, provider, frame), self._picture_key

    def _display_frame(self):
        observation = self._observation()
        frame = observation.get("frame")
        key = (self.activity.run_id, self.activity.step_id, frame["xxh3_128"]) if frame else None
        if key != self._picture_key:
            self._picture_key, self._image = key, QImage()
            if frame and self._frame_provider:
                self._load_image(self._frame_provider, frame)
        regions = observation.get("request", {}).get("regions", {})
        focus = (self._element() or {}).get("id")
        self.png.setEnabled(bool(frame))
        self.after.setEnabled(bool(self.activity and len(self.activity.observations) > 1))
        self.zoom.setEnabled(focus in regions and not self._image.isNull())
        self.picture.setVisible(not self._image.isNull())
        self.picture.present(self._image, regions, focus, self.zoom.isChecked())

    def _actions(self):
        can_load = self.project and self.activity and all(self.activity.scope)
        self.all_elements.setEnabled(bool(can_load and self._catalog_job is None))
        self.all_elements.setText(self.tr("Весь проект") if self._catalog is None else self.tr("Только шаг"))
        self.elements.headerItem().setText(0, self.tr("Элементы Canvas · {n}").format(
            n=self.elements.topLevelItemCount()))
        self.reveal.setEnabled(bool(can_load and self.project.reveal and self._element()))

    def _toggle_catalog(self):
        if self._catalog is not None:
            self._catalog = None
            self._render_elements()
        else:
            scope = self.activity.scope
            self._catalog_job = (self._jobs.submit(self.project.catalog, *scope), scope, self._jobs.reader)
            self._actions()

    def _reveal(self):
        if self.reveal.isEnabled():
            self.message.setText(self.project.reveal(self.activity.scope[0], self._element()["id"]))

    def closeEvent(self, event):
        self._timer.stop()
        self._jobs.close()
        super().closeEvent(event)
