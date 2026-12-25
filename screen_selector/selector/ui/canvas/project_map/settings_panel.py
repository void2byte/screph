"""The gear above Canvas: how the project map looks, changed live.

The panel edits a ``MapAppearance`` and the reach of the owner's view (distance and
number of objects). It owns no state of its own: ``sync`` fills it from the layer.
"""

from __future__ import annotations

from dataclasses import replace
from functools import partial

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider,
    QToolButton, QVBoxLayout, QWidget,
)

from .appearance import CLIP_VIEWS, DEPTH_MODES, EXTENTS, LINK_SHAPES, RANGES, TITLE_MODES, MapAppearance
from .layout import STRATEGIES

HOPS = (1, 2, 4, 6, 8)
LIMITS = (16, 40, 80, 160, 256)


class _Choice(QWidget):
    """A row of exclusive buttons: every option is visible at once, no nested popup."""

    picked = Signal(object)

    def __init__(self, values, parent=None):
        super().__init__(parent)
        self.values = tuple(values)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = []
        for value in self.values:
            button = QToolButton(self)
            button.setCheckable(True)
            button.setAutoRaise(False)
            button.clicked.connect(partial(self._clicked, value))
            self.group.addButton(button)
            layout.addWidget(button)
            self.buttons.append(button)
        # A value that is none of the buttons came with a view taken over from an agent.
        self.other = QLabel(self)
        self.other.setObjectName("mapSettingsOtherValue")
        self.other.hide()
        layout.addWidget(self.other)
        layout.addStretch(1)

    def set_texts(self, texts: dict):
        for value, button in zip(self.values, self.buttons):
            button.setText(texts.get(value, str(value)))

    def set_value(self, value):
        listed = value in self.values
        # An exclusive group refuses to uncheck its checked button, so a value outside the
        # list left the previous choice highlighted.
        self.group.setExclusive(False)
        for option, button in zip(self.values, self.buttons):
            button.setChecked(option == value)
        self.group.setExclusive(True)
        self.other.setText("" if listed else f"<b>{value}</b>")
        self.other.setVisible(not listed)

    def _clicked(self, value, _checked=False):
        self.picked.emit(value)


class _Percent(QWidget):
    """A slider in percent with its value beside it."""

    moved = Signal(float)

    def __init__(self, low: float, high: float, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(round(low * 100), round(high * 100))
        self.slider.setSingleStep(5)
        self.slider.setPageStep(10)
        self.value = QLabel(self)
        self.value.setMinimumWidth(self.value.fontMetrics().horizontalAdvance("200 %") + 4)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.value)
        self.slider.valueChanged.connect(self._changed)

    def set_value(self, value: float):
        self.slider.blockSignals(True)
        self.slider.setValue(round(value * 100))
        self.slider.blockSignals(False)
        self.value.setText(f"{self.slider.value()} %")

    def _changed(self, value):
        self.value.setText(f"{value} %")
        self.moved.emit(value / 100)


