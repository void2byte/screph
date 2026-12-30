"""Forms for graph controls; no editable raw JSON for built-in controls."""
from __future__ import annotations

import json

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit,
    QSpinBox, QSlider, QVBoxLayout, QWidget,
)

from ui_common.combobox import clear_standard_combo_items, set_combo_item_enabled

from .control_contracts import CONDITIONAL_KINDS, control_defaults, validate_control_params
from .text_formatting import plain_tooltip_html


_STATIC_NODES = frozenset({
    "source_image", "source_point_prompt", "preview_output", "result_output",
    "reroute_image", "reroute_mask", "reroute_contours", "merge_mask", "merge_image",
})


class _CoverageSpinBox(QDoubleSpinBox):
    def textFromValue(self, value):
        text = super().textFromValue(value)
        separator = self.locale().decimalPoint()
        return text.rstrip("0").rstrip(separator) if separator in text else text


class GraphControlSettings(QWidget):
    changed = Signal()

    @staticmethod
    def supports(node_type: str) -> bool:
        return control_defaults(node_type) is not None or node_type in _STATIC_NODES

    def __init__(self, node_type: str, params: dict, parent=None):
        super().__init__(parent)
        self.node_type = node_type
        self.setObjectName("cvGraphControlSettings")
        self.widgets = {}
        self.labels = {}
        self._loading = False
        self._initial_param_error = ""
        self._value_fields = []
        self._field_choices = None
        self._mask_example = None
        self._blend_slider = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.help_label = QLabel(self)
        self.help_label.setWordWrap(True)
        self.help_label.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.help_label)
        self.error_label = QLabel(self)
        self.error_label.setObjectName("cvGraphControlParamError")
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        root.addWidget(self.error_label)
        self.form = QFormLayout()
        root.addLayout(self.form)
        if node_type == "const_bool":
            self._add("value", QCheckBox(self))
        elif node_type == "place_roi_masks":
            self._add("mask_key", QLineEdit(self))
        elif node_type == "mask_combine":
            from .data_operation_widgets import MaskOperationExample
            self._add("operation", QComboBox(self))
            self._mask_example = MaskOperationExample(self)
            root.addWidget(self._mask_example)
        elif node_type == "image_blend":
            weight = _CoverageSpinBox(self)
            weight.setRange(0, 100)
            weight.setDecimals(6)
            weight.setSuffix(" %")
            self._add("percent_b", weight)
            self._blend_slider = QSlider(Qt.Orientation.Horizontal, self)
            self._blend_slider.setObjectName("cvGraphBlendSlider")
            self._blend_slider.setRange(0, 10000)
            self._blend_slider.setSingleStep(100)
            self._blend_slider.setPageStep(1000)
            root.addWidget(self._blend_slider)
            self._blend_slider.valueChanged.connect(lambda value: weight.setValue(value / 100))
            self._blend_label = QLabel(self)
            root.addWidget(self._blend_label)
        elif node_type == "extract_value":
            self._add_path()
            self._add("value_type", QComboBox(self))
        elif node_type.startswith("condition_") or node_type == "logic_boolean":
            self._add("operator", QComboBox(self))
            if node_type == "condition_text":
                text = QLineEdit(self)
                text.setMaxLength(4096)
                self._add("text", text)
                self._add("ignore_case", QCheckBox(self))
            elif node_type == "condition_value":
                self._add_path()
                self._add("expected_type", QComboBox(self))
                self._add("expected", QLineEdit(self))
            elif node_type != "logic_boolean":
                threshold = _CoverageSpinBox(self) if node_type == "condition_mask" else QSpinBox(self)
                threshold.setRange(0, 100 if node_type == "condition_mask" else 2**31 - 1)
                if isinstance(threshold, QDoubleSpinBox):
                    threshold.setDecimals(6)
                    threshold.setSuffix(" %")
                self._add("threshold", threshold)
        self.retranslate_ui()
        self.set_params(params)
        for widget in self.widgets.values():
            signal = (widget.currentIndexChanged if isinstance(widget, QComboBox)
                      else widget.toggled if isinstance(widget, QCheckBox)
                      else widget.valueChanged if isinstance(widget, (QSpinBox, QDoubleSpinBox))
                      else widget.textChanged)
            signal.connect(self._changed)
        self._update_enabled()

    def _add_path(self):
        path = QLineEdit(self)
        path.setMaxLength(4096)
        self._add("path", path)
        self._field_choices = QComboBox(self)
        self._field_choices.setObjectName("cvGraphValueFieldPicker")
        self._field_choices.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._field_choices.setMinimumContentsLength(28)
        self._field_label = QLabel(self)
        self._field_label.setBuddy(self._field_choices)
        self.form.addRow(self._field_label, self._field_choices)
        self._field_choices.activated.connect(self._select_field)

    def set_value_fields(self, fields):
        self._value_fields = [dict(field) for field in fields[:100]
                              if isinstance(field, dict) and isinstance(field.get("path"), str)
                              and len(field["path"]) <= 512 and isinstance(field.get("kind"), str)
                              and field["kind"] in {"number", "text", "boolean", "null"}]
        self._refresh_field_choices()

    def _refresh_field_choices(self):
        if self._field_choices is None:
            return
        combo = self._field_choices
        blocked = combo.blockSignals(True)
        combo.clear()
        combo.addItem(self.tr("Выберите поле из последнего запуска") if self._value_fields else self.tr("Нет полей — путь можно ввести вручную"), None)
        types = {"number": self.tr("число"), "text": self.tr("текст"), "boolean": self.tr("логическое"), "null": "null"}
        for field in self._value_fields:
            path = field["path"] or self.tr("Всё значение")
            text = f"{path} · {types[field['kind']]} · {str(field.get('preview', ''))[:81]}"
            combo.addItem(text, field["path"])
            combo.setItemData(combo.count() - 1, plain_tooltip_html(text), Qt.ItemDataRole.ToolTipRole)
        combo.setEnabled(bool(self._value_fields))
        index = combo.findData(self.widgets["path"].text())
        combo.setCurrentIndex(max(0, index))
        combo.blockSignals(blocked)

    def _select_field(self, index):
        path = self._field_choices.itemData(index)
        if path is not None:
            self.widgets["path"].setText(path)

    def _add(self, key, widget):
        widget.setObjectName(f"cvGraphControl_{key}")
        label = QLabel(self)
        label.setBuddy(widget)
        self.labels[key] = label
        self.widgets[key] = widget
        self.form.addRow(label, widget)

    def _changed(self, *_):
        if self._loading:
            return
        self._initial_param_error = ""
        self.error_label.hide()
        self._update_enabled()
        self.changed.emit()

    def _update_enabled(self):
        if self._mask_example is not None:
            self._mask_example.set_operation(self.widgets["operation"].currentData())
        if self._blend_slider is not None:
            value = self.widgets["percent_b"].value()
            blocked = self._blend_slider.blockSignals(True)
            self._blend_slider.setValue(round(value * 100))
            self._blend_slider.blockSignals(blocked)
            self._blend_label.setText(self.tr("A: {a:g} %  ·  B: {b:g} %").format(a=100-value, b=value))
        if self._field_choices is not None:
            index = self._field_choices.findData(self.widgets["path"].text())
            self._field_choices.setCurrentIndex(max(0, index))
        if "text" in self.widgets:
            self.widgets["text"].setEnabled(self.widgets["operator"].currentData() != "nonempty")
        if "expected_type" in self.widgets:
            kind = self.widgets["expected_type"].currentData()
            self.widgets["expected"].setEnabled(kind not in {"null", "true", "false"})
            combo = self.widgets["operator"]
            for index in range(combo.count()):
                set_combo_item_enabled(combo, index, kind == "number" or combo.itemData(index) in {"eq", "ne"})
            if kind != "number" and combo.currentData() not in {"eq", "ne"}:
                combo.setCurrentIndex(combo.findData("eq"))

    def _choices(self, key, choices):
        combo = self.widgets.get(key)
        if combo is None:
            return
        current = combo.currentData()
        blocked = combo.blockSignals(True)
        # PySide keeps wrappers of items taken through model().item() after a plain clear().
        clear_standard_combo_items(combo)
        for value, label in choices:
            combo.addItem(label, value)
        index = combo.findData(current)
        if index >= 0:
            combo.setCurrentIndex(index)
        combo.blockSignals(blocked)

    def retranslate_ui(self):
        names = {"operator": self.tr("Сравнение"), "threshold": self.tr("Порог"),
                 "text": self.tr("Искомый текст"), "ignore_case": self.tr("Без учёта регистра"),
                 "mask_key": self.tr("Ключ выхода маски"),
                 "path": self.tr("Путь к значению"), "expected_type": self.tr("Тип значения"),
                 "expected": self.tr("Сравнить со значением"), "value": self.tr("Истина"),
                 "operation": self.tr("Операция"), "percent_b": self.tr("Доля изображения B"),
                 "value_type": self.tr("Ожидаемый тип")}
        for key, label in self.labels.items():
            label.setText(names[key])
            self.widgets[key].setAccessibleName(names[key])
        if self.node_type == "logic_boolean":
            choices = [("and", self.tr("И — оба условия")), ("or", self.tr("ИЛИ — хотя бы одно")),
                       ("xor", self.tr("Исключающее ИЛИ — ровно одно")), ("not", self.tr("НЕ — инверсия A"))]
        elif self.node_type == "condition_text":
            choices = [("nonempty", self.tr("Есть непустой текст")), ("contains", self.tr("Содержит")),
                       ("equals", self.tr("Совпадает целиком")), ("starts_with", self.tr("Начинается с"))]
        else:
            choices = [("eq", self.tr("Равно (=)")), ("ne", self.tr("Не равно (≠)")),
                       ("gt", self.tr("Больше (>)")), ("ge", self.tr("Не меньше (≥)")),
                       ("lt", self.tr("Меньше (<)")), ("le", self.tr("Не больше (≤)"))]
        self._choices("operator", choices)
        self._choices("operation", [("union", self.tr("Объединение — A или B")),
                                    ("intersection", self.tr("Пересечение — A и B")),
                                    ("subtract", self.tr("Вычитание — A минус B")),
                                    ("xor", self.tr("Исключающее ИЛИ — без пересечения"))])
        self._choices("value_type", [("any", self.tr("Любое одиночное значение")), ("number", self.tr("Число")),
                                     ("text", self.tr("Текст")), ("boolean", self.tr("Логическое")), ("null", "null")])
        self._choices("expected_type", [("number", self.tr("Число")), ("text", self.tr("Текст")),
                                      ("true", self.tr("Истина")), ("false", self.tr("Ложь")),
                                      ("null", self.tr("Пустое значение (null)"))])
        if "path" in self.widgets:
            self.widgets["path"].setPlaceholderText(self.tr("Например, /score или /items/0/score; пусто — всё значение"))
        if "expected" in self.widgets:
            self.widgets["expected"].setToolTip(self.tr("Для числа используйте точку: 0.85. Типы не преобразуются неявно."))
        if self._field_choices is not None:
            self._field_label.setText(self.tr("Поля результата"))
            self._field_choices.setAccessibleName(self.tr("Поля последнего результата"))
            self._field_choices.setToolTip(self.tr("Образец из последнего запуска подключённого шага, до 100 полей. После изменения обработки структура может отличаться. Выбор поля не запускает обработку."))
            self._refresh_field_choices()
        if self._blend_slider is not None:
            self._blend_slider.setAccessibleName(self.tr("Доля изображения B"))
        if self.node_type in CONDITIONAL_KINDS:
            help_text = self.tr("Подключите логическое условие и выходы ветвей «Да» и «Нет». Выполняется только выбранная ветвь. Ошибка условия или отсутствие выбранного результата останавливает этот узел.")
        elif self.node_type == "condition_mask":
            help_text = self.tr("Доля пикселей маски больше нуля, от 0 до 100 %. Чёрная маска даёт 0 %. Выход «Данные» содержит измеренную долю.")
        elif self.node_type == "condition_value":
            help_text = self.tr("Сравните число, текст, логическое значение или null из выхода «Данные», в том числе из кода Python. Путь использует /ключ/индекс; ~1 означает / в ключе. Отсутствующий путь — ошибка.")
        elif self.node_type == "condition_text":
            help_text = self.tr("Проверка распознанного текста без кода и регулярных выражений. Пустая строка является результатом; отсутствие результата — ошибка.")
        elif self.node_type.startswith("condition_"):
            help_text = self.tr("Сравните количество найденных объектов с порогом. Пустая коллекция даёт 0. Выход «Данные» содержит количество. Подключайте коллекцию объектов, в том числе из YOLO.")
        elif self.node_type == "logic_boolean":
            help_text = self.tr("Соедините условия A и B. Для НЕ требуется только A; B не вычисляется. Ошибка входа не превращается в ложное условие.")
        elif self.node_type == "merge_mask":
            help_text = self.tr("Подключите к одному входу одну или несколько масок в одинаковых координатах. Для каждого пикселя берётся максимум без преобразования в 0 и 255.")
        elif self.node_type == "merge_image":
            help_text = self.tr("Подключите к одному входу одно или несколько изображений в одинаковых координатах. Каждый канал усредняется по всем изображениям с равными весами. Размеры и число каналов должны совпадать.")
        elif self.node_type == "collect_detections":
            help_text = self.tr("Соедините один или несколько списков объектов. Порядок входов и источник каждой находки сохраняются. Совпадающие рамки остаются отдельными объектами.")
        elif self.node_type == "place_roi_masks":
            help_text = self.tr("Подключите родительское изображение и результаты шага «Для каждого объекта». Маски переносятся по ближайшему соседу. При пересечении берётся максимум. Выход «Данные» содержит счётчики обработки.")
        elif self.node_type == "mask_combine":
            help_text = self.tr("Подключите обе маски A и B из одного источника в одинаковых координатах. Пиксели больше нуля включены; результат — маска 0/255. Для вычитания порядок важен: из A удаляется B. Чёрная маска — допустимый результат.")
        elif self.node_type == "image_blend":
            help_text = self.tr("Подключите изображения A и B одинакового размера и формата из одного источника. 0 % — только A, 100 % — только B; оба входа обязательны. Каналы, включая прозрачность, смешиваются в этой же пропорции; размеры не изменяются.")
        elif self.node_type == "extract_value":
            help_text = self.tr("Извлеките число, текст, логическое значение или null из выхода «Данные». Можно выбрать поле последнего результата или ввести путь вручную. Отсутствующее поле и неверный тип — ошибки; 0, false и null сохраняются. Массивы обрабатывайте в Python.")
        elif self.node_type == "const_bool":
            help_text = self.tr("Постоянное условие для ручного выбора ветви. Для решения по результату добавьте узел условия.")
        else:
            help_text = self.tr("Этот служебный узел настраивается соединениями графа; дополнительных параметров нет.")
        self.help_label.setText(help_text)
        self._refresh_error_label()
        self._update_enabled()

    def _refresh_error_label(self):
        self.error_label.setText(self.tr("Исходные параметры некорректны: {reason}. Показаны значения по умолчанию; измените параметры или нажмите «Сбросить».").format(reason=self._initial_param_error))
        self.error_label.setVisible(bool(self._initial_param_error))

    def set_params(self, params):
        self._loading = True
        values = {**(control_defaults(self.node_type) or {}), **params}
        self._initial_param_error = ""
        try:
            validate_control_params(self.node_type, values)
        except (ValueError, TypeError) as exc:
            self._initial_param_error = str(exc)
            values = control_defaults(self.node_type) or {}
        self._refresh_error_label()
        for key, widget in self.widgets.items():
            value = values.get(key)
            if key in {"expected", "expected_type"}:
                continue
            if isinstance(widget, QComboBox):
                index = widget.findData(value)
                if index >= 0:
                    widget.setCurrentIndex(index)
            elif isinstance(widget, QCheckBox):
                widget.setChecked(value is True)
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                widget.setValue(value)
            else:
                widget.setText(str(value or ""))
        if "expected_type" in self.widgets:
            value = values["expected"]
            kind = ("null" if value is None else "true" if value is True else "false" if value is False
                    else "text" if isinstance(value, str) else "number")
            combo = self.widgets["expected_type"]
            combo.setCurrentIndex(combo.findData(kind))
            self.widgets["expected"].setText(str(value) if value is not None else "")
        self._update_enabled()
        self._loading = False

    def get_params(self):
        if self._initial_param_error:
            raise ValueError(self._initial_param_error)
        params = {}
        for key, widget in self.widgets.items():
            if key in {"expected", "expected_type"}:
                continue
            params[key] = (widget.currentData() if isinstance(widget, QComboBox)
                           else widget.isChecked() if isinstance(widget, QCheckBox)
                           else widget.value() if isinstance(widget, (QSpinBox, QDoubleSpinBox))
                           else widget.text())
        if "expected_type" in self.widgets:
            kind = self.widgets["expected_type"].currentData()
            raw = self.widgets["expected"].text()
            if kind == "number":
                try:
                    expected = json.loads(raw)
                except ValueError as exc:
                    raise ValueError(self.tr("Введите число для сравнения.")) from exc
                if type(expected) not in (int, float):
                    raise ValueError(self.tr("Введите число для сравнения."))
            else:
                expected = {"null": None, "true": True, "false": False, "text": raw}[kind]
            params["expected"] = expected
        validate_control_params(self.node_type, params)
        return params

    def reset(self):
        self.set_params(control_defaults(self.node_type) or {})
        self.changed.emit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "widgets"):
            self.retranslate_ui()
