"""Qt presentation composition. The Window/Batch retain all process state."""
from PySide6.QtCore import QCoreApplication
from pathlib import Path
from PySide6 import QtCore, QtWidgets as W
from .diagnostic_presentation import DiagnosticLabel
from .viewport import ImageViewport
from .workspace_widgets import ActionButton, InspectorForm, TextBindings, action_row


def button(w, label, name, action):
    b = ActionButton(QCoreApplication.translate('Window', label))
    b.setObjectName(name)
    b.clicked.connect(action)
    w.ui_text.add(lambda:b.setText(QCoreApplication.translate('Window', label)))
    return b


def spin(name, low, high, value, changed):
    widget = W.QDoubleSpinBox()
    widget.setObjectName(name)
    widget.setRange(low, high)
    widget.setValue(value)
    widget.valueChanged.connect(changed)
    return widget


def build(w):
    w.ui_text = TextBindings(w)
    root = W.QWidget(w)
    w.setCentralWidget(root)
    layout = W.QVBoxLayout(root)
    header = W.QHBoxLayout()
    layout.addLayout(header)
    title = W.QLabel(QCoreApplication.translate('Window', "CNC Runtime"))
    font = title.font(); font.setPointSize(font.pointSize()+3); font.setBold(True); title.setFont(font)
    header.addWidget(title)
    w.source_label = W.QLabel()
    w.source_label.setWordWrap(True)
    header.addWidget(w.source_label,1)
    w.enabled = W.QCheckBox(QCoreApplication.translate('Window', "Автоматический расчёт"))
    w.enabled.setObjectName("batchEnabled"); w.enabled.setChecked(True)
    header.addWidget(w.enabled)
    header.addWidget(button(w,"Настройки…","cncWorkflowSettings",lambda:w.setup.show()))
    toggle = W.QToolButton()
    toggle.setObjectName("cncInspectorToggle")
    def toggle_text():
        toggle.setText(QCoreApplication.translate('Window', "Параметры"))
        toggle.setToolTip(QCoreApplication.translate('Window', "Показать или скрыть параметры партии"))
        toggle.setAccessibleName(toggle.toolTip())
    w.ui_text.add(toggle_text)
    toggle.setCheckable(True); toggle.setChecked(True)
    header.addWidget(toggle)
    body = W.QSplitter(QtCore.Qt.Horizontal)
    body.setObjectName("cncWorkspaceSplitter"); body.setChildrenCollapsible(False); layout.addWidget(body,1)
    view = W.QWidget(); column = W.QVBoxLayout(view); column.setContentsMargins(0,0,0,0)
    w.canvas = ImageViewport(); w.canvas.setObjectName("batchCanvas"); column.addWidget(w.canvas,1)
    w.legend = W.QLabel(); w.legend.setObjectName("batchFixtureLegend"); w.legend.setWordWrap(True); column.addWidget(w.legend)
    playback = W.QHBoxLayout(); column.addLayout(playback)
    for label,name,action,icon in [("Просмотр","batchPlay",w.start,W.QStyle.SP_MediaPlay),("Пауза","batchPause",lambda:setattr(w,"playing",False),W.QStyle.SP_MediaPause),("Сначала","batchReset",w.reset,W.QStyle.SP_MediaSkipBackward),("Вписать изображение","cncFitView",w.canvas.fit,W.QStyle.SP_TitleBarMaxButton)]:
        control = W.QToolButton()
        control.setObjectName(name); control.setIcon(w.style().standardIcon(icon))
        def control_text(target=control,text=label):
            target.setToolTip(QCoreApplication.translate('Window', text)); target.setAccessibleName(QCoreApplication.translate('Window', text))
        w.ui_text.add(control_text)
        control.clicked.connect(action); playback.addWidget(control)
    w.progress = W.QProgressBar(); w.progress.setObjectName("batchProgress"); playback.addWidget(w.progress,1)
    playback.addWidget(button(w,"Обработка…","cncInspectProcessing",lambda:w.processing_inspector.open_current()))
    body.addWidget(view)
    sidebar = W.QWidget(); sidebar.setObjectName("cncInspector")
    side = W.QVBoxLayout(sidebar); side.setContentsMargins(0,0,0,0)
    toggle.toggled.connect(sidebar.setVisible)
    tabs = W.QTabWidget(); tabs.setObjectName("cncInspectorTabs"); side.addWidget(tabs,1)
    overview = W.QWidget(); overview_layout = W.QVBoxLayout(overview)
    w.packing_summary = DiagnosticLabel(); w.packing_summary.setObjectName("nestingSummary"); w.packing_summary.setWordWrap(True); overview_layout.addWidget(w.packing_summary)
    w.table = W.QTableWidget(0,4); w.table.setObjectName("batchTable")
    w.table.setHorizontalHeaderLabels([QCoreApplication.translate('Window', "№"),QCoreApplication.translate('Window', "Угол"),QCoreApplication.translate('Window', "Высота, мм"),QCoreApplication.translate('Window', "Изделий")])
    w.table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeToContents)
    w.table.horizontalHeader().setStretchLastSection(True)
    w.table.verticalHeader().hide(); w.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
    w.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
    overview_layout.addWidget(w.table,1)
    action_row(overview_layout,
        button(w,"Пересчитать","nestingRecalculate",lambda:w.revoke("Пересчёт",False)),
        button(w,"Отменить поиск","nestingCancel",w.cancel_search))
    tabs.addTab(overview,QCoreApplication.translate('Window', "Партия"))
    from .nesting_controls import NestingControls
    w.nesting_controls = NestingControls(lambda:w.p,lambda:w.revoke("Компоновка изменена",False),w)
    tabs.addTab(InspectorForm(w.nesting_controls),QCoreApplication.translate('Window', "Компоновка"))
    from .manual_controls import AuthoringControls
    w.authoring = AuthoringControls(w)
    tabs.addTab(InspectorForm(w.authoring),QCoreApplication.translate('Window', "Правка"))
    w.ui_text.add(lambda:tabs.setTabText(2,QCoreApplication.translate('Window', "Правка")))
    body.addWidget(sidebar); body.setStretchFactor(0,1); body.setStretchFactor(1,0)
    panel_width = sidebar.sizeHint().width()
    body.setSizes([w.width()-panel_width, panel_width])
    approval = W.QHBoxLayout(); layout.addLayout(approval)
    w.attest = W.QCheckBox(QCoreApplication.translate('Window', "Крепление и высоты проверены")); w.attest.setObjectName("batchAttest"); approval.addWidget(w.attest)
    approval.addStretch()
    w.apply = button(w,"Применить","batchApply",w.apply_batch); w.apply.setEnabled(False); approval.addWidget(w.apply)
    reject = button(w,"Отклонить","batchReject",w.reject_proposal)
    w.ui_text.add(lambda:reject.setToolTip(QCoreApplication.translate('Window', "Отклонить показанное предложение"))); approval.addWidget(reject)
    w.status = DiagnosticLabel(); w.status.setObjectName("batchStatus"); w.status.setWordWrap(True); layout.addWidget(w.status)
    w.details = W.QPlainTextEdit(); w.details.setObjectName("batchDetails"); w.details.setReadOnly(True)
    build_settings(w)
    w.ui_text.capture_static(context="Window")