class MapSettingsPanel(QFrame):
    """Popup under the gear. Every change applies at once and is remembered."""

    changed = Signal(object)          # MapAppearance
    reach_changed = Signal(str, int)  # "hops" or "limit", value
    relayout = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("canvasProjectMapSettingsPanel")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.appearance = MapAppearance()
        self._labels: dict[QWidget, QLabel] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(6)
        head = QHBoxLayout()
        self.title = QLabel(self)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.reset = QPushButton(self)
        self.reset.setObjectName("canvasProjectMapSettingsReset")
        self.reset.clicked.connect(self._reset)
        head.addWidget(self.title, 1)
        head.addWidget(self.reset)
        root.addLayout(head)

        self.extent = _Choice(EXTENTS, self)
        self.extent.picked.connect(partial(self._set, "extent"))
        self.clips = _Choice(CLIP_VIEWS, self)
        self.clips.picked.connect(partial(self._set, "clips"))
        self.hops = _Choice(HOPS, self)
        self.hops.picked.connect(partial(self._reach, "hops"))
        self.limit = _Choice(LIMITS, self)
        self.limit.picked.connect(partial(self._reach, "limit"))
        self.reach_box, reach = self._section(root)
        self._row(reach, self.extent)
        self._row(reach, self.clips)
        self._row(reach, self.hops)
        self._row(reach, self.limit)

        self.shape = _Choice(LINK_SHAPES, self)
        self.shape.picked.connect(partial(self._set, "link_shape"))
        self.curvature = _Percent(*RANGES["curvature"], parent=self)
        self.curvature.moved.connect(partial(self._set, "curvature"))
        self.thickness = _Percent(*RANGES["link_width"], parent=self)
        self.thickness.moved.connect(partial(self._set, "link_width"))
        self.signals = QCheckBox(self)
        self.signals.toggled.connect(partial(self._set, "signals"))
        self.links_box, links = self._section(root)
        for widget in (self.shape, self.curvature, self.thickness):
            self._row(links, widget)
        links.addRow(self.signals)

        self.strategy = _Choice(STRATEGIES, self)
        self.strategy.picked.connect(partial(self._set, "strategy"))
        self.spread = _Percent(*RANGES["spread"], parent=self)
        self.spread.moved.connect(partial(self._set, "spread"))
        self.arrange = QPushButton(self)
        self.arrange.clicked.connect(self.relayout)
        self.layout_box, arrangement = self._section(root)
        self._row(arrangement, self.strategy)
        self._row(arrangement, self.spread)
        arrangement.addRow(self.arrange)

        self.thumbs = _Percent(*RANGES["thumb_scale"], parent=self)
        self.thumbs.moved.connect(partial(self._set, "thumb_scale"))
        self.titles = _Choice(TITLE_MODES, self)
        self.titles.picked.connect(partial(self._set, "titles"))
        self.depth = _Choice(DEPTH_MODES, self)
        self.depth.picked.connect(partial(self._set, "depth_mode"))
        self.halos = QCheckBox(self)
        self.halos.toggled.connect(partial(self._set, "halos"))
        self.agent_views = QCheckBox(self)
        self.agent_views.toggled.connect(partial(self._set, "agent_views"))
        self.nodes_box, nodes = self._section(root)
        self._row(nodes, self.thumbs)
        self._row(nodes, self.titles)
        self._row(nodes, self.depth)
        nodes.addRow(self.halos)
        nodes.addRow(self.agent_views)

        self.opacity = _Percent(*RANGES["map_opacity"], parent=self)
        self.opacity.moved.connect(partial(self._set, "map_opacity"))
        self.around_box, around = self._section(root)
        self._row(around, self.opacity)
        self.retranslate()

    def _section(self, root):
        label = QLabel(self)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        root.addSpacing(4)
        root.addWidget(label)
        form = QFormLayout()
        form.setContentsMargins(8, 0, 0, 0)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        root.addLayout(form)
        return label, form

    def _row(self, form: QFormLayout, field: QWidget):
        label = QLabel(self)
        label.setBuddy(field)
        self._labels[field] = label
        form.addRow(label, field)

    def retranslate(self, strategy_titles: dict | None = None, depth_titles: dict | None = None):
        self.title.setText(self.tr("Вид карты"))
        self.reset.setText(self.tr("Сбросить"))
        self.reset.setToolTip(self.tr("Вернуть вид карты по умолчанию"))
        self.links_box.setText(self.tr("Связи"))
        self.layout_box.setText(self.tr("Раскладка"))
        self.nodes_box.setText(self.tr("Узлы"))
        self.reach_box.setText(self.tr("Охват"))
        self.around_box.setText(self.tr("Карта вокруг изображения"))
        for field, text in (
            (self.shape, self.tr("Форма")),
            (self.curvature, self.tr("Изгиб дуг")),
            (self.thickness, self.tr("Толщина")),
            (self.strategy, self.tr("Вид графа")),
            (self.spread, self.tr("Между узлами")),
            (self.thumbs, self.tr("Миниатюры")),
            (self.titles, self.tr("Подписи")),
            (self.depth, self.tr("Глубина")),
            (self.extent, self.tr("Показывать")),
            (self.clips, self.tr("Клипы и разделы")),
            (self.hops, self.tr("Шагов от центра")),
            (self.limit, self.tr("Объектов, не больше")),
            (self.opacity, self.tr("Яркость")),
        ):
            self._labels[field].setText(text)
        self.hops.set_texts({value: str(value) for value in HOPS})
        self.limit.set_texts({value: str(value) for value in LIMITS})
        self.extent.set_texts({"whole": self.tr("Вся карта"), "part": self.tr("Часть вокруг кадра")})
        self.extent.setToolTip(self.tr(
            "Вся карта — все кадры и связи проекта на постоянных местах. Карта меняется, только когда меняется "
            "проект или фильтр.\nЧасть вокруг кадра — соседи открытого кадра: карта строится заново при переходе "
            "на другой кадр, ветки сворачиваются в стопки."))
        self.clips.set_texts({"decks": self.tr("Стопки кадров"), "nodes": self.tr("Узлы со связями")})
        self.clips.setToolTip(self.tr(
            "Стопки кадров — на карте все кадры проекта, кадры одного клипа или раздела лежат одной стопкой. "
            "При приближении они разъезжаются, и кадр под указателем открывается в рабочей области.\n"
            "Узлы со связями — клипы и разделы стоят отдельными узлами, к ним ведут связи от кадров."))
        self.shape.set_texts({"arcs": self.tr("Дуги"), "straight": self.tr("Прямые")})
        self.strategy.set_texts(strategy_titles or {})
        self.depth.set_texts(depth_titles or {})
        self.titles.set_texts({"auto": self.tr("По масштабу"), "near": self.tr("Крупные"),
                               "none": self.tr("При наведении")})
        self.titles.setToolTip(self.tr("По масштабу — все, что помещаются; крупные — только у больших узлов; "
                                       "при наведении — только у узла под курсором и выбранного"))
        self.depth.setToolTip(self.tr("Как дальние узлы отличаются от ближних: перспектива, только размер "
                                      "или плоская карта"))
        self.thumbs.setToolTip(self.tr("Размер миниатюр в облаках узлов"))
        self.signals.setText(self.tr("Сигналы направления на связях"))
        self.arrange.setText(self.tr("Упорядочить заново"))
        self.arrange.setToolTip(self.tr("Забыть перетащенные места узлов и разложить карту заново"))
        self.halos.setText(self.tr("Ореолы облаков и клипов"))
        self.agent_views.setText(self.tr("В стопках учитывать изображения, открытые агентом"))
        self.agent_views.setToolTip(self.tr(
            "Сверху стопок лежит изображение, просмотренное последним (по истории над холстом). "
            "Выключите, чтобы учитывались только ваши просмотры."))
        self.spread.setToolTip(self.tr("Меньше — облака плотнее, больше — просторнее"))
        self.opacity.setToolTip(self.tr("Насколько заметна карта вокруг редактируемого изображения"))
        self.hops.setToolTip(self.tr("Сколько связей от центра карта проходит в стороны"))
        self.limit.setToolTip(self.tr("Больше объектов — полнее карта, но медленнее"))
        for choice in (self.hops, self.limit):
            choice.other.setToolTip(self.tr("Это значение пришло из вида агента. "
                                            "Нажмите кнопку, чтобы задать своё."))

    def sync(self, appearance: MapAppearance, hops: int, limit: int):
        """Show the current values without echoing them back as changes."""
        self.appearance = appearance
        for widget in (self.signals, self.halos, self.agent_views):
            widget.blockSignals(True)
        self.shape.set_value(appearance.link_shape)
        self.curvature.set_value(appearance.curvature)
        self.curvature.setEnabled(appearance.link_shape == "arcs")
        self.thickness.set_value(appearance.link_width)
        self.signals.setChecked(appearance.signals)
        self.strategy.set_value(appearance.strategy)
        self.spread.set_value(appearance.spread)
        self.thumbs.set_value(appearance.thumb_scale)
        self.titles.set_value(appearance.titles)
        self.depth.set_value(appearance.depth_mode)
        self.halos.setChecked(appearance.halos)
        self.agent_views.setChecked(appearance.agent_views)
        self.opacity.set_value(appearance.map_opacity)
        self.extent.set_value(appearance.extent)
        self.clips.set_value(appearance.clips)
        self._allow(appearance)
        self.hops.set_value(hops)
        self.limit.set_value(limit)
        for widget in (self.signals, self.halos, self.agent_views):
            widget.blockSignals(False)

    def _allow(self, appearance: MapAppearance):
        """The whole map has no centre to count steps, objects and depth from. Frames in decks lie by
        time and have no clouds."""
        whole = appearance.extent == "whole"
        decks = whole and appearance.clips == "decks"
        for field, allowed in ((self.hops, not whole), (self.limit, not whole), (self.depth, not whole),
                               (self.clips, whole), (self.strategy, not decks), (self.thumbs, not decks),
                               (self.agent_views, not decks), (self.spread, decks or appearance.strategy != "strata")):
            field.setEnabled(allowed)
            if field in self._labels:
                self._labels[field].setEnabled(allowed)

    def popup_under(self, anchor: QWidget):
        """Open below the gear, kept inside the screen that shows it."""
        self.adjustSize()
        place = anchor.mapToGlobal(QPoint(anchor.width() - self.width(), anchor.height() + 2))
        screen = anchor.screen().availableGeometry() if anchor.screen() else None
        if screen is not None:
            place.setX(max(screen.left(), min(place.x(), screen.right() - self.width())))
            if place.y() + self.height() > screen.bottom():
                place.setY(max(screen.top(), anchor.mapToGlobal(QPoint(0, 0)).y() - self.height() - 2))
        self.move(place)
        self.show()

    def _set(self, name, value, *_):
        appearance = replace(self.appearance, **{name: value})
        if appearance == self.appearance:
            return
        self.appearance = appearance
        self.curvature.setEnabled(appearance.link_shape == "arcs")
        self._allow(appearance)
        self.changed.emit(appearance)

    def _reach(self, name, value, *_):
        self.reach_changed.emit(name, int(value))

    def _reset(self, *_):
        self.appearance = MapAppearance()
        self.changed.emit(self.appearance)
