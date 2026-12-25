"""Operator-confirmed static offline pairs; computation stays in the owner jobs."""
from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                              QGridLayout, QLabel, QLineEdit, QPushButton, QSpinBox,
                              QTableWidget, QTableWidgetItem, QVBoxLayout, QHBoxLayout, QHeaderView, QWidget)

from camera_calibration.application.advanced import INPUT_SCHEMA
from vision.calibration.advanced_geometry import CameraGeometry
from vision.calibration.contracts import CalibrationError, TargetSpec


class StereoSetupWidget(QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setObjectName("calibrationStereoSetup")
        self._pairs = []
        self._roles = []
        self._pair_roots = None
        self._timing = {}
        self._timing_ready = False
        self._timing_source = None
        self._source_images = []
        layout = QVBoxLayout(self)
        self.intro = QLabel(self)
        self.intro.setWordWrap(True)
        layout.addWidget(self.intro)
        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.left_profile, self.right_profile = QComboBox(self), QComboBox(self)
        self.left_profile.setObjectName("calibrationStereoLeftProfile")
        self.right_profile.setObjectName("calibrationStereoRightProfile")
        for control in (self.left_profile, self.right_profile):
            control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            control.setMinimumContentsLength(12)
        self.left_folder, self.right_folder = QLineEdit(self), QLineEdit(self)
        self.left_folder.setObjectName("calibrationStereoLeftFolder")
        self.right_folder.setObjectName("calibrationStereoRightFolder")
        for control in (self.left_folder, self.right_folder):
            control.textChanged.connect(control.setToolTip)
            control.textChanged.connect(self._invalidate_pairs)
        self.left_browse = QPushButton(self)
        self.right_browse = QPushButton(self)
        self.left_browse.setObjectName("calibrationStereoChooseLeft")
        self.right_browse.setObjectName("calibrationStereoChooseRight")
        self.left_browse.clicked.connect(lambda: self._browse(self.left_folder))
        self.right_browse.clicked.connect(lambda: self._browse(self.right_folder))
        self.form.addRow(" ", self.left_profile)
        self.form.addRow(" ", self.right_profile)
        for edit, button in ((self.left_folder, self.left_browse), (self.right_folder, self.right_browse)):
            row = QGridLayout()
            row.addWidget(edit, 0, 0)
            row.addWidget(button, 0, 1)
            self.form.addRow(" ", row)
        self.kind = QComboBox(self)
        self.kind.setObjectName("calibrationStereoTargetKind")
        self.kind.addItem("ChArUco", "charuco")
        self.kind.addItem(" ", "checkerboard")
        self.kind.addItem(" ", "circles_symmetric")
        self.kind.addItem(" ", "circles_asymmetric")
        self.columns, self.rows = QSpinBox(self), QSpinBox(self)
        for control, name, value in ((self.columns, "Columns", 8), (self.rows, "Rows", 6)):
            control.setRange(3, 64)
            control.setValue(value)
            control.setObjectName("calibrationStereoTarget" + name)
        self.square = QDoubleSpinBox(self)
        self.square.setObjectName("calibrationStereoTargetSquare")
        self.square.setRange(.001, 1e6)
        self.square.setValue(30)
        self.square.setDecimals(3)
        self.square.setSuffix(" mm")
        self.marker_ratio = QDoubleSpinBox(self)
        self.marker_ratio.setObjectName("calibrationStereoMarkerRatio")
        self.marker_ratio.setRange(.1, .9)
        self.marker_ratio.setValue(.7)
        self.dictionary = QComboBox(self)
        self.dictionary.setObjectName("calibrationStereoDictionary")
        self.dictionary.addItems(("DICT_4X4_50", "DICT_4X4_100", "DICT_5X5_100", "DICT_6X6_250"))
        for control in (self.kind, self.columns, self.rows, self.square, self.marker_ratio, self.dictionary):
            self.form.addRow(" ", control)
        self.timing_mode = QComboBox(self)
        self.timing_mode.setObjectName("calibrationStereoTimingMode")
        self.timing_mode.addItem(" ", "static")
        self.timing_mode.addItem(" ", "timed")
        self.timing_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.timing_mode.setMinimumContentsLength(12)
        self.timing_csv = QLineEdit(self)
        self.timing_csv.setObjectName("calibrationStereoTimingCsv")
        self.timing_browse = QPushButton(self)
        self.timing_browse.setObjectName("calibrationStereoChooseTimingCsv")
        self.timing_browse.clicked.connect(self._browse_timing)
        timing_row = QGridLayout()
        timing_row.addWidget(self.timing_csv, 0, 0)
        timing_row.addWidget(self.timing_browse, 0, 1)
        self.clock = QLineEdit(self)
        self.clock.setObjectName("calibrationStereoClockDomain")
        self.clock.setMaxLength(180)
        self.timestamp_units = QComboBox(self)
        self.timestamp_units.setObjectName("calibrationStereoTimestampUnits")
        self.timestamp_units.addItem("ns", "ns")
        self.timestamp_units.addItem("s", "s")
        self.skew = QDoubleSpinBox(self)
        self.skew.setObjectName("calibrationStereoMaximumSkew")
        self.skew.setRange(.001, 1000)
        self.skew.setValue(2)
        self.skew.setDecimals(3)
        self.skew.setSuffix(" ms")
        self._timing_controls = ((self.timing_mode, QT_TRANSLATE_NOOP(
            "StereoSetupWidget",
            "Протокол съёмки пары",
        )), (timing_row, QT_TRANSLATE_NOOP(
            "StereoSetupWidget",
            "CSV времени экспозиции",
        )),
                                 (self.clock, QT_TRANSLATE_NOOP(
                                     "StereoSetupWidget",
                                     "Общие часы экспозиции",
                                 )), (self.timestamp_units, QT_TRANSLATE_NOOP(
                                     "StereoSetupWidget",
                                     "Единицы времени CSV",
                                 )), (self.skew, QT_TRANSLATE_NOOP(
                                     "StereoSetupWidget",
                                     "Допустимый сдвиг экспозиции",
                                 )))
        for control, _ in self._timing_controls:
            self.form.addRow(" ", control)
        layout.addLayout(self.form)
        self.metric_confirmed = QCheckBox(self)
        self.metric_confirmed.setObjectName("calibrationStereoMetricConfirmed")
        self.raw_confirmed = QCheckBox(self)
        self.raw_confirmed.setObjectName("calibrationStereoRawConfirmed")
        self.static_confirmed = QCheckBox(self)
        self.static_confirmed.setObjectName("calibrationStereoStaticConfirmed")
        self.protocol = QLineEdit(self)
        self.protocol.setMaxLength(180)
        self.protocol.setObjectName("calibrationStereoStaticProtocol")
        self._confirmation_labels = {}
        for control in (self.metric_confirmed, self.raw_confirmed, self.static_confirmed):
            row = QHBoxLayout()
            caption = QLabel(self)
            caption.setWordWrap(True)
            caption.setBuddy(control)
            caption.installEventFilter(self)
            self._confirmation_labels[caption] = control
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(caption, 1)
            layout.addLayout(row)
        self.protocol.textChanged.connect(self.protocol.setToolTip)
        layout.addWidget(self.protocol)
        self.match = QPushButton(self)
        self.match.setObjectName("calibrationStereoMatchPairs")
        self.match.clicked.connect(self._match)
        layout.addWidget(self.match)
        self.timing_template = QPushButton(self)
        self.timing_template.setObjectName("calibrationStereoTimingTemplate")
        self.timing_template.clicked.connect(self._export_timing_template)
        layout.addWidget(self.timing_template)
        self.table = QTableWidget(0, 4, self)
        self.table.setObjectName("calibrationStereoPairRoles")
        self.table.setMinimumHeight(170)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        header = self.table.horizontalHeader()
        for column in range(3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        layout.addWidget(self.table)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        self.summary.installEventFilter(self)
        self.summary.setObjectName("calibrationStereoPairSummary")
        layout.addWidget(self.summary)
        self.solve = QPushButton(self)
        self.solve.setObjectName("calibrationStereoSolvePairs")
        self.solve.clicked.connect(self._solve)
        layout.addWidget(self.solve)
        self.kind.currentIndexChanged.connect(self._target_controls)
        for control in (self.timing_csv, self.clock):
            control.textChanged.connect(self._invalidate_pairs)
        for control in (self.timing_mode, self.timestamp_units):
            control.currentIndexChanged.connect(self._invalidate_pairs)
            control.currentIndexChanged.connect(self.refresh)
        self.skew.valueChanged.connect(self._invalidate_pairs)
        self.retranslate_ui()
        self.refresh()

    def set_profiles(self, profiles):
        """The project library supplies immutable native optical snapshots."""
        for combo in (self.left_profile, self.right_profile):
            selected = combo.currentData()
            digest = selected.digest if selected is not None else None
            combo.clear()
            for profile in profiles:
                combo.addItem(f"{profile.name} · r{profile.revision} · {profile.digest[:10]}", profile)
                combo.setItemData(combo.count() - 1, f"{profile.name}\nr{profile.revision}\n{profile.digest}", Qt.ItemDataRole.ToolTipRole)
                if profile.digest == digest:
                    combo.setCurrentIndex(combo.count() - 1)
        if self.right_profile.count() > 1 and self.left_profile.currentIndex() == self.right_profile.currentIndex():
            self.right_profile.setCurrentIndex(1)

    def _browse(self, edit):
        self.owner._require_action()
        if self.owner.is_busy:
            return
        folder = QFileDialog.getExistingDirectory(self, self.tr("Выбрать папку исходных кадров"), edit.text())
        if folder:
            edit.setText(folder)

    def match_folders(self):
        self.owner._require_action()
        if self.owner.is_busy:
            raise RuntimeError("Calibration operation is active")
        return self.owner._start("guided_import", {"workflow": "stereo_match", "left_folder": self.left_folder.text(),
            "right_folder": self.right_folder.text(), "timing_mode": self.timing_mode.currentData(), "timing_path": self.timing_csv.text(),
            "timestamp_units": self.timestamp_units.currentData(), "clock_domain": self.clock.text().strip(), "max_skew_ms": self.skew.value()}, propagate=True)

    def _browse_timing(self):
        self.owner._require_action()
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Времена экспозиции стереопар"), self.timing_csv.text(), self.tr("CSV (*.csv)"))
        if path:
            self.timing_csv.setText(path)

    def _export_timing_template(self):
        self.owner._require_action()
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Шаблон времени экспозиции"), "stereo-exposure-times.csv", self.tr("CSV (*.csv)"))
        if path:
            self.owner._start("guided_import", {"workflow": "template", "template_kind": "stereo_timing", "path": path,
                "pair_ids": [f"pair-{index:03d}" for index in range(len(self._pairs))]})

    def _invalidate_pairs(self, *_):
        self._pairs, self._roles, self._pair_roots = [], [], None
        self._timing, self._timing_ready = {}, False
        self._timing_source = None
        self._source_images = []
        if self.owner.is_busy:
            self.owner._generation += 1
        if hasattr(self, "table"):
            self.table.setRowCount(0)
            self.summary.setText(self.tr("Папки изменены; сопоставьте файлы заново."))
            if hasattr(self, "solve"):
                self.refresh()

    def apply_match(self, result):
        self._pairs = [tuple(map(Path, pair)) for pair in result["pairs"]]
        self._pair_roots = (result["left_folder"], result["right_folder"])
        self._timing, self._timing_ready = result["timing_rows"], result["timing_ready"]
        self._timing_source = result["timing_source"]
        self._source_images = result["source_images"]
        self._roles = []
        self.table.setRowCount(len(self._pairs))
        for index, original in enumerate(result["original_pairs"]):
            lp, rp = map(Path, original)
            uid = f"pair-{index:03d}"
            timing = self._timing.get(uid, {})
            for column, value in enumerate((uid + " · " + lp.name, str(lp) + (f" · {timing['left_timestamp_ns']} ns" if timing else ""), str(rp) + (f" · {timing['right_timestamp_ns']} ns" if timing else ""))):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(index, column, item)
            role = QComboBox(self.table)
            role.setObjectName("calibrationStereoPairRole" + str(index))
            role.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            role.setMinimumContentsLength(12)
            for text, value in ((self.tr("Для расчёта"), "training"), (self.tr("Независимая проверка"), "validation"), (self.tr("Исключить"), "excluded")):
                role.addItem(text, value)
            role.setCurrentIndex(1 if index >= len(self._pairs) - 2 else 0)
            self.table.setCellWidget(index, 3, role)
            self._roles.append(role)
        self.summary.setText(self.tr("Совпало файлов: {count}. Отсутствует кадр слева: {left}; справа: {right}. Имена помогают выбрать пары; оператор подтверждает неподвижность мишени и камер при съёмке каждого изображения пары.").format(count=len(self._pairs), left=result["missing_left"], right=result["missing_right"]))
        if result["timing_mode"] == "timed":
            self.summary.setText(self.tr("Совпало пар: {count}; пропущено слева: {left}, справа: {right}. {state} CSV использует видимые pair-000 ID; шаблон содержит все сопоставленные пары.").format(count=len(self._pairs), left=result["missing_left"], right=result["missing_right"],
                state=self.tr("Времена экспозиции и их сдвиг проверены.") if self._timing_ready else self.tr("Сохраните шаблон, заполните фактические времена, выберите CSV и сопоставьте заново.")))
        self._fit_summary()

    def build_document(self):
        self.owner._require_action()
        if self.owner.is_busy:
            raise RuntimeError("Calibration operation is active")
        if not all(control.isChecked() for control in (self.metric_confirmed, self.raw_confirmed)):
            raise CalibrationError(self.tr("Подтвердите физический размер и исходный растр каждой пары"))
        static = self.timing_mode.currentData() == "static"
        if static and not self.static_confirmed.isChecked():
            raise CalibrationError(self.tr("Подтвердите неподвижность каждой пары"))
        if static and not self.protocol.text().strip():
            raise CalibrationError(self.tr("Опишите способ фиксации мишени и камер для каждой пары"))
        left, right = self.left_profile.currentData(), self.right_profile.currentData()
        if left is None or right is None or left.digest == right.digest:
            raise CalibrationError(self.tr("Выберите две разные точные версии объективов из библиотеки"))
        if not self._pairs:
            raise CalibrationError(self.tr("Сначала сопоставьте файлы в двух папках"))
        if not self._timing_ready:
            raise CalibrationError(self.tr("Для движущейся мишени импортируйте время экспозиции всех пар"))
        # A folder edit invalidates the visible pairing instead of silently using old rows.
        if self._pair_roots != (self.left_folder.text(), self.right_folder.text()):
            raise CalibrationError(self.tr("Папки изменились; сопоставьте файлы заново"))
        target = TargetSpec(kind=self.kind.currentData(), columns=self.columns.value(), rows=self.rows.value(), square_size=self.square.value(),
                            metric=True, marker_ratio=self.marker_ratio.value(), dictionary=self.dictionary.currentText())
        pairs, held = [], []
        for index, (pair, role) in enumerate(zip(self._pairs, self._roles)):
            if role.currentData() == "excluded":
                continue
            uid = f"pair-{index:03d}"
            pairs.append({"uid": uid, "left_image_path": str(pair[0]), "right_image_path": str(pair[1]),
                          **({"static_verified": True, "static_protocol": self.protocol.text().strip()} if static else self._timing[uid])})
            if role.currentData() == "validation":
                held.append(uid)
        if len(pairs) - len(held) < 6 or len(held) < 2:
            raise CalibrationError(self.tr("Нужны минимум шесть пар для расчёта и две отдельные контрольные пары"))
        return {"schema": INPUT_SCHEMA, "version": 1, "task": "stereo", "units": "mm", "left_camera": asdict(CameraGeometry.from_profile(left)),
                "right_camera": asdict(CameraGeometry.from_profile(right)), "target": asdict(target), "pairs": pairs, "validation_ids": held,
                "options": {"max_skew_ms": self.skew.value()}, "source_files": [self._timing_source] if self._timing_source else [],
                "source_images": [row for row in self._source_images if row["pair_id"] in {pair["uid"] for pair in pairs}]}

    def _match(self):
        try:
            self.match_folders()
        except (ValueError, OSError, RuntimeError) as exc:
            self.summary.setText(str(exc))

    def _solve(self):
        try:
            self.owner.submit(self.build_document())
        except (ValueError, OSError, RuntimeError) as exc:
            self.summary.setText(str(exc))

    def _target_controls(self):
        charuco = self.kind.currentData() == "charuco"
        self.marker_ratio.setEnabled(charuco and not self.owner.is_busy and self.owner._allowed())
        self.dictionary.setEnabled(charuco and not self.owner.is_busy and self.owner._allowed())
        circle = self.kind.currentData().startswith("circles_")
        text = self.tr("Измеренный шаг центров сетки") if circle else self.tr("Измеренная сторона клетки")
        self.form.labelForField(self.square).setText(text)
        self.square.setAccessibleName(text)
        self.square.setToolTip(self.tr("Симметричная сетка: шаг по X/Y. Асимметричная: шаг по Y, 2×шаг по X, строки чередуются со сдвигом на шаг; диаметр кругов 0,4×шаг.") if circle else "")
        for label, checkbox in self._confirmation_labels.items():
            if checkbox is self.metric_confirmed:
                text = self.tr("Шаг центров кругов измерен после печати; геометрия сетки подтверждена") if circle else self.tr("Сторона клетки измерена в миллиметрах после печати")
                label.setText(text)
                checkbox.setAccessibleName(text)

    def refresh(self):
        enabled = self.owner._allowed() and not self.owner.is_busy
        for control in (self.left_profile, self.right_profile, self.left_folder, self.right_folder, self.left_browse, self.right_browse,
                        self.kind, self.columns, self.rows, self.square, self.metric_confirmed, self.raw_confirmed,
                        self.static_confirmed, self.protocol, self.match, self.table, self.solve):
            control.setEnabled(enabled)
        for label in self._confirmation_labels:
            label.setEnabled(enabled)
        self._target_controls()
        timed = self.timing_mode.currentData() == "timed"
        for control in (self.timing_mode, self.timing_template):
            control.setEnabled(enabled)
        for control in (self.timing_csv, self.timing_browse, self.clock, self.timestamp_units, self.skew):
            control.setEnabled(enabled and timed)
        for control in (self.static_confirmed, self.protocol):
            control.setEnabled(enabled and not timed)
        for label, checkbox in self._confirmation_labels.items():
            label.setEnabled(enabled and (checkbox is not self.static_confirmed or not timed))
        self.solve.setEnabled(enabled and bool(self._pairs) and self._timing_ready)

    def retranslate_ui(self):
        self.intro.setText(self.tr("Выберите две точные версии объективов и исходные кадры без коррекции и обрезки. Для неподвижной мишени подтвердите фиксацию каждого положения. Для движущейся выберите времена экспозиции: CSV pair_id,left_timestamp,right_timestamp в объявленных общих часах. Совпадающие имена файлов не доказывают синхронизацию. Минимум шесть пар для расчёта и две отдельные контрольные пары."))
        labels = (self.tr("Левый объектив"), self.tr("Правый объектив"), self.tr("Папка левых кадров"), self.tr("Папка правых кадров"),
                  self.tr("Тип мишени"), self.tr("Столбцы мишени"), self.tr("Строки мишени"), self.tr("Измеренная сторона клетки"),
                  self.tr("Доля маркера ChArUco"), self.tr("Словарь ChArUco"))
        controls = (self.left_profile, self.right_profile, self.left_folder, self.right_folder, self.kind, self.columns, self.rows, self.square, self.marker_ratio, self.dictionary)
        for index, (control, text) in enumerate(zip(controls, labels)):
            label = self.form.itemAt(index, QFormLayout.ItemRole.LabelRole).widget()
            label.setText(text)
            label.setWordWrap(True)
            control.setAccessibleName(text)
        self.kind.setItemText(1, self.tr("Шахматная доска"))
        self.kind.setItemText(2, self.tr("Симметричная сетка кругов"))
        self.kind.setItemText(3, self.tr("Асимметричная сетка кругов"))
        self.timing_mode.setItemText(0, self.tr("Неподвижная мишень и камеры"))
        self.timing_mode.setItemText(1, self.tr("Движущаяся мишень: времена экспозиции"))
        self.timestamp_units.setItemText(0, self.tr("Целые наносекунды (ns)"))
        self.timestamp_units.setItemText(1, self.tr("Десятичные секунды (s)"))
        self.timing_browse.setText(self.tr("Выбрать…"))
        self.timing_browse.setAccessibleName(self.tr("Выбрать CSV времени экспозиции"))
        self.timing_template.setText(self.tr("Сохранить шаблон времён сопоставленных пар"))
        self.timing_template.setAccessibleName(self.timing_template.text())
        for index, (control, text) in enumerate(self._timing_controls, 10):
            label = self.form.itemAt(index, QFormLayout.ItemRole.LabelRole).widget()
            label.setText(self.tr(text))
            label.setWordWrap(True)
            if isinstance(control, QWidget):
                control.setAccessibleName(self.tr(text))
        self.timing_csv.setAccessibleName(self.tr("CSV времён экспозиции стереопар"))
        for control, text in ((self.left_browse, self.tr("Выбрать…")), (self.right_browse, self.tr("Выбрать…")),
                              (self.match, self.tr("Сопоставить файлы по имени")), (self.solve, self.tr("Рассчитать стереопару и проверить")),
                              (self.metric_confirmed, self.tr("Сторона клетки измерена в миллиметрах после печати")),
                              (self.raw_confirmed, self.tr("Оба набора содержат исходный растр выбранных объективов")),
                              (self.static_confirmed, self.tr("Подтверждаю: мишень и обе камеры неподвижны при съёмке каждого изображения пары"))):
            caption = next((label for label, checkbox in self._confirmation_labels.items() if checkbox is control), None)
            if caption is not None:
                caption.setText(text)
            else:
                control.setText(text)
            control.setAccessibleName(text)
        self.protocol.setPlaceholderText(self.tr("Например: жёсткий штатив; мишень фиксировалась перед съёмкой обоих кадров"))
        self.protocol.setAccessibleName(self.tr("Способ обеспечения неподвижности каждой пары"))
        self.table.setHorizontalHeaderLabels([self.tr("Имя пары"), self.tr("Левый кадр"), self.tr("Правый кадр"), self.tr("Роль пары")])
        for column, text in enumerate((self.tr("Имя пары"), self.tr("Левый исходный кадр"), self.tr("Правый исходный кадр"), self.tr("Роль пары"))):
            self.table.horizontalHeaderItem(column).setToolTip(text)
        self.table.horizontalHeader().resizeSection(3, self.fontMetrics().horizontalAdvance(self.tr("Независимая проверка")) + 44)
        self.table.setAccessibleName(self.tr("Сопоставленные стереопары и независимые контрольные роли"))
        for role in self._roles:
            for index, text in enumerate((self.tr("Для расчёта"), self.tr("Независимая проверка"), self.tr("Исключить"))):
                role.setItemText(index, text)
        self._target_controls()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.summary and event.type() == QEvent.Type.Resize:
            self._fit_summary()
        control = self._confirmation_labels.get(watched)
        if (control is not None and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton and control.isEnabled()):
            control.click()
            return True
        return super().eventFilter(watched, event)

    def _fit_summary(self):
        # QTabWidget does not propagate QLabel height-for-width to its page.
        # Reserve the wrapped caption height instead of clipping its first line.
        height = max(self.summary.fontMetrics().height(), self.summary.heightForWidth(max(1, self.summary.width())))
        if self.summary.minimumHeight() != height:
            self.summary.setMinimumHeight(height)