def build_settings(w):
    w.setup = W.QDialog(w); w.setup.setWindowTitle(QCoreApplication.translate('Window', "Настройка процесса CNC Runtime")); w.setup.resize(760,620)
    outer = W.QVBoxLayout(w.setup); tabs = W.QTabWidget(); outer.addWidget(tabs,1)
    source = W.QWidget(); form = W.QFormLayout(source)
    w.scene = W.QComboBox(); w.scene.setObjectName("batchScene")
    for label,key in [("Пять заготовок","normal"),("Одна убрана","removed"),("Одна сдвинута","moved"),("Слияние","merged"),("Помеха","debris")]:w.scene.addItem(QCoreApplication.translate('Window', label),key)
    w.scene.currentIndexChanged.connect(w.change_scene)
    w.device = W.QSpinBox(); w.device.setObjectName("batchCameraDevice"); w.device.setRange(0,32)
    form.addRow(QCoreApplication.translate('Window', "Камера USB"),w.device)
    form.addRow(button(w,"Камера и калибровка…","batchCamera",w.camera))
    form.addRow(button(w,"Проверить фотографию…","batchPhoto",w.load))
    form.addRow(QCoreApplication.translate('Window', "Синтетический пример"),w.scene)
    form.addRow(button(w,"Включить пример","cncDemoStart",lambda:w.change_scene(w.scene.currentIndex())))
    from .exclusion_ui import profile_file
    form.addRow(button(w,"Открыть профиль…","batchOpenProfile",lambda:profile_file(w,False)))
    form.addRow(button(w,"Сохранить профиль…","batchSaveProfile",lambda:profile_file(w,True)))
    form.addRow(button(w,"Сохранить рабочий процесс","cncSaveWorkflow",w.save_workflow))
    tabs.addTab(source,QCoreApplication.translate('Window', "Камера и калибровка"))
    machining = W.QWidget(); form = W.QFormLayout(machining)
    change = lambda:_change(w)
    w.height_input = spin("batchHeight",0,1000,w.p.calibration.stock_height_mm,change)
    w.radius = spin("batchToolRadius",0,100,1,change)
    w.margin = spin("batchMargin",0,100,2,change)
    w.safe_margin = spin("batchSafeMargin",1,1000,10,change)
    for label,widget in [("Высота по умолчанию, мм",w.height_input),("Радиус инструмента, мм",w.radius),("Защитный отступ XY, мм",w.margin),("Запас безопасной высоты, мм",w.safe_margin)]:form.addRow(QCoreApplication.translate('Window', label),widget)
    from .angle_settings import control
    w.allowed_angles = control(w,lambda:w.p,change,"batchPlacementAngles")
    form.addRow(QCoreApplication.translate('Window', "Разрешённые углы"),w.allowed_angles)
    form.addRow(button(w,"Загрузить траекторию G-code…","batchGcode",w.load_gcode))
    form.addRow(button(w,"Размеры изделий и движение осей…","cncKinematics",w.authoring.settings))
    tabs.addTab(machining,QCoreApplication.translate('Window', "Обработка"))
    from .exclusion_ui import ZoneControls,choose_processor
    vision = W.QWidget(); vision_layout = W.QVBoxLayout(vision)
    from .processing_roles import ProcessingRoles
    w.processing_roles = ProcessingRoles(w); vision_layout.addWidget(w.processing_roles)
    vision_layout.addWidget(button(w,"Подключить обработку изображения…","batchProcessor",lambda:choose_processor(w)))
    vision_layout.addWidget(button(w,"Назначить результаты обработки…","batchRuntimePorts",w.runtime_ports))
    w.zone_controls = ZoneControls(w); vision_layout.addWidget(w.authoring.roles)
    tabs.addTab(vision,QCoreApplication.translate('Window', "Распознавание"))
    tabs.addTab(w.zone_controls,QCoreApplication.translate('Window', "Зоны исключения"))
    delivery = W.QWidget(); form = W.QFormLayout(delivery)
    w.target_platform = W.QComboBox(); w.target_platform.setObjectName("cncTargetPlatform")
    for label,key in [("LinuxCNC","linuxcnc"),("NcStudio","ncstudio"),("Своя платформа — нужен адаптер","custom")]:
        w.target_platform.addItem(QCoreApplication.translate('Window',label),key)
    w.target_name = W.QLineEdit(); w.target_name.setObjectName("cncTargetName"); w.target_name.setMaxLength(200)
    w.target_name.setEnabled(False)
    form.addRow(QCoreApplication.translate('Window',"Платформа результата"),w.target_platform)
    form.addRow(QCoreApplication.translate('Window',"Название своей платформы"),w.target_name)
    w.target_note=W.QLabel();w.target_note.setWordWrap(True);form.addRow(w.target_note)
    w.target_platform.currentIndexChanged.connect(w.target_changed)
    w.target_name.textChanged.connect(w.target_changed)
    w.ui_text.add(w.update_target_note)
    w.receiver = W.QComboBox(); w.receiver.setObjectName("batchReceiver")
    w.receiver.addItem(QCoreApplication.translate('Window', "Учебный приёмник"),"teaching"); w.receiver.addItem(QCoreApplication.translate('Window', "Автоматически подготовить файл в папке"),"folder")
    form.addRow(QCoreApplication.translate('Window', "Получатель"),w.receiver)
    w.folder = Path(QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppLocalDataLocation))/"batches"
    w.folder.mkdir(parents=True,exist_ok=True)
    form.addRow(button(w,"Выбрать папку получателя…","cncReceiverFolder",w.choose))
    note = W.QLabel(QCoreApplication.translate('Window', "После «Применить» проверенный файл передаётся выбранному получателю автоматически. Подготовка файла не подтверждает его загрузку в контроллер и не запускает движение.")); note.setWordWrap(True); form.addRow(note)
    tabs.addTab(delivery,QCoreApplication.translate('Window', "Передача"))
    tabs.addTab(w.details,QCoreApplication.translate('Window', "Диагностика"))
    close = W.QDialogButtonBox(W.QDialogButtonBox.Close); close.rejected.connect(w.setup.hide); outer.addWidget(close)


def _change(w):
    w.revoke("Параметры процесса изменены")
