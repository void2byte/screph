"""Shared form and review controls for finite calibration imports."""
from copy import deepcopy

from PySide6.QtCore import QEvent, QSize, Qt, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                              QFormLayout, QGridLayout, QHeaderView, QLabel, QLineEdit,
                              QPushButton, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem,
                              QVBoxLayout, QWidget)

from vision.calibration.contracts import CalibrationError


class _FormLabel(QLabel):
    """A stacked form label measures its text against the whole row."""
    def __init__(self, page):
        super().__init__(" ", page)
        self.page = page
        self.setWordWrap(True)

    def sizeHint(self):
        if self.page.form.rowWrapPolicy() == QFormLayout.RowWrapPolicy.WrapAllRows:
            margins = self.page.layout_box.contentsMargins()
            form_margins = self.page.form.contentsMargins()
            width = self.page.width() - margins.left() - margins.right() - form_margins.left() - form_margins.right()
            if width > 0:
                return QSize(width, self.heightForWidth(width))
        return super().sizeHint()


class GuidedPage(QWidget):
    def __init__(self, owner, workflow):
        super().__init__(owner)
        self.owner, self.workflow = owner, workflow
        self.setObjectName("calibrationGuided" + workflow.title().replace("_", ""))
        self.document, self.input_path, self._rows, self._roles = None, "", [], []
        self._fields, self._buttons, self._combos, self._checks = [], [], [], []
        self.layout_box = QVBoxLayout(self)
        self.intro = QLabel(self)
        self.intro.setWordWrap(True)
        self.layout_box.addWidget(self.intro)
        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.layout_box.addLayout(self.form)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        self.summary.setObjectName("calibrationGuided" + workflow.title() + "Summary")
        self.review = QTableWidget(0, 3, self)
        self.review.setObjectName("calibrationGuided" + workflow.title() + "Review")
        self.review.setMinimumHeight(130)
        self.review.setWordWrap(False)
        self.review.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        for column in (0, 1):
            self.review.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.review.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.layout_box.addWidget(self.review)
        self.layout_box.addWidget(self.summary)

    def field(self, label, control, *, dirty=True):
        control.setObjectName("calibrationGuided" + self.workflow.title() + "Field" + str(len(self._fields)))
        self.form.addRow(_FormLabel(self), control)
        self._fields.append((control, label))
        if dirty:
            signal = getattr(control, "textChanged", None) or getattr(control, "valueChanged", None) or getattr(control, "currentIndexChanged", None) or getattr(control, "toggled", None)
            if signal is not None:
                signal.connect(self.mark_dirty)
        return control

    def edit(self, label, value="", *, dirty=True):
        control = QLineEdit(value, self)
        control.setMaxLength(1024)
        control.textChanged.connect(control.setToolTip)
        return self.field(label, control, dirty=dirty)

    def number(self, label, value, minimum=.000001, maximum=1e6, decimals=6, *, dirty=True):
        control = QDoubleSpinBox(self)
        control.setRange(minimum, maximum)
        control.setDecimals(decimals)
        control.setValue(value)
        return self.field(label, control, dirty=dirty)

    def integer(self, label, value, minimum=3, maximum=64):
        control = QSpinBox(self)
        control.setRange(minimum, maximum)
        control.setValue(value)
        return self.field(label, control)

    def choice(self, label, entries, *, dirty=True):
        control = QComboBox(self)
        control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        control.setMinimumContentsLength(12)
        for text, value in entries:
            control.addItem(self.tr(text), value)
        self._combos.append((control, entries))
        return self.field(label, control, dirty=dirty)

    def file(self, label, *, filter_text="CSV (*.csv)", directory=False, dirty=True):
        edit = QLineEdit(self)
        edit.setObjectName("calibrationGuided" + self.workflow.title() + "Path" + str(len(self._fields)))
        edit.setMaxLength(4096)
        edit.textChanged.connect(edit.setToolTip)
        button = QPushButton(self)
        button.setObjectName("calibrationGuided" + self.workflow.title() + "File" + str(len(self._fields)))
        def browse():
            self.owner._require_action()
            if self.owner.is_busy:
                return
            path = QFileDialog.getExistingDirectory(self, self.tr(label), edit.text()) if directory else QFileDialog.getOpenFileName(self, self.tr(label), edit.text(), self.tr(filter_text))[0]
            if path:
                edit.setText(path)
        button.clicked.connect(browse)
        row = QGridLayout()
        row.addWidget(edit, 0, 0)
        row.addWidget(button, 0, 1)
        self.form.addRow(_FormLabel(self), row)
        self._fields.append((edit, label))
        self._buttons.append((button, QT_TRANSLATE_NOOP("GuidedPage", "Выбрать…")))
        if dirty:
            edit.textChanged.connect(self.mark_dirty)
        return edit

    def confirmation(self, label):
        checkbox = QCheckBox(self)
        checkbox.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        checkbox.setObjectName("calibrationGuided" + self.workflow.title() + "Confirm" + str(len(self._checks)))
        caption = QLabel(self)
        caption.setWordWrap(True)
        self._wrapped_label(caption)
        caption.setBuddy(checkbox)
        row = QGridLayout()
        row.addWidget(checkbox, 0, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(caption, 0, 1)
        row.setColumnStretch(1, 1)
        self.form.addRow(row)
        self._checks.append((checkbox, caption, label))
        checkbox.toggled.connect(self.mark_dirty)
        return checkbox

    def button(self, label, callback, name):
        control = QPushButton(self)
        control.setObjectName(name)
        control.clicked.connect(lambda: self.guard(callback))
        self.layout_box.addWidget(control)
        self._buttons.append((control, label))
        return control

    def guard(self, callback):
        try:
            self.owner._require_action()
            if self.owner.is_busy:
                raise RuntimeError(self.tr("Дождитесь завершения текущей операции"))
            return callback()
        except (ValueError, OSError, RuntimeError) as exc:
            self.summary.setText(str(exc))

    def mark_dirty(self, *_):
        if self.owner.is_busy:
            self.owner._generation += 1
        self.document, self.input_path = None, ""
        self.review.setRowCount(0)
        self._rows, self._roles = [], []
        self.summary.setText(self.tr("Параметры изменены. Импортируйте и проверьте набор заново."))
        if hasattr(self, "run"):
            self.refresh()

    def apply_import(self, result):
        self.document = result.get("document")
        self.input_path = result["input_path"]
        self._rows = result["rows"]
        self._roles = []
        self.review.setRowCount(len(self._rows))
        for index, row in enumerate(self._rows):
            for column, value in enumerate((row["uid"], row["detail"])):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.review.setItem(index, column, item)
            role = QComboBox(self.review)
            role.setObjectName("calibrationGuided" + self.workflow.title() + "Role" + str(index))
            for text, value in ((self.tr("Для расчёта"), "training"), (self.tr("Независимая проверка"), "validation"), (self.tr("Исключить"), "excluded")):
                role.addItem(text, value)
            role.setCurrentIndex(role.findData(row["role"]))
            role.setEnabled(self.workflow != "imu")
            role.currentIndexChanged.connect(self.roles_changed)
            self.review.setCellWidget(index, 2, role)
            self._roles.append(role)
        self.summary.setText(self.format_summary(result["summary"]))
        self.refresh()

    def roles_changed(self, *_):
        training = sum(role.currentData() == "training" for role in self._roles)
        validation = sum(role.currentData() == "validation" for role in self._roles)
        self.summary.setText(self.tr("Для расчёта: {training}; независимая проверка: {validation}. Изменённые роли проверяются при запуске.").format(training=training, validation=validation))

    def reviewed_document(self):
        self.owner._require_action()
        if not self.document:
            raise CalibrationError(self.tr("Сначала импортируйте и проверьте набор"))
        document = deepcopy(self.document)
        roles = {row["uid"]: role.currentData() for row, role in zip(self._rows, self._roles)}
        field = "views" if self.workflow == "rig" else "samples"
        document[field] = [row for row in document[field] if roles[row["uid"]] != "excluded"]
        document["validation_ids"] = [uid for uid, role in roles.items() if role == "validation"]
        minimum = 4 if self.workflow == "rig" else 8
        if len(document[field]) - len(document["validation_ids"]) < minimum or len(document["validation_ids"]) < 2:
            raise CalibrationError(self.tr("Недостаточно наблюдений для расчёта или отдельной проверки"))
        return document

    def export_template(self, kind):
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Сохранить шаблон CSV"), kind + ".csv", self.tr("CSV (*.csv)"))
        if path:
            self.owner._start("guided_import", {"workflow": "template", "template_kind": kind, "path": path}, propagate=True)

    def import_payload(self):
        raise NotImplementedError

    def add_target(self, *, checkerboard_only=False):
        entries = [(QT_TRANSLATE_NOOP("GuidedPage", "Шахматная доска"), "checkerboard")]
        if not checkerboard_only:
            entries.append(("ChArUco", "charuco"))
            entries.extend(((QT_TRANSLATE_NOOP("GuidedPage", "Симметричная сетка кругов"), "circles_symmetric"), (QT_TRANSLATE_NOOP(
                "GuidedPage",
                "Асимметричная сетка кругов",
            ), "circles_asymmetric")))
        self.target_kind = self.choice(QT_TRANSLATE_NOOP("GuidedPage", "Мишень"), entries)
        self.target_kind.currentIndexChanged.connect(self._target_labels)
        self.target_columns = self.integer(QT_TRANSLATE_NOOP(
            "GuidedPage",
            "Столбцы мишени / внутренние углы",
        ), 8)
        self.target_rows = self.integer(QT_TRANSLATE_NOOP(
            "GuidedPage",
            "Строки мишени / внутренние углы",
        ), 6)
        self.target_square = self.number(QT_TRANSLATE_NOOP(
            "GuidedPage",
            "Измеренная сторона клетки (mm)",
        ), 30, .001, decimals=3)
        self.target_marker_ratio = self.number(QT_TRANSLATE_NOOP(
            "GuidedPage",
            "Доля маркера ChArUco",
        ), .7, .1, .9, decimals=3)
        self.target_dictionary = self.choice(QT_TRANSLATE_NOOP("GuidedPage", "Словарь ChArUco"), [(value, value) for value in ("DICT_4X4_50", "DICT_4X4_100", "DICT_5X5_100", "DICT_6X6_250")])
        self.metric_confirmed = self.confirmation(QT_TRANSLATE_NOOP(
            "GuidedPage",
            "Размер клетки измерен после печати; координаты мишени заданы в миллиметрах",
        ))

    def _target_labels(self, *_):
        if not hasattr(self, "target_square"):
            return
        circle = self.target_kind.currentData().startswith("circles_")
        caption = self.tr("Измеренный шаг сетки (mm)") if circle else self.tr("Измеренная сторона клетки (mm)")
        self.form.labelForField(self.target_square).setText(caption)
        self.target_square.setAccessibleName(caption)
        if circle:
            self.target_square.setToolTip(self.tr("Симметричная сетка: шаг центров по X/Y. Асимметричная: шаг по Y, 2×шаг по X, чередующиеся строки сдвинуты на шаг; диаметр круга 0,4×шаг."))
        else:
            self.target_square.setToolTip("")
        for checkbox, label, _ in self._checks:
            if checkbox is self.metric_confirmed:
                text = self.tr("Шаг центров кругов измерен после печати; геометрия сетки подтверждена") if circle else self.tr("Размер клетки измерен после печати; координаты мишени заданы в миллиметрах")
                label.setText(text)
                checkbox.setAccessibleName(text)
        self.refresh()

    def target(self):
        from dataclasses import asdict
        from vision.calibration.contracts import TargetSpec
        return asdict(TargetSpec(kind=self.target_kind.currentData(), columns=self.target_columns.value(), rows=self.target_rows.value(),
                                square_size=self.target_square.value(), metric=self.metric_confirmed.isChecked(),
                                marker_ratio=self.target_marker_ratio.value(), dictionary=self.target_dictionary.currentData()))

    def start_import(self):
        self.owner._require_action()
        if self.owner.is_busy:
            raise RuntimeError(self.tr("Дождитесь завершения текущей операции"))
        payload = {"workflow": self.workflow, **self.import_payload()}
        self.mark_dirty()
        return self.owner._start("guided_import", payload, propagate=True)

    def refresh(self):
        enabled = self.owner._allowed() and not self.owner.is_busy
        for control, _ in self._fields:
            control.setEnabled(enabled)
        for control, _ in self._buttons:
            control.setEnabled(enabled)
        for checkbox, caption, _ in self._checks:
            checkbox.setEnabled(enabled)
            caption.setEnabled(enabled)
        self.review.setEnabled(enabled)
        if hasattr(self, "run"):
            self.run.setEnabled(enabled and bool(self.input_path))

    def retranslate_ui(self):
        for control, label in self._fields:
            text = self.tr(label)
            control.setAccessibleName(text)
        for row in range(self.form.rowCount()):
            label_item = self.form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            field_item = self.form.itemAt(row, QFormLayout.ItemRole.FieldRole)
            if not label_item or not field_item:
                continue
            widget = field_item.widget()
            if widget is None and field_item.layout() is not None:
                widget = field_item.layout().itemAt(0).widget()
            text = next((text for control, text in self._fields if control is widget), None)
            if text is not None:
                label_item.widget().setText(self.tr(text))
                label_item.widget().setWordWrap(True)
                self._wrapped_label(label_item.widget())
        for control, text in self._buttons:
            control.setText(self.tr(text))
            control.setAccessibleName(self.tr(text))
        for combo, entries in self._combos:
            for index, (text, _) in enumerate(entries):
                combo.setItemText(index, self.tr(text))
        for checkbox, caption, text in self._checks:
            caption.setText(self.tr(text))
            checkbox.setAccessibleName(self.tr(text))
        self.review.setHorizontalHeaderLabels([self.tr("Наблюдение"), self.tr("Сопоставление и время"), self.tr("Роль")])
        self.review.setAccessibleName(self.tr("Проверенный импорт и независимые роли"))
        for role in self._roles:
            for index, text in enumerate((self.tr("Для расчёта"), self.tr("Независимая проверка"), self.tr("Исключить"))):
                role.setItemText(index, text)
        self._target_labels()

    def _wrapped_label(self, label):
        horizontal = (QSizePolicy.Policy.Expanding if self.form.rowWrapPolicy() == QFormLayout.RowWrapPolicy.WrapAllRows
                      else QSizePolicy.Policy.Preferred)
        policy = QSizePolicy(horizontal, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        label.setSizePolicy(policy)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        policy = (QFormLayout.RowWrapPolicy.WrapAllRows if self.width() < 850
                  else QFormLayout.RowWrapPolicy.WrapLongRows)
        if self.form.rowWrapPolicy() != policy:
            self.form.setRowWrapPolicy(policy)
        for row in range(self.form.rowCount()):
            item = self.form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if item is not None:
                self._wrapped_label(item.widget())
                item.widget().updateGeometry()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
