from __future__ import annotations

from typing import Iterable, Mapping, Optional

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .operation_search import (
    descriptor_badge as _descriptor_badge,
    descriptor_category_label as _descriptor_category_label,
    matches_collection,
    operation_aliases,
    operation_keywords as _quick_add_keywords,
    operation_match_score as _quick_add_match_score,
)
from .text_formatting import plain_tooltip_html
from .control_presentation import control_title, control_category, control_text
from .models import GraphPortSpec


def _port_summary(port: GraphPortSpec) -> str:
    name = port.key if port.key == port.kind else f"{port.key} [{port.kind}]"
    return name + ("?" if port.optional else "") + (" ×N" if port.multi_input else "")


# Static extraction anchors for the Qt-free operation metadata.
_DISCOVERY_TRANSLATION_SOURCES = (
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Попросить модель общего назначения с поддержкой изображений описать область или сравнить снимки.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Текстовый ответ или выбор объектов из подключённых входов.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Для передачи изображений и масок выберите модель с поддержкой изображений и разрешите отправку.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Измерить локальный контраст светлой или зелёной дуги круглого индикатора интерфейса.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Признак активности, численный контраст по лучам и маска положительных отсчётов.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Только GUI Automation. Отсутствие дуги даёт неопределённое состояние: при сбросе цикла активный индикатор тоже может не иметь дуги.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Отобрать найденные объекты по классу, уверенности и площади рамки; упорядочить и ограничить список.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Записи выбранных объектов с исходными идентификаторами, рамками и метаданными.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Нужен список объектов с рамками. Площадь считается в пикселях входа; фильтр не изменяет маски и не создаёт идентификаторы треков.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Подготовить тон и контраст изображения с большим интерактивным просмотром в одиночной операции.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Изображение после воспроизводимой коррекции уровней, тона, локального контраста и деталей.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", '8-битные изображения; не восстанавливает утраченные детали. Полноэкранный редактор доступен для одиночной операции; в схеме используются числовые параметры.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Найти похожие участки по образцу изображения.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Рамки совпадений и маска.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Нужен образец; изменение вида или масштаба может снизить точность.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Найти область по локальным признакам эталона.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Рамки совпадений и показатели сопоставления.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Нужен эталон с достаточным числом различимых признаков.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Сравнить текущий кадр с изображением «до».'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Маска различий, контуры и рамки изменений.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Нужен снимок «до»; смещение может выглядеть как изменение. Выравнивание настраивается отдельно.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Совместить текущее изображение с эталоном.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Выровненное изображение и матрица преобразования.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Нужен эталон; выбранная модель преобразования может не описать сложную деформацию.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Выделить и подсчитать связные области маски или изображения.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Маска, контуры и число принятых областей.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Касания объектов и качество порога влияют на число областей.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Найти границы на изображении.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Контуры и показатели фильтрации.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Чувствителен к шуму и параметрам выделения границ.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Извлечь контуры из подготовленной маски или изображения.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Контуры.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Для изображения предварительно выполняется выделение границ; результат зависит от порогов.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Очистить или расширить области бинарной маски.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Изменённая маска.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Нужна входная маска; крупное ядро может удалить мелкие детали.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Выделить пиксели в заданном диапазоне HSV.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Маска и контуры выделенных областей.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Освещение и оттенки влияют на пороги; диапазон задаётся вручную.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Сгруппировать цвета и выделить выбранный кластер.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Маска выбранного кластера и контуры.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Цветовой кластер не обязательно совпадает с нужным объектом.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Распознать текст на изображении.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Текст и сведения распознавания.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Нужен настроенный OCR-движок; качество зависит от размера и чёткости текста.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Преобразовать изображение в оттенки серого.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Изображение в оттенках серого.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Цветовые различия будут потеряны.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Изменить общую яркость и контраст.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Скорректированное изображение.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Слишком сильная коррекция может потерять детали в светах или тенях.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Осветлить или затемнить полутона через гамма-коррекцию.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Изображение после гамма-коррекции.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Не восстанавливает детали, отсутствующие в исходном изображении.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Усилить локальный контраст.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Изображение с изменённым локальным контрастом.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Может усилить шум вместе с полезными деталями.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Сгладить изображение гауссовым размытием.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Размытое изображение.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Слишком сильное размытие скрывает мелкие границы.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Сгладить точечный шум медианным фильтром.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Сглаженное изображение.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Мелкие детали размером с ядро фильтра могут исчезнуть.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Изменить размер изображения.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Изображение нового размера.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Масштабирование не добавляет исходных деталей и меняет координаты.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Обрезать изображение или добавить поля.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Изображение с новыми границами.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Обрезанные пиксели недоступны следующим шагам; координаты меняются.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Повернуть изображение на заданный угол.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Повёрнутое изображение.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'После поворота края могут быть обрезаны или дополнены; координаты меняются.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Оценить наклон и выпрямить изображение.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Выпрямленное изображение.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Оценка наклона может ошибаться при слабых или неоднозначных границах.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Найти границы области по видимым текстовым якорям на каждом новом кадре.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Рамка области и, по выбору, распознанный текст внутри неё.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Нужен настроенный OCR-движок и однозначно распознаваемые надписи; отсутствие или повтор якоря не даёт область.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Построить именованные области по фактически обнаруженным границам и относительным правилам.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Именованные рамки, маска, выбранные кандидаты и диагностика отсутствующих или неоднозначных границ.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Нужны входные layout-элементы. Текстовые якоря только ограничивают выбор границ; координаты текста не заменяют границы.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Оценить глубину по изображению или открыть готовую численную карту.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Численные значения, маска валидности и цветное превью.'),
    QT_TRANSLATE_NOOP("CVOperationDiscovery", 'Относительная глубина не имеет масштаба в метрах. Нужна локальная модель или совмещённая карта.'),
)


