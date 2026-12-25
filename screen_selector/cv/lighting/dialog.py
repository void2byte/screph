"""Local lighting draft with explicit acceptance and asynchronous pixel preview."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy

import numpy as np
from PySide6.QtCore import QEvent, QSignalBlocker, QT_TRANSLATE_NOOP, Qt, Slot
from PySide6.QtGui import QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea, QSlider, QSpinBox,
    QSplitter, QVBoxLayout, QWidget,
)

from vision.cv_algorithms.lighting import LIGHTING_DEFAULTS
from .controller import LightingPreviewController
from .widgets import HistogramWidget, LightingImageView, LightingStatisticsWidget, image_to_qimage


# Numerical contract belongs to vision; these are presentation ranges/captions.
_CONTROLS = (
    ('brightness', -100, 100, 1, QT_TRANSLATE_NOOP('LightingDialog', 'Яркость'), QT_TRANSLATE_NOOP('LightingDialog', 'Сдвиг в процентах полного диапазона: отрицательные значения затемняют, положительные осветляют.')),
    ('contrast', .1, 3., .01, QT_TRANSLATE_NOOP('LightingDialog', 'Контраст'), QT_TRANSLATE_NOOP('LightingDialog', 'Контраст относительно среднего тона 0,5. Значение 1 сохраняет контраст.')),
    ('gamma', .2, 3., .01, QT_TRANSLATE_NOOP('LightingDialog', 'Гамма'), QT_TRANSLATE_NOOP('LightingDialog', 'Значения меньше 1 осветляют средние тона; больше 1 затемняют.')),
    ('black_point', 0, 254, 1, QT_TRANSLATE_NOOP('LightingDialog', 'Чёрная точка'), QT_TRANSLATE_NOOP('LightingDialog', 'Тоны ниже чёрной точки станут чёрными.')),
    ('white_point', 1, 255, 1, QT_TRANSLATE_NOOP('LightingDialog', 'Белая точка'), QT_TRANSLATE_NOOP('LightingDialog', 'Тоны выше белой точки станут белыми. Должна быть выше чёрной точки.')),
    ('clahe_strength', 0., 1., .01, QT_TRANSLATE_NOOP('LightingDialog', 'Локальный контраст'), QT_TRANSLATE_NOOP('LightingDialog', 'Сила CLAHE: 0 отключает, 1 полностью применяет локальное выравнивание.')),
    ('clip_limit', .5, 6., .05, QT_TRANSLATE_NOOP('LightingDialog', 'Предел CLAHE'), QT_TRANSLATE_NOOP('LightingDialog', 'Ограничивает усиление локального контраста и шума.')),
    ('tile_grid', 2, 16, 1, QT_TRANSLATE_NOOP('LightingDialog', 'Сетка CLAHE'), QT_TRANSLATE_NOOP('LightingDialog', 'Число блоков по каждой оси для локального выравнивания.')),
    ('denoise', 0, 2, 1, QT_TRANSLATE_NOOP('LightingDialog', 'Медианное сглаживание'), QT_TRANSLATE_NOOP('LightingDialog', '0 отключено; 1 — окно 3×3; 2 — окно 5×5.')),
    ('sharpen', 0., 2., .01, QT_TRANSLATE_NOOP('LightingDialog', 'Резкость'), QT_TRANSLATE_NOOP('LightingDialog', 'Усиливает мелкие детали; высокие значения могут усилить шум.')),
    ('saturation', 0., 2., .01, QT_TRANSLATE_NOOP('LightingDialog', 'Насыщенность'), QT_TRANSLATE_NOOP('LightingDialog', '0 убирает цвет, 1 сохраняет цвет. Для серого изображения не применяется.')),
)

_SCOPE_LABELS = (
    QT_TRANSLATE_NOOP('LightingDialog', 'Всё изображение'),
    QT_TRANSLATE_NOOP('LightingDialog', 'Выбранная область'),
    QT_TRANSLATE_NOOP('LightingDialog', 'Область не выбрана'),
)


class LightingDialog(QDialog):
    MAX_INPUT_PIXELS = 12_000_000

    def __init__(self, image: np.ndarray, params: dict, parent=None, *,
                 source_label: str = '', validate_context: Callable[[], bool] | None = None,
                 selection_rect: tuple[int, int, int, int] | None = None):
        super().__init__(parent)
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
                or image.ndim not in (2, 3) or (image.ndim == 3 and image.shape[2] != 3)
                or not image.size or image.shape[0] * image.shape[1] > self.MAX_INPUT_PIXELS):
            raise ValueError(self.tr('Поддерживаются непустые изображения uint8: серые или BGR, до 12 млн пикселей.'))
        self.setObjectName('lightingDialog')
        self.resize(1300, 850)
        if selection_rect is not None:
            if len(selection_rect) != 4 or any(type(value) is not int for value in selection_rect):
                raise ValueError(self.tr('Выделенная область должна задаваться целыми координатами пикселей.'))
            x, y, width, height = selection_rect
            if min(x, y) < 0 or min(width, height) <= 0 or x + width > image.shape[1] or y + height > image.shape[0]:
                raise ValueError(self.tr('Выделенная область находится за пределами полного изображения.'))
        self._selection_rect = selection_rect
        self._view_selection = False
        self._full_image = np.ascontiguousarray(image).copy()
        self._full_image.setflags(write=False)
        self._image = self._full_image
        self._original_qimage = image_to_qimage(self._image)
        self._source_label = source_label
        self._validate_context = validate_context
        self._draft = dict(LIGHTING_DEFAULTS)
        self._draft.update({key: value for key, value in params.items() if key in LIGHTING_DEFAULTS})
        self._draft = {key: round(value, 4) if isinstance(value, float) else value
                       for key, value in self._draft.items()}
        self._undo = []
        self._redo = []
        self._drag_key = None
        self._drag_recorded = False
        self._accepted_params = None
        self._closed = False
        self._preview_valid = False
        self._status_kind, self._status_detail = 'pending', ''
        self._original_stats = self._result_stats = None
        self._recommendation = None
        self._rows = {}
        self._build_ui()
        self.controller = LightingPreviewController(self._image, self)
        self.controller.pending.connect(self._pending)
        self.controller.ready.connect(self._preview_ready)
        self.controller.failed.connect(self._failed)
        self._sync_controls()
        self.retranslate_ui()
        self._request_preview()

    def _button(self, name, callback):
        button = QPushButton(self)
        button.setObjectName(name)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        return button

    def _build_ui(self):
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.scope_label = QLabel(self)
        self.scope_label.setObjectName('lightingInputScope')
        self.scope_label.setWordWrap(True)
        top.addWidget(self.scope_label, 1)
        self.selection_button = self._button('lightingSelectionView', self._change_preview_scope)
        self.selection_button.setCheckable(True)
        self.selection_button.setEnabled(self._selection_rect is not None)
        top.addWidget(self.selection_button)
        self.fullscreen_button = self._button('lightingFullscreen', self.toggle_fullscreen)
        top.addWidget(self.fullscreen_button)
        root.addLayout(top)
        self.scope_hint = QLabel(self)
        self.scope_hint.setWordWrap(True)
        root.addWidget(self.scope_hint)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setObjectName('lightingSplitter')
        preview = QWidget(self)
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QHBoxLayout()
        self.mode_box = QComboBox(self)
        self.mode_box.setObjectName('lightingCompareMode')
        for key in ('wipe', 'result', 'original'):
            self.mode_box.addItem('', key)
        self.mode_box.currentIndexChanged.connect(self._compare_changed)
        toolbar.addWidget(self.mode_box)
        self.fit_button = self._button('lightingFit', lambda: self.image_view.fit_image())
        self.actual_button = self._button('lightingActualSize', lambda: self.image_view.actual_size())
        toolbar.addWidget(self.fit_button)
        toolbar.addWidget(self.actual_button)
        self.zoom_label = QLabel(self)
        toolbar.addWidget(self.zoom_label)
        toolbar.addStretch()
        preview_layout.addLayout(toolbar)
        self.image_view = LightingImageView(self)
        self.image_view.set_image(self._original_qimage)
        self.image_view.zoom_changed.connect(lambda zoom: self.zoom_label.setText(f'{zoom:.0%}'))
        self.image_view.pixel_hovered.connect(self._pixel_hovered)
        preview_layout.addWidget(self.image_view, 1)
        self.wipe_label = QLabel(self)
        self.wipe_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.wipe_slider.setObjectName('lightingWipePosition')
        self.wipe_slider.setRange(0, 100)
        self.wipe_slider.setValue(50)
        self.wipe_slider.valueChanged.connect(lambda value: self.image_view.set_fraction(value / 100))
        preview_layout.addWidget(self.wipe_label)
        preview_layout.addWidget(self.wipe_slider)
        self.pixel_label = QLabel(self)
        self.pixel_label.setObjectName('lightingPixelReadout')
        preview_layout.addWidget(self.pixel_label)
        self.splitter.addWidget(preview)
        self.tools_scroll = QScrollArea(self)
        self.tools_scroll.setObjectName('lightingToolsScroll')
        self.tools_scroll.setWidgetResizable(True)
        self.tools_scroll.setMinimumWidth(345)
        tools = QWidget(self)
        tools_layout = QVBoxLayout(tools)
        self.analysis_group = QGroupBox(self)
        analysis = QVBoxLayout(self.analysis_group)
        self.histogram = HistogramWidget(self)
        analysis.addWidget(self.histogram)
        self.histogram_legend = QLabel(self)
        self.histogram_legend.setWordWrap(True)
        analysis.addWidget(self.histogram_legend)
        self.stats_label = LightingStatisticsWidget(self)
        analysis.addWidget(self.stats_label)
        self.clipping_box = QCheckBox(self)
        self.clipping_box.setObjectName('lightingClippingOverlay')
        self.clipping_box.toggled.connect(self._clipping_changed)
        analysis.addWidget(self.clipping_box)
        self.clipping_legend = QLabel(self)
        self.clipping_legend.setWordWrap(True)
        analysis.addWidget(self.clipping_legend)
        tools_layout.addWidget(self.analysis_group)
        auto = QHBoxLayout()
        self.levels_button = self._button('lightingAutoLevels', lambda: self._auto('levels'))
        self.midtones_button = self._button('lightingAutoMidtones', lambda: self._auto('midtones'))
        auto.addWidget(self.levels_button)
        auto.addWidget(self.midtones_button)
        tools_layout.addLayout(auto)
        self.recommendation_label = QLabel(self)
        self.recommendation_label.setObjectName('lightingRecommendation')
        self.recommendation_label.setWordWrap(True)
        tools_layout.addWidget(self.recommendation_label)
        self.controls_group = QGroupBox(self)
        form = QFormLayout(self.controls_group)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        for key, minimum, maximum, step, caption, help_text in _CONTROLS:
            row = QWidget(self)
            layout = QHBoxLayout(row)
            # Keep wrapped form rows above their polished controls' minimums,
            # including when the first show is already full-screen.
            layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
            layout.setContentsMargins(0, 0, 0, 5)
            slider = QSlider(Qt.Orientation.Horizontal, self)
            slider.setObjectName('lighting_' + key + '_slider')
            scale = 1 if isinstance(LIGHTING_DEFAULTS[key], int) else 100
            slider.setRange(round(minimum * scale), round(maximum * scale))
            spin = QSpinBox(self) if scale == 1 else QDoubleSpinBox(self)
            spin.setObjectName('lighting_' + key)
            spin.setRange(minimum, maximum)
            spin.setSingleStep(step)
            spin.setKeyboardTracking(False)
            if scale != 1:
                spin.setDecimals(4)
            if key == 'brightness':
                spin.setSuffix('%')
            slider.valueChanged.connect(lambda value, name=key, divisor=scale: self._slider_changed(name, value / divisor))
            slider.sliderPressed.connect(lambda name=key: self._slider_pressed(name))
            slider.sliderReleased.connect(self._slider_released)
            spin.valueChanged.connect(lambda value, name=key: self._set_value(name, value))
            label = QLabel(self)
            label.setBuddy(spin)
            layout.addWidget(slider, 1)
            layout.addWidget(spin)
            form.addRow(label, row)
            self._rows[key] = (label, slider, spin, caption, help_text, scale)
        tools_layout.addWidget(self.controls_group)
        history = QHBoxLayout()
        self.undo_button = self._button('lightingUndo', self.undo)
        self.redo_button = self._button('lightingRedo', self.redo)
        self.reset_button = self._button('lightingReset', self.reset)
        for button in (self.undo_button, self.redo_button, self.reset_button):
            history.addWidget(button)
        tools_layout.addLayout(history)
        tools_layout.addStretch()
        self.tools_scroll.setWidget(tools)
        self.splitter.addWidget(self.tools_scroll)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([850, 375])
        root.addWidget(self.splitter, 1)
        self.status_label = QLabel(self)
        self.status_label.setObjectName('lightingStatus')
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.buttons = QDialogButtonBox(self)
        self.accept_button = QPushButton(self)
        self.accept_button.setDefault(True)
        self.buttons.addButton(self.accept_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.accept_button.setObjectName('lightingApplyParameters')
        self.cancel_button = QPushButton(self)
        self.cancel_button.setAutoDefault(False)
        self.buttons.addButton(self.cancel_button, QDialogButtonBox.ButtonRole.RejectRole)
        self.cancel_button.setObjectName('lightingCancel')
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)
        for sequence, callback in [('F11', self.toggle_fullscreen), ('Ctrl+Z', self.undo), ('Ctrl+Shift+Z', self.redo)]:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(callback)

    def _slider_changed(self, key, value):
        if isinstance(LIGHTING_DEFAULTS[key], int):
            value = int(value)
        self._set_value(key, value, group=key)

    def _slider_pressed(self, key):
        self._drag_key = key
        self._drag_recorded = False

    def _slider_released(self):
        self._drag_key = None
        self._drag_recorded = False

    def _set_value(self, key, value, *, group=None):
        draft = dict(self._draft)
        draft[key] = value
        self._change_draft(draft, group=group)

    def _change_draft(self, draft, *, history=True, group=None):
        if self._closed or draft == self._draft:
            return
        if history:
            dragging = group is not None and group == self._drag_key
            if not dragging or not self._drag_recorded:
                self._undo.append(deepcopy(self._draft))
                self._undo = self._undo[-100:]
            if dragging:
                self._drag_recorded = True
            self._redo.clear()
        self._draft = deepcopy(draft)
        self._recommendation = None
        self._sync_controls()
        self._request_preview()

    def _sync_controls(self):
        for key, (_label, slider, spin, _caption, _help, scale) in self._rows.items():
            with QSignalBlocker(slider), QSignalBlocker(spin):
                spin.setValue(self._draft[key])
                slider.setValue(round(self._draft[key] * scale))
        self.undo_button.setEnabled(bool(self._undo))
        self.redo_button.setEnabled(bool(self._redo))
        self._rows['saturation'][1].setEnabled(self._image.ndim == 3)
        self._rows['saturation'][2].setEnabled(self._image.ndim == 3)
        self._render_recommendation()

    def undo(self):
        if self._undo:
            self._redo.append(deepcopy(self._draft))
            self._change_draft(self._undo.pop(), history=False)

    def redo(self):
        if self._redo:
            self._undo.append(deepcopy(self._draft))
            self._change_draft(self._redo.pop(), history=False)

    def reset(self):
        self._change_draft(dict(LIGHTING_DEFAULTS))

    def _request_preview(self):
        self._preview_valid = False
        self.accept_button.setEnabled(False)
        if self._draft['black_point'] >= self._draft['white_point']:
            # Still invalidate a running preview; invalid levels must never accept.
            self.controller.invalidate()
            self._status_kind = 'invalid'
            self._render_status()
            return
        self.controller.request(self._draft)

    def _auto(self, strategy):
        if self._closed:
            return
        self.controller.request(self._draft, strategy=strategy)

    @Slot()
    def _pending(self):
        self._preview_valid = False
        self.accept_button.setEnabled(False)
        self._status_kind = 'pending'
        self._render_status()

    @Slot(object)
    def _preview_ready(self, value):
        if self._closed:
            return
        if value['params'] != self._draft:
            self._undo.append(deepcopy(self._draft))
            self._redo.clear()
            self._draft = deepcopy(value['params'])
        self._recommendation = value['recommendation']
        self._sync_controls()
        self._original_stats, self._result_stats = value['original'], value['result']
        self._result_image = value['image']
        self.image_view.set_preview(self._original_qimage, image_to_qimage(value['image']), value['clipping'],
                                    selection_rect=None if self._view_selection else self._selection_rect)
        self.histogram.set_histograms(self._original_stats['histogram'], self._result_stats['histogram'])
        self._preview_valid = True
        self.accept_button.setEnabled(True)
        self._status_kind = 'ready'
        self._render_statistics()
        self._render_status()

    @Slot(str)
    def _failed(self, reason):
        if not self._closed:
            self._preview_valid = False
            self.accept_button.setEnabled(False)
            self._status_kind, self._status_detail = 'failed', reason
            self._render_status()

    def _compare_changed(self):
        self.image_view.mode = self.mode_box.currentData()
        self.image_view.refresh()
        self.wipe_slider.setEnabled(self.image_view.mode == 'wipe')

    def _clipping_changed(self, enabled):
        self.image_view.show_clipping = enabled
        self.image_view.refresh()

    def _change_preview_scope(self, selected: bool):
        if self._closed or self._selection_rect is None or selected == self._view_selection:
            return
        self._view_selection = selected
        x, y, width, height = self._selection_rect
        self._image = (np.ascontiguousarray(self._full_image[y:y + height, x:x + width])
                       if selected else self._full_image)
        self._image.setflags(write=False)
        self._original_qimage = image_to_qimage(self._image)
        self._result_image = self._image
        self._original_stats = self._result_stats = self._recommendation = None
        self.controller.set_image(self._image)
        self.image_view.set_preview(self._original_qimage, self._original_qimage, QImage(),
                                    selection_rect=None if selected else self._selection_rect)
        self.image_view.fit_image()
        self.histogram.set_histograms([], [])
        self._render_scope()
        self._render_statistics()
        self._render_recommendation()
        self._pixel_hovered(None)
        self._request_preview()

    def _render_scope(self):
        view = self.tr('выделенная область') if self._view_selection else self.tr('полное изображение')
        scope = self.tr(self._source_label) if self._source_label else self.tr('Текущее изображение')
        if self._selection_rect is not None:
            x, y, width, height = self._selection_rect
            scope += self.tr(' ({x}, {y}), {width}×{height} px').format(x=x, y=y, width=width, height=height)
        self.scope_label.setText(self.tr('Просмотр: {view} · {width}×{height} px. Область запуска CV: {scope}.').format(
            view=view, width=self._image.shape[1], height=self._image.shape[0], scope=scope))
        text = self.tr('Показать полное изображение') if self._view_selection else self.tr('Только выделенная область')
        self.selection_button.setText(text)
        self.selection_button.setAccessibleName(text)
        self.selection_button.setToolTip(self.tr('Переключает только просмотр в этом окне. Область запуска CV не меняется.')
                                         if self._selection_rect is not None else self.tr('В окно не передана выделенная область.'))
        if self._view_selection:
            hint = self.tr('Предпросмотр, гистограмма и автонастройка используют только пиксели выделенной области.')
        elif self._selection_rect is not None:
            hint = self.tr('Гистограмма и автонастройка используют показанное изображение. Для проверки результата CV на выделенной области переключитесь на неё.')
        else:
            hint = self.tr('Гистограмма и автонастройка используют полное изображение.')
        self.scope_hint.setText(hint)

    def _pixel_hovered(self, pixel):
        if pixel is None:
            self.pixel_label.setText(self.tr('Наведите курсор на изображение для чтения пикселя.'))
            return
        x, y = pixel[:2]
        original = self._image[y, x].tolist()
        result = self._result_image[y, x].tolist() if hasattr(self, '_result_image') else original
        if self._view_selection:
            x, y = x + self._selection_rect[0], y + self._selection_rect[1]
        self.pixel_label.setText(self.tr('Пиксель ({x}, {y}) · исходник: {original} · результат: {result} · {channels}').format(
            x=x, y=y, original=original, result=result,
            channels=self.tr('BGR') if self._image.ndim == 3 else self.tr('серый')))

    def _render_statistics(self):
        if self._result_stats is None:
            self.stats_label.set_rows((self.tr('Исходник'), self.tr('Результат')), [], self.tr('Анализ вычисляется…'))
            return
        original, result = self._original_stats, self._result_stats

        def endpoints(stats):
            return f"{stats['clipped_black_fraction']:.1%} / {stats['clipped_white_fraction']:.1%}"

        def span(stats):
            channels = stats['channel_stats'].values()
            return f"{min(c['min'] for c in channels)}–{max(c['max'] for c in channels)}"

        rows = [(self.tr('Среднее'), f"{original['mean']:.1f}", f"{result['mean']:.1f}"),
                (self.tr('Диапазон'), span(original), span(result)),
                (self.tr('Медиана'), f"{original['median']:.1f}", f"{result['median']:.1f}"),
                (self.tr('P1–P99'), f"{original['p1']:.1f}–{original['p99']:.1f}", f"{result['p1']:.1f}–{result['p99']:.1f}"),
                (self.tr('0 / 255 (яркость)'), endpoints(original), endpoints(result))]
        for key in original['channel_stats']:
            name = {'gray': self.tr('Серый'), 'blue': self.tr('B'), 'green': self.tr('G'), 'red': self.tr('R')}[key]
            rows.append((self.tr('0 / 255 ({channel})').format(channel=name),
                         endpoints(original['channel_stats'][key]), endpoints(result['channel_stats'][key])))
        rows.append((self.tr('Разброс участков'), f"{original['tile_median_spread']:.1f}", f"{result['tile_median_spread']:.1f}"))
        self.stats_label.set_rows((self.tr('Исходник'), self.tr('Результат')), rows,
                                 self.tr('Разброс яркости участков зависит от содержимого.'))

    def _render_recommendation(self):
        if self._recommendation:
            if not self._recommendation['params']:
                issues = self._recommendation.get('issue_codes', ())
                if 'low_tonal_information' in issues or 'insufficient_pixels' in issues:
                    reason = self.tr('В исходнике недостаточно тоновых данных для автонастройки. Текущие параметры сохранены.')
                elif 'median_at_endpoint' in issues:
                    reason = self.tr('Медиана исходника слишком близка к границе диапазона для подбора гаммы. Текущие параметры сохранены.')
                else:
                    reason = self.tr('Диапазон исходника уже охватывает доступные тона. Текущие параметры сохранены.')
            elif self._recommendation['strategy'] == 'levels':
                reason = self.tr('Точки диапазона подобраны по 1-му и 99-му процентилям исходника; сдвиг каждой ограничен 32 уровнями. Тоновые параметры заменены; изменён только черновик.')
            else:
                reason = self.tr('Гамма исходника приближает медиану к 128 и ограничена диапазоном 0,65–1,5. Тоновые параметры заменены; изменён только черновик.')
            self.recommendation_label.setText(reason)
        else:
            self.recommendation_label.setText(self.tr('Автонастройка анализирует исходник и заменяет яркость, контраст, гамму и точки диапазона в черновике.'))

    def _render_status(self):
        sources = {'pending': self.tr('Предпросмотр вычисляется…'),
                   'ready': self.tr('Предпросмотр актуален. Применение перенесёт параметры операции в редактор.'),
                   'invalid': self.tr('Белая точка должна быть выше чёрной точки.'),
                   'failed': self.tr('Предпросмотр недоступен: {reason}'),
                   'stale': self.tr('Вход или параметры операции изменились. Откройте настройку заново. {reason}')}
        self.status_label.setText(sources[self._status_kind].format(reason=self._status_detail))

    def retranslate_ui(self):
        self.setWindowTitle(self.tr('Настройка освещения'))
        self._render_scope()
        for button, text in [(self.fullscreen_button, self.tr('Полный экран · F11')), (self.fit_button, self.tr('Вписать')),
                            (self.actual_button, self.tr('1:1')), (self.levels_button, self.tr('Автоуровни')),
                            (self.midtones_button, self.tr('Средние тона')), (self.undo_button, self.tr('Отменить')),
                            (self.redo_button, self.tr('Повторить')), (self.reset_button, self.tr('Сбросить'))]:
            button.setText(text)
            button.setAccessibleName(text)
        for index, text in enumerate([self.tr('Шторка: исходник слева'), self.tr('Результат'), self.tr('Исходник')]):
            self.mode_box.setItemText(index, text)
        actual_size_help = self.tr('Один пиксель изображения на одну логическую единицу Qt. При HiDPI это не один физический пиксель экрана.')
        self.actual_button.setToolTip(actual_size_help)
        self.actual_button.setAccessibleDescription(actual_size_help)
        self.mode_box.setAccessibleName(self.tr('Режим сравнения'))
        self.wipe_label.setText(self.tr('Положение шторки · исходник слева, результат справа'))
        self.wipe_slider.setAccessibleName(self.tr('Положение шторки'))
        self.analysis_group.setTitle(self.tr('Распределение яркости'))
        self.histogram.setAccessibleName(self.tr('Гистограмма исходника и результата'))
        self.histogram_legend.setText(self.tr('Серый график — исходник; акцентный — результат.'))
        self.clipping_box.setText(self.tr('Пиксели на границах диапазона'))
        self.clipping_legend.setText(self.tr('Синий: канал равен 0. Оранжевый: канал равен 255. Это не доказывает потерю деталей. Подсветка только для просмотра.'))
        self.controls_group.setTitle(self.tr('Ручная настройка'))
        for _key, (label, slider, spin, caption, help_text, _scale) in self._rows.items():
            label.setText(self.tr(caption))
            for control in (slider, spin):
                control.setAccessibleName(self.tr(caption))
                control.setToolTip(self.tr(help_text))
                control.setAccessibleDescription(self.tr(help_text))
        self.accept_button.setText(self.tr('Применить параметры'))
        self.cancel_button.setText(self.tr('Отмена'))
        self.image_view.setAccessibleName(self.tr('Сравнение освещения'))
        self._pixel_hovered(None)
        self._render_statistics()
        self._render_recommendation()
        self._render_status()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, 'status_label'):
            self.retranslate_ui()

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
            event.accept()
            return
        super().keyPressEvent(event)

    def accept(self):
        if not self._preview_valid or self._closed:
            return
        try:
            valid = self._validate_context is None or self._validate_context()
        except Exception as error:
            self._status_detail = str(error)
            valid = False
        if not valid:
            self._preview_valid = False
            self.accept_button.setEnabled(False)
            self._status_kind = 'stale'
            self._render_status()
            return
        self._accepted_params = deepcopy(self._draft)
        self._shutdown()
        super().accept()

    def reject(self):
        self._shutdown()
        super().reject()

    def closeEvent(self, event):
        self._shutdown()
        super().closeEvent(event)

    def _shutdown(self):
        if not self._closed:
            self._closed = True
            self.controller.shutdown()

    def get_params(self) -> dict:
        return deepcopy(self._accepted_params if self._accepted_params is not None else self._draft)