_CATEGORY_ORDER = {
    "preprocess": 10,
    "segmentation": 20,
    "edges": 30,
    "color": 40,
    "shapes": 50,
    "text": 60,
    "ai": 70,
    "utility": 80,
    "graph": 90,
    "control": 100,
    "math": 900,
    "general": 1000,
}
# Specialised categories stay out of the unfiltered list; a search, the
# category filter, favourites or recents show them.
_COLLAPSED_CATEGORIES = frozenset({"math"})


class QuickAddNodeDialog(QDialog):
    def __init__(
        self,
        entries: Iterable[tuple[str, object]],
        *,
        title: str = "Быстро добавить узел",
        context_note: str = "",
        preferred_node_types: Iterable[str] = (),
        favorite_node_types: Iterable[str] = (),
        recent_node_types: Iterable[str] = (),
        blocked_reasons: Mapping[str, str] | None = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(str(title or self.tr("Быстро добавить узел")))
        self.setModal(True)
        self.resize(640, 660)
        self.setObjectName("CVMethodPicker")
        self._dialog_title = title
        self._blocked_reasons = dict(blocked_reasons or {})

        self._entries = list(entries or ())
        self._selected_node_type = ""
        self._context_note = str(context_note or "").strip()
        self._preferred_node_types = {
            str(item or "").strip()
            for item in (preferred_node_types or ())
            if str(item or "").strip()
        }
        self._favorite_node_types = {
            str(item or "").strip()
            for item in (favorite_node_types or ())
            if str(item or "").strip()
        }
        self._recent_node_types = [
            str(item or "").strip()
            for item in (recent_node_types or ())
            if str(item or "").strip()
        ]
        self._recent_rank = {value: index for index, value in enumerate(self._recent_node_types)}

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        if self._context_note:
            context_label = QLabel(self._context_note, self)
            context_label.setWordWrap(True)
            root.addWidget(context_label)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        root.addLayout(search_row)

        self.search_edit = QLineEdit(self)
        self.search_edit.setObjectName("CVMethodSearch")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName(self.tr("Поиск операций и узлов"))
        self.search_edit.setPlaceholderText(self.tr("Найдите операцию по задаче, названию или техническому ID"))
        self.search_edit.installEventFilter(self)
        search_row.addWidget(self.search_edit, 1)

        self.category_box = QComboBox(self)
        self.category_box.setObjectName("CVMethodCategory")
        self.category_box.setAccessibleName(self.tr("Категория"))
        self.category_box.addItem(self.tr("Все категории"), "")
        categories = {str(getattr(descriptor, "category", "general")): _descriptor_category_label(descriptor)
                      for _, descriptor in self._entries}
        for key in sorted(categories, key=lambda key: (_CATEGORY_ORDER.get(key, 1000), categories[key])):
            self.category_box.addItem(control_category(categories[key]), key)
        self.collection_box = QComboBox(self)
        self.collection_box.setObjectName("CVMethodCollection")
        self.collection_box.addItem(self.tr("Все операции"), "")
        self.collection_box.addItem(self.tr("Избранное"), "favorites")
        self.collection_box.addItem(self.tr("Недавние"), "recent")
        self.collection_box.addItem(self.tr("Рекомендуемые"), "preferred")
        filters_row = QHBoxLayout()
        filters_row.addWidget(self.category_box, 1)
        filters_row.addWidget(self.collection_box, 1)
        root.addLayout(filters_row)

        self.search_hint = QLabel(self)
        self.search_hint.setObjectName("CVMethodSearchHint")
        self.search_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.search_hint.setWordWrap(True)
        root.addWidget(self.search_hint)
        self._retranslate_discovery()

        tools_row = QHBoxLayout()
        tools_row.setSpacing(6)
        root.addLayout(tools_row)

        self.toggle_favorite_btn = QPushButton(self.tr("В избранное / из избранного"), self)
        self.toggle_favorite_btn.setEnabled(False)
        tools_row.addWidget(self.toggle_favorite_btn)
        tools_row.addStretch()

        self.result_label = QLabel(self)
        self.result_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        tools_row.addWidget(self.result_label)

        self.list_widget = QListWidget(self)
        self.list_widget.setObjectName("CVMethodResults")
        self.list_widget.setAccessibleName(self.tr("Операции и служебные узлы"))
        self.list_widget.setSpacing(3)
        self.list_widget.setStyleSheet("QListWidget::item { padding: 7px 10px; }")
        root.addWidget(self.list_widget, 1)

        self.empty_label = QLabel(self)
        self.empty_label.setObjectName("CVMethodEmptyState")
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.empty_label, 1)

        self.details_title = QLabel(self)
        self.details_title.setWordWrap(True)
        title_font = self.details_title.font()
        title_font.setBold(True)
        self.details_title.setFont(title_font)
        root.addWidget(self.details_title)
        self.details_label = QLabel(self)
        self.details_label.setObjectName("CVMethodDetails")
        self.details_label.setTextFormat(Qt.TextFormat.PlainText)
        self.details_label.setWordWrap(True)
        root.addWidget(self.details_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        root.addWidget(buttons)
        self.add_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.add_button.setObjectName("CVMethodAdd")
        self.add_button.setText(self.tr("Добавить"))
        self.cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button.setText(self.tr("Отмена"))

        self.search_edit.textChanged.connect(self._refilter)
        self.category_box.currentIndexChanged.connect(lambda *_: self._refilter(self.search_edit.text()))
        self.collection_box.currentIndexChanged.connect(lambda *_: self._refilter(self.search_edit.text()))
        self.list_widget.itemDoubleClicked.connect(lambda *_: self.accept())
        self.list_widget.itemActivated.connect(lambda *_: self.accept())
        self.list_widget.currentItemChanged.connect(lambda *_: self._update_result_label())
        self.toggle_favorite_btn.clicked.connect(self._toggle_current_favorite)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        self._refilter("")
        self.search_edit.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _entry_keywords(self, node_type: str, descriptor) -> str:
        return " ".join(_quick_add_keywords(node_type, descriptor))

    def _discovery_text(self, descriptor, field: str) -> str:
        discovery = getattr(descriptor, "discovery", None)
        source = str(getattr(discovery, field, "") or "")
        return QCoreApplication.translate("CVOperationDiscovery", source) if source else ""

    def _entry_sort_key(self, node_type: str, descriptor, *, score: int = 100) -> tuple:
        normalized_type = str(node_type or "").strip()
        category = str(getattr(descriptor, "category", "") or "general")
        return (
            int(score),
            0 if normalized_type in self._favorite_node_types else 1,
            0 if normalized_type in self._preferred_node_types else 1,
            self._recent_rank.get(normalized_type, 10_000),
            int(getattr(descriptor, "quick_add_rank", 1000) or 1000),
            _CATEGORY_ORDER.get(category, 1000),
            _descriptor_category_label(descriptor).lower(),
            str(getattr(descriptor, "title", "") or node_type).lower(),
        )

    def _refilter(self, text: str) -> None:
        query = str(text or "").strip().lower()
        selected_type = self.selected_node_type()
        self.list_widget.clear()
        visible_count = 0
        scored_entries = []
        for node_type, descriptor in self._entries:
            if not matches_collection(
                str(node_type), str(self.collection_box.currentData() or ""),
                favorites=self._favorite_node_types,
                recent=self._recent_rank,
                preferred=self._preferred_node_types,
            ):
                continue
            if self.category_box.currentData() and str(getattr(descriptor, "category", "general")) != self.category_box.currentData():
                continue
            if (not query and not self.category_box.currentData()
                    and str(getattr(descriptor, "category", "")) in _COLLAPSED_CATEGORIES
                    and str(node_type) not in self._favorite_node_types
                    and str(node_type) not in self._recent_rank
                    and str(node_type) not in self._preferred_node_types):
                continue
            score, reason = _quick_add_match_score(query, str(node_type or ""), descriptor)
            if query and score >= 999:
                continue
            scored_entries.append((score, reason, node_type, descriptor))

        sorted_entries = sorted(
            scored_entries,
            key=lambda item: self._entry_sort_key(str(item[2] or ""), item[3], score=item[0] if query else 100),
        )
        for score, reason, node_type, descriptor in sorted_entries:
            label = control_title(node_type, str(getattr(descriptor, "title", "") or node_type))
            subtitle = control_category(_descriptor_category_label(descriptor))
            badge = _descriptor_badge(descriptor)
            is_favorite = str(node_type or "") in self._favorite_node_types
            is_preferred = str(node_type or "") in self._preferred_node_types
            is_recent = str(node_type or "") in self._recent_rank
            prefix_parts = []
            if is_favorite:
                prefix_parts.append("★")
            if is_preferred:
                prefix_parts.append(self.tr("Рекомендуется"))
            elif is_recent:
                prefix_parts.append(self.tr("Недавно"))
            prefix = " ".join(prefix_parts)
            item_label = f"{label}\n{subtitle}"
            if prefix:
                item_label += f" · {prefix}"
            if badge:
                item_label += f" | {badge}"
            item = QListWidgetItem(item_label)
            item.setData(Qt.ItemDataRole.UserRole, str(node_type))
            tooltip_prefix = ""
            if is_favorite:
                tooltip_prefix += self.tr("Тип узла в избранном.\n")
            if is_preferred:
                tooltip_prefix += self.tr("Рекомендуемое исправление или следующий шаг.\n")
            elif is_recent:
                tooltip_prefix += self.tr("Недавно использовалось.\n")
            aliases = ", ".join(operation_aliases(str(node_type), descriptor)[:8])
            if query and reason:
                tooltip_prefix += self.tr("Match: {reason}\n").format(reason=reason)
            item.setToolTip(
                plain_tooltip_html(
                    tooltip_prefix
                    + self.tr("Категория: {category}\n").format(category=subtitle)
                    + self.tr("Step type: {node_type}\n").format(node_type=node_type)
                    + (self.tr("Badge: {badge}\n").format(badge=badge) if badge else "")
                    + (self.tr("Aliases: {aliases}\n").format(aliases=aliases) if aliases else "")
                    + (self.tr("Назначение: {value}\n").format(value=self._discovery_text(descriptor, "purpose"))
                       if self._discovery_text(descriptor, "purpose") else "")
                    + (self.tr("Ограничение: {value}\n").format(value=self._discovery_text(descriptor, "limitation"))
                       if self._discovery_text(descriptor, "limitation") else "")
                    + (
                        control_text(str(getattr(descriptor, "runtime_note", "") or "").strip())
                        or self.tr("Дополнительных runtime-подсказок нет.")
                    )
                )
            )
            self.list_widget.addItem(item)
            visible_count += 1
        if visible_count > 0:
            self.list_widget.setCurrentRow(0)
            for index in range(self.list_widget.count()):
                if self.list_widget.item(index).data(Qt.ItemDataRole.UserRole) == selected_type:
                    self.list_widget.setCurrentRow(index)
                    break
        self.list_widget.setVisible(visible_count > 0)
        self.empty_label.setVisible(visible_count == 0)
        self.empty_label.setText(self.tr("Ничего не найдено. Измените запрос, категорию или подборку операций."))
        self.result_label.setText(self.tr("Найдено: {count}").format(count=visible_count))
        self._update_result_label()

    def _update_result_label(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            self._selected_node_type = ""
            self.toggle_favorite_btn.setEnabled(False)
            self.toggle_favorite_btn.setText(self.tr("В избранное / из избранного"))
            self.add_button.setEnabled(False)
            self.details_title.clear()
            self.details_label.clear()
            return
        self._selected_node_type = str(item.data(Qt.ItemDataRole.UserRole) or "")
        is_favorite = self._selected_node_type in self._favorite_node_types
        self.toggle_favorite_btn.setEnabled(bool(self._selected_node_type))
        self.toggle_favorite_btn.setText(
            self.tr("Убрать из избранного") if is_favorite else self.tr("Добавить в избранное")
        )
        reason = self._blocked_reasons.get(self._selected_node_type, "")
        self.add_button.setEnabled(not bool(reason))
        self.add_button.setToolTip(reason)
        descriptor = next((descriptor for key, descriptor in self._entries if key == self._selected_node_type), None)
        self.details_title.setText(control_title(self._selected_node_type, str(getattr(descriptor, "title", self._selected_node_type))))
        inputs = ", ".join(_port_summary(port) for port in descriptor.inputs)
        outputs = ", ".join(_port_summary(port) for port in descriptor.outputs)
        lines = [self.tr("Технический ID: {value}").format(value=self._selected_node_type)]
        purpose = self._discovery_text(descriptor, "purpose")
        result = self._discovery_text(descriptor, "result")
        limitation = self._discovery_text(descriptor, "limitation")
        if purpose:
            lines.append(self.tr("Назначение: {value}").format(value=purpose))
        if result:
            lines.append(self.tr("Результат: {value}").format(value=result))
        if limitation:
            lines.append(self.tr("Ограничение: {value}").format(value=limitation))
        lines.extend([self.tr("Вход: {value}").format(value=inputs or self.tr("не требуется")),
                 self.tr("Выход: {value}").format(value=outputs or self.tr("конец цепочки"))])
        if any(port.optional for port in (*descriptor.inputs, *descriptor.outputs)):
            lines.append(self.tr("Знак ? отмечает необязательные порты. Условия зависят от настроек и связей."))
        if reason:
            lines.append(self.tr("Недоступно здесь: {reason}").format(reason=reason))
        elif getattr(descriptor, "runtime_note", ""):
            lines.append(control_text(str(descriptor.runtime_note)))
        self.details_label.setText("\n".join(lines))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "add_button"):
            if not self._dialog_title:
                self.setWindowTitle(self.tr("Быстро добавить узел"))
            self.search_edit.setPlaceholderText(self.tr("Найдите операцию по задаче, названию или техническому ID"))
            self.search_edit.setAccessibleName(self.tr("Поиск операций и узлов"))
            self.category_box.setAccessibleName(self.tr("Категория"))
            self.category_box.setItemText(0, self.tr("Все категории"))
            for index in range(1, self.category_box.count()):
                key = self.category_box.itemData(index)
                descriptor = next((entry for _, entry in self._entries if entry.category == key), None)
                if descriptor is not None:
                    self.category_box.setItemText(index, control_category(_descriptor_category_label(descriptor)))
            self._retranslate_discovery()
            self.list_widget.setAccessibleName(self.tr("Операции и служебные узлы"))
            self.add_button.setText(self.tr("Добавить"))
            self.cancel_button.setText(self.tr("Отмена"))
            self._refilter(self.search_edit.text())

    def _retranslate_discovery(self) -> None:
        self.collection_box.setAccessibleName(self.tr("Подборка операций"))
        for index, label in enumerate((
            self.tr("Все операции"), self.tr("Избранное"),
            self.tr("Недавние"), self.tr("Рекомендуемые"),
        )):
            self.collection_box.setItemText(index, label)
        self.search_hint.setText(self.tr(
            "Ищите по задаче или названию. Фильтры можно сочетать: in:image out:mask, type:canny, category:text. "
            "Математика изображения (градиенты, текстура, статистика) появляется при поиске или выборе категории."
        ))
        self.search_edit.setToolTip(self.tr(
            "in: и out: проверяют объявленные типы портов, включая необязательные. "
            "Совпадение не гарантирует совместимость соединения, наличие результата или готовность среды выполнения."
        ))

    def _toggle_current_favorite(self) -> None:
        self._update_result_label()
        node_type = str(self._selected_node_type or "").strip()
        if not node_type:
            return
        if node_type in self._favorite_node_types:
            self._favorite_node_types.remove(node_type)
        else:
            self._favorite_node_types.add(node_type)
        self._refilter(self.search_edit.text())
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            if item is not None and str(item.data(Qt.ItemDataRole.UserRole) or "") == node_type:
                self.list_widget.setCurrentRow(index)
                break

    def selected_node_type(self) -> str:
        return str(self._selected_node_type or "")

    def favorite_node_types(self) -> list[str]:
        return sorted(self._favorite_node_types)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.search_edit and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                count = self.list_widget.count()
                if count:
                    row = self.list_widget.currentRow()
                    if row < 0:
                        row = 0
                    next_row = min(row + 1, count - 1) if key == Qt.Key.Key_Down else max(row - 1, 0)
                    self.list_widget.setCurrentRow(next_row)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.accept()
                return True
            if key == Qt.Key.Key_Backspace and bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                self.search_edit.clear()
                return True
            if key == Qt.Key.Key_F and bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                self._toggle_current_favorite()
                return True
            if str(event.text() or "") == "*":
                self._toggle_current_favorite()
                return True
        return super().eventFilter(obj, event)

    def accept(self) -> None:
        self._update_result_label()
        if not self._selected_node_type or self._selected_node_type in self._blocked_reasons:
            return
        super().accept()
