"""Grouped trainable-model selector backed by the qualified model catalog."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt, Signal, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from training_experiments.model_catalog import (
    TRAINING_MODEL_GROUPS,
    ULTRALYTICS_BACKEND_REF,
    TrainingModelDefinition,
    TrainingModelGroupDefinition,
    recommended_model_for_task,
    training_backend_for_model,
    training_model_definition,
    training_model_group,
    training_models_for_task,
)
from training_experiments.training_model_assets import training_model_asset
from training_experiments.training_mode_policy import (
    TrainingModelExposure,
    default_training_model_for_mode,
    training_mode_policy,
)

from .help import LearningHelpButton, LearningHelpContent

_FAVORITES_SETTING = "learning.training.additional_models"
TRAINING_MODEL_RECOMMENDED_ROLE = int(Qt.ItemDataRole.UserRole) + 1

# Finite extraction map for Qt-free catalog display fields; the catalog owns values.
_CATALOG_DISPLAY_SOURCES = (
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Anchor-free детектор без заранее заданного набора anchor-box.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Transformer-детектор повышенной точности с фиксированным набором object queries.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'YOLO11 повышенной точности для GPU и более сложных сцен.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'В реальном времени'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Качественный однопроходный детектор с focal loss и ResNet-50 FPN V2.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Классификатор повышенной точности с эффективным обучением на GPU.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Компактная real-time instance-сегментация для быстрых итераций.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Компактные и быстрые'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Компактный vision transformer с оконным вниманием и сильными официальными весами.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Компактный детектор объектов с входом 320 пикселей.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Компактный классификатор с хорошим соотношением скорости и качества.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Лёгкий современный классификатор и быстрый старт для дообучения.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Очень лёгкий однопроходный детектор для CPU и ограниченных устройств.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Повышенная точность'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Проверенная глубокая базовая архитектура с весами ImageNet V2.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Простой и хорошо изученный компактный baseline.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Самый компактный YOLO11 для быстрых итераций и real-time инференса.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Сбалансированная YOLO11 instance-сегментация с более точными масками.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Сбалансированный YOLO11 с более высокой точностью при умеренной стоимости.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Современный универсальный классификатор с сильными официальными весами.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Точный двухстадийный детектор на ResNet-50 FPN V2.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Улучшенная конфигурация Mask R-CNN для более точных масок.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Универсальная instance-сегментация объектов с масками и рамками.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Универсальные'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Модели для быстрых итераций, CPU и ограниченной видеопамяти.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Обучаются и запускаются быстрее, но могут хуже различать мелкие или похожие объекты.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Основной выбор для большинства задач без заранее известного узкого ограничения.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Требуют больше ресурсов, чем компактные модели, зато обычно дают более устойчивое качество.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Более тяжёлые модели для задач, где качество важнее времени обучения и размера.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Желательна CUDA; обучение, проверка и последующий запуск занимают больше памяти и времени.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Модели YOLO для быстрого обнаружения объектов или выделения их масок в реальном времени.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Быстрее тяжёлых двухстадийных моделей, но требуют отдельной оценки мелких и сильно перекрывающихся объектов.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Первый запуск, CPU, небольшие датасеты и частые эксперименты.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Может уступать более крупным моделям на мелких деталях и похожих классах.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Обычная классификация, когда MobileNet уже недостаточно точен.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Медленнее MobileNetV3; выигрыш зависит от объёма и качества разметки.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Качественное дообучение на GPU без перехода к очень крупным моделям.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Существенно тяжелее компактных моделей и менее удобен для CPU-инференса.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Финальные качественные варианты классификации при достаточной видеопамяти.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Официальные веса рассчитаны на крупный вход; обучение и инференс дороже.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Сравнимый отраслевой baseline и проекты, где важна узнаваемая архитектура.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Обычно тяжелее новых моделей с сопоставимым качеством.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Диагностика pipeline, воспроизводимые сравнения и очень малые задачи.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Качество часто ниже MobileNetV3 и EfficientNet при близкой стоимости.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Задачи, где полезна transformer-архитектура и доступно обучение на GPU.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Тяжелее компактных CNN и не гарантирует выигрыш относительно ConvNeXt на конкретном датасете.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Быстрые эксперименты, крупные объекты и ограниченные ресурсы.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Мелкие объекты и сложные сцены распознаёт хуже тяжёлого ResNet-50 V2.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Финальное обнаружение мелких и перекрывающихся объектов на GPU.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Большие веса, медленное обучение и высокая стоимость инференса.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Минимальный размер модели и быстрый инференс при крупных хорошо различимых объектах.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Референсная точность ниже более тяжёлых детекторов, особенно на мелких объектах.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Баланс качества и простой TorchVision-поставки без отдельного backend.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Тяжелее real-time моделей и требует больше памяти, чем мобильные варианты.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Сцены с разнообразными формами и как независимый одностадийный baseline.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Тяжёлый ResNet-50 backbone; практическое преимущество нужно подтверждать на своих данных.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Первое дообучение однопроходного детектора и устройства с ограниченными ресурсами.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Ниже запас точности на мелких и перекрывающихся объектах, чем у более крупных вариантов.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Основной real-time детектор, когда YOLO11n уже недостаточно точен.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Требует больше памяти и времени обучения, особенно на CPU.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Финальное дообучение real-time детектора при достаточной видеопамяти.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Существенно тяжелее YOLO11n/s и не предназначен для обычного CPU-обучения.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'GPU-обучение и сложные сцены, где качество важнее размера и задержки.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Очень тяжёлый для CPU; использует отдельную от YOLO схему preprocessing и postprocessing.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Основной проверенный вариант сегментации общего назначения.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Требовательна к памяти и заметно медленнее классификаторов.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Финальная сегментация сложных контуров при доступной CUDA.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Самая тяжёлая модель текущего каталога; CPU подходит лишь для проверки.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Первое дообучение масок YOLO и последующий быстрый инференс.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Полигонная обучающая материализация приближает сложные растровые маски.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Основной real-time сегментатор при доступной GPU.'),
    QT_TRANSLATE_NOOP("TrainingModelSelector", 'Требует больше памяти и всё ещё обучается на полигонном представлении масок.'),
)


def _catalog_text(source: str) -> str:
    return QCoreApplication.translate("TrainingModelSelector", source)


def _model_help_content(model: TrainingModelDefinition) -> LearningHelpContent:
    asset = training_model_asset(model.task_ref, model.architecture)
    backend = training_backend_for_model(model.task_ref, model.architecture)
    size_mb = asset.size_bytes / (1024 * 1024)
    license_summary = QCoreApplication.translate(
        "TrainingModelSelector",
        "Лицензия ML-бэкенда в текущей редакции: {license}.",
    ).format(license=backend.backend_license)
    if backend.backend_ref == ULTRALYTICS_BACKEND_REF:
        note = QCoreApplication.translate(
            "TrainingModelSelector",
            "Модели Ultralytics включены в публичную AGPL-3.0 редакцию Screph; отдельное лицензионное подтверждение перед обучением не требуется.",
        )
    else:
        note = QCoreApplication.translate(
            "TrainingModelSelector",
            "Screph дообучает модель на вашем датасете и принимает только точный официальный файл весов с проверенным SHA-256.",
        )
    return LearningHelpContent(
        model.display_name,
        _catalog_text(model.summary),
        (
            QCoreApplication.translate(
                "LearningMessages",
                "Лучше всего подходит: {best_for}",
            ).format(best_for=_catalog_text(model.best_for)),
            QCoreApplication.translate(
                "LearningMessages",
                "Справочный результат официальных весов: {reference_metric}.",
            ).format(reference_metric=model.reference_metric),
            QCoreApplication.translate(
                "LearningMessages",
                "Предобучение: {training_dataset}; официальный файл {size_mb:.1f} МБ.",
            ).format(training_dataset=asset.training_dataset, size_mb=size_mb),
            QCoreApplication.translate(
                "LearningMessages",
                "Компромисс: {limitation}",
            ).format(limitation=_catalog_text(model.limitation)),
            license_summary,
        ),
        note,
    )


def _group_help_content(group: TrainingModelGroupDefinition) -> LearningHelpContent:
    return LearningHelpContent(
        _catalog_text(group.display_name),
        _catalog_text(group.summary),
        (
            _catalog_text(group.tradeoff),
            QCoreApplication.translate(
                "LearningMessages",
                "Группа не меняет задачу: классификация, детекция и сегментация показывают "
                "свой набор моделей.",
            ),
            QCoreApplication.translate(
                "TrainingModelSelector",
                "Набор параметров обучения задаёт часть конфигурации отдельно и не подменяет выбранную модель.",
            ),
        ),
        QCoreApplication.translate(
            "LearningMessages",
            "Если ограничений нет, начните с модели, отмеченной как рекомендуемая.",
        ),
    )


class TrainingModelCatalogDialog(QDialog):
    model_selected = Signal(str)
    model_added = Signal(str)

    def __init__(self, *, task_ref: str, favorites: set[str], program_mode=None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("learningTrainingModelCatalogDialog")
        self.setWindowTitle(
            QCoreApplication.translate(
                "TrainingModelCatalogDialog", "Расширенный каталог моделей"
            )
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._task_ref = str(task_ref)
        self._program_mode = program_mode
        self._favorites = set(favorites)
        from .ui_translations import UiTranslations
        self._ui_translations = UiTranslations(self, "TrainingModelCatalogDialog")
        self._unavailable_reason = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(9)

        introduction = QLabel(
            QCoreApplication.translate(
                "TrainingModelCatalogDialog",
                "Здесь показаны модели текущей задачи, доступные в выбранном режиме программы. Screph знает их точную архитектуру, официальный источник весов и способ выпуска. Произвольные .pt/.pth сюда не импортируются.",
            ),
            self,
        )
        introduction.setWordWrap(True)
        self._ui_translations.bind(introduction, "text", "Здесь показаны модели текущей задачи, доступные в выбранном режиме программы. Screph знает их точную архитектуру, официальный источник весов и способ выпуска. Произвольные .pt/.pth сюда не импортируются.")
        layout.addWidget(introduction)

        self.availability_label = QLabel(self)
        self.availability_label.setObjectName("learningTrainingModelCatalogAvailability")
        self.availability_label.setWordWrap(True)
        layout.addWidget(self.availability_label)

        self.search_edit = QLineEdit(self)
        self.search_edit.setObjectName("learningTrainingModelCatalogSearch")
        self.search_edit.setPlaceholderText(
            QCoreApplication.translate(
                "TrainingModelCatalogDialog",
                "Найти по названию, назначению или архитектуре…",
            )
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self.search_edit)
        self.setFocusProxy(self.search_edit)

        self.tree = QTreeWidget(self)
        self.tree.setObjectName("learningTrainingModelCatalogTree")
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(
            (
                QCoreApplication.translate(
                    "TrainingModelCatalogDialog", "Специализация и модель"
                ),
                "?",
            )
        )
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.tree.header().resizeSection(1, 36)
        self.tree.currentItemChanged.connect(self._update_selection)
        self.tree.itemDoubleClicked.connect(self._choose_current)
        layout.addWidget(self.tree, 1)

        self.details_label = QLabel(self)
        self.details_label.setObjectName("learningTrainingModelCatalogDetails")
        self.details_label.setWordWrap(True)
        self.details_label.setMinimumHeight(self.fontMetrics().height() * 3)
        layout.addWidget(self.details_label)

        actions = QHBoxLayout()
        self.add_button = QPushButton(
            QCoreApplication.translate(
                "TrainingModelCatalogDialog", "Добавить в основной выбор"
            ),
            self,
        )
        self.add_button.setObjectName("learningTrainingModelCatalogAddButton")
        self.add_button.clicked.connect(self._add_current)
        actions.addWidget(self.add_button)
        self.select_button = QPushButton(
            QCoreApplication.translate("TrainingModelCatalogDialog", "Выбрать модель"),
            self,
        )
        self.select_button.setObjectName("learningTrainingModelCatalogSelectButton")
        self.select_button.clicked.connect(self._choose_current)
        actions.addWidget(self.select_button)
        actions.addStretch(1)
        close_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        close_buttons.rejected.connect(self.reject)
        actions.addWidget(close_buttons)
        layout.addLayout(actions)

        self._ui_translations.retranslated.connect(self._retranslate_catalog)
        self._populate()
        self.resize(max(680, self.sizeHint().width()), 520)

    def focus_search(self) -> None:
        self.search_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        self.search_edit.selectAll()

    def _populate(self) -> None:
        self.tree.clear()
        self._unavailable_reason = ""
        models = training_models_for_task(self._task_ref)
        default_architecture = None
        if self._program_mode is not None:
            try:
                task = training_mode_policy(self._program_mode).task_policy(self._task_ref)
                self._unavailable_reason = task.reason_code
                default_architecture = task.default_model_architecture
                models = tuple(model for model in models if task.model_policy(model.architecture).exposure is not TrainingModelExposure.UNAVAILABLE)
            except ValueError:
                models = ()
                self._unavailable_reason = "program_mode_unresolved"
        for group in TRAINING_MODEL_GROUPS:
            group_models = tuple(
                model for model in models if model.group_id == group.group_id
            )
            if not group_models:
                continue
            group_item = QTreeWidgetItem((_catalog_text(group.display_name), ""))
            group_item.setData(0, Qt.ItemDataRole.UserRole, ("group", group.group_id))
            self.tree.addTopLevelItem(group_item)
            group_help = LearningHelpButton(
                None,
                object_name=f"learningTrainingGroupHelp_{group.group_id}",
                tooltip=QCoreApplication.translate(
                    "LearningMessages",
                    "О группе «{display_name}»",
                ).format(display_name=_catalog_text(group.display_name)),
                content_provider=lambda value=group: (
                    f"model_group_{value.group_id}",
                    _group_help_content(value),
                ),
                parent=self.tree,
            )
            self.tree.setItemWidget(group_item, 1, group_help)
            for model in group_models:
                recommended = (model.architecture == default_architecture
                               if self._program_mode is not None else model.recommended)
                model_item = QTreeWidgetItem(
                    (self._model_item_text(model, recommended=recommended), "")
                )
                model_item.setData(0, TRAINING_MODEL_RECOMMENDED_ROLE, recommended)
                model_item.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    ("model", model.architecture),
                )
                group_item.addChild(model_item)
                model_help = LearningHelpButton(
                    None,
                    object_name=f"learningTrainingModelHelp_{model.architecture}",
                    tooltip=QCoreApplication.translate(
                        "LearningMessages",
                        "О модели {display_name}",
                    ).format(display_name=model.display_name),
                    content_provider=lambda value=model: (
                        f"training_model_{value.architecture}",
                        _model_help_content(value),
                    ),
                    parent=self.tree,
                )
                self.tree.setItemWidget(model_item, 1, model_help)
            group_item.setExpanded(True)
        self._apply_filter(self.search_edit.text())
        self._refresh_availability()
        self._update_selection()

    def _model_item_text(self, model: TrainingModelDefinition, *, recommended: bool) -> str:
        suffix = QCoreApplication.translate("TrainingModelCatalogDialog", " · рекомендуется") if recommended else ""
        if self._is_additional_model(model) and model.architecture not in self._favorites:
            suffix += QCoreApplication.translate("TrainingModelCatalogDialog", " · расширенный каталог")
        summary = _catalog_text(model.summary)
        return f"{model.display_name}{suffix}\n{summary}"

    def _is_additional_model(self, model: TrainingModelDefinition) -> bool:
        if self._program_mode is None:
            return model.extended
        return training_mode_policy(self._program_mode).task_policy(self._task_ref).model_policy(model.architecture).exposure is TrainingModelExposure.CATALOG

    def _retranslate_catalog(self) -> None:
        # Update text in place: language changes must retain the user's row and filter.
        for index in range(self.tree.topLevelItemCount()):
            group_item = self.tree.topLevelItem(index)
            group = training_model_group(str(group_item.data(0, Qt.ItemDataRole.UserRole)[1]))
            group_item.setText(0, _catalog_text(group.display_name))
            group_hint = QCoreApplication.translate(
                "LearningMessages", "О группе «{display_name}»"
            ).format(display_name=group_item.text(0))
            self._update_help_hint(group_item, group_hint)
            for child_index in range(group_item.childCount()):
                item = group_item.child(child_index)
                model = training_model_definition(self._task_ref, str(item.data(0, Qt.ItemDataRole.UserRole)[1]))
                item.setText(0, self._model_item_text(model, recommended=bool(item.data(0, TRAINING_MODEL_RECOMMENDED_ROLE))))
                model_hint = QCoreApplication.translate(
                    "LearningMessages", "О модели {display_name}"
                ).format(display_name=model.display_name)
                self._update_help_hint(item, model_hint)
        self._apply_filter(self.search_edit.text())
        self._refresh_availability()

    def _update_help_hint(self, item: QTreeWidgetItem, hint: str) -> None:
        button = self.tree.itemWidget(item, 1)
        button.setToolTip(hint)
        button.setAccessibleName(hint)
        button.setAccessibleDescription(hint)

    def _refresh_availability(self) -> None:
        reason = self._unavailable_reason
        if reason == "mission_classification_contract_missing":
            text = QCoreApplication.translate(
                "TrainingModelCatalogDialog",
                "Классификация недоступна в режиме БПЛА: контракт классификации для миссий ещё не определён. Выбранная модель сохранена. Для классификации вернитесь в General (универсальный режим) в настройках программы; для работы в режиме БПЛА выберите датасет детекции или сегментации в списке датасетов Learning.",
            )
        elif reason == "program_mode_deferred":
            text = QCoreApplication.translate(
                "TrainingModelCatalogDialog",
                "Обучение недоступно в режиме наземной робототехники: профиль ещё не реализован. Выбранная модель сохранена. Вернитесь в General (универсальный режим) в настройках программы.",
            )
        elif reason:
            text = QCoreApplication.translate(
                "TrainingModelCatalogDialog",
                "Каталог недоступен для текущей задачи и режима: {reason}. Выбранная модель сохранена. Выберите доступный режим в настройках программы или другой датасет в Learning.",
            ).format(reason=reason)
        else:
            text = ""
        self.availability_label.setText(text)
        self.availability_label.setProperty("reasonCode", reason)
        self.availability_label.setVisible(bool(text))
        self.search_edit.setEnabled(not bool(reason))
        self._update_selection()

    def _current_model(self) -> TrainingModelDefinition | None:
        item = self.tree.currentItem()
        if item is None:
            return None
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(payload, tuple) or payload[0] != "model":
            return None
        return training_model_definition(self._task_ref, str(payload[1]))

    def _apply_filter(self, text: str) -> None:
        query = " ".join(str(text).casefold().split())
        for group_index in range(self.tree.topLevelItemCount()):
            group_item = self.tree.topLevelItem(group_index)
            group = training_model_group(
                str(group_item.data(0, Qt.ItemDataRole.UserRole)[1])
            )
            group_match = query in (
                f"{_catalog_text(group.display_name)} {_catalog_text(group.summary)} {_catalog_text(group.tradeoff)}".casefold()
            )
            visible_children = 0
            for child_index in range(group_item.childCount()):
                child = group_item.child(child_index)
                architecture = str(child.data(0, Qt.ItemDataRole.UserRole)[1])
                model = training_model_definition(self._task_ref, architecture)
                haystack = " ".join(
                    (
                        model.display_name,
                        model.architecture,
                        _catalog_text(model.summary),
                        _catalog_text(model.best_for),
                        _catalog_text(model.limitation),
                        model.reference_metric,
                    )
                ).casefold()
                visible = not query or group_match or query in haystack
                child.setHidden(not visible)
                visible_children += int(visible)
            group_item.setHidden(
                bool(query) and not group_match and not visible_children
            )

    def _update_selection(self, *_args) -> None:
        model = self._current_model()
        enabled = model is not None
        self.select_button.setEnabled(enabled)
        can_add = bool(
            model is not None
            and self._is_additional_model(model)
            and model.architecture not in self._favorites
        )
        self.add_button.setEnabled(can_add)
        self.add_button.setText(
            QCoreApplication.translate("TrainingModelCatalogDialog", "Добавить в основной выбор")
            if can_add
            else QCoreApplication.translate("TrainingModelCatalogDialog", "Уже в основном выборе")
        )
        if model is None:
            if self._unavailable_reason:
                self.details_label.clear()
                return
            self.details_label.setText(
                QCoreApplication.translate(
                    "TrainingModelCatalogDialog",
                    "Выберите модель, чтобы увидеть её назначение и ограничения.",
                )
            )
            return
        self.details_label.setText(
            f"<b>{model.display_name}</b> · {model.provider}<br>"
            f"{_catalog_text(model.best_for)}<br>{model.reference_metric}<br>"
            f"<i>{_catalog_text(model.limitation)}</i>"
        )

    def _add_current(self) -> None:
        model = self._current_model()
        if model is None:
            return
        self._favorites.add(model.architecture)
        self.model_added.emit(model.architecture)
        self._populate()

    def _choose_current(self, *_args) -> None:
        model = self._current_model()
        if model is None:
            return
        if self._is_additional_model(model) and model.architecture not in self._favorites:
            self._favorites.add(model.architecture)
            self.model_added.emit(model.architecture)
        else:
            self.model_selected.emit(model.architecture)
        self.accept()


class TrainingModelSelector(QGroupBox):
    architecture_changed = Signal(str)

    def __init__(self, *, settings_manager=None, parent=None) -> None:
        super().__init__(
            QCoreApplication.translate("TrainingModelSelector", "Обучаемая модель"),
            parent,
        )
        from .ui_translations import UiTranslations
        self._ui_translations = UiTranslations(self, 'TrainingModelSelector')
        self._ui_translations.bind(self, "title", "Обучаемая модель")
        self.setObjectName("learningTrainingModelSelector")
        self._settings_manager = settings_manager
        self._program_mode: str | None = None
        self._task_ref = ""
        self._last_emitted_selection: tuple[str, str] = ("", "")
        self._favorites = self._load_favorites()
        self._catalog_dialog: TrainingModelCatalogDialog | None = None

        layout = QGridLayout(self)
        layout.setColumnStretch(1, 1)

        self.group_label = QLabel(QCoreApplication.translate("TrainingModelSelector", "Специализация:"), self)
        self._ui_translations.bind(self.group_label, "text", "Специализация:")
        layout.addWidget(self.group_label, 0, 0)
        self.group_combo = QComboBox(self)
        self.group_combo.setObjectName("learningTrainingModelGroupCombo")
        self.group_combo.currentIndexChanged.connect(self._on_group_changed)
        layout.addWidget(self.group_combo, 0, 1)
        self.group_help_button = LearningHelpButton(
            None,
            object_name="learningTrainingModelGroupHelpButton",
            tooltip=QCoreApplication.translate(
                "TrainingModelSelector", "О выбранной специализации"
            ),
            content_provider=self._current_group_help,
            parent=self,
        )
        self._ui_translations.bind(self.group_help_button, 'toolTip', 'О выбранной специализации')
        layout.addWidget(self.group_help_button, 0, 2)

        self.model_label = QLabel(QCoreApplication.translate("TrainingModelSelector", "Модель:"), self)
        self._ui_translations.bind(self.model_label, "text", "Модель:")
        layout.addWidget(self.model_label, 1, 0)
        self.model_combo = QComboBox(self)
        self.model_combo.setObjectName("learningTrainingArchitectureCombo")
        self.model_combo.setAccessibleName(
            QCoreApplication.translate(
                "TrainingModelSelector", "Архитектура обучаемой модели"
            )
        )
        self._ui_translations.bind(self.model_combo, 'accessibleName', 'Архитектура обучаемой модели')
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        layout.addWidget(self.model_combo, 1, 1)
        self.model_help_button = LearningHelpButton(
            None,
            object_name="learningTrainingModelHelpButton",
            tooltip=QCoreApplication.translate(
                "TrainingModelSelector", "О выбранной модели"
            ),
            content_provider=self._current_model_help,
            parent=self,
        )
        self._ui_translations.bind(self.model_help_button, 'toolTip', 'О выбранной модели')
        layout.addWidget(self.model_help_button, 1, 2)

        self.summary_label = QLabel(self)
        self.summary_label.setObjectName("learningTrainingModelSummary")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label, 2, 0, 1, 3)

        action_row = QHBoxLayout()
        self.catalog_button = QPushButton(
            QCoreApplication.translate("TrainingModelSelector", "Расширенный каталог…"),
            self,
        )
        self._ui_translations.bind(self.catalog_button, 'text', 'Расширенный каталог…')
        self.catalog_button.setObjectName("learningTrainingModelCatalogButton")
        self.catalog_button.clicked.connect(self.open_catalog)
        action_row.addWidget(self.catalog_button)
        self.add_model_button = QPushButton(
            QCoreApplication.translate("TrainingModelSelector", "Добавить модель…"),
            self,
        )
        self._ui_translations.bind(self.add_model_button, 'text', 'Добавить модель…')
        self.add_model_button.setObjectName("learningTrainingAddModelButton")
        self.add_model_button.clicked.connect(self.open_add_model)
        action_row.addWidget(self.add_model_button)
        action_row.addStretch(1)
        layout.addLayout(action_row, 3, 0, 1, 3)
        self._ui_translations.retranslated.connect(self._retranslate_catalog_projection)

    @property
    def task_ref(self) -> str:
        return self._task_ref

    @property
    def architecture(self) -> str:
        return str(self.model_combo.currentData() or "")

    def set_task(self, task_ref: str) -> None:
        normalized = str(task_ref)
        if not normalized:
            self._task_ref = ""
            self.group_combo.clear()
            self.model_combo.clear()
            self.summary_label.clear()
            self.setEnabled(False)
            return
        self.setEnabled(True)
        previous = self.architecture if self._task_ref == normalized else ""
        self._task_ref = normalized
        default = recommended_model_for_task(normalized)
        if self._program_mode:
            try:
                default = default_training_model_for_mode(self._program_mode, normalized)
            except ValueError:
                pass
        target = previous or default.architecture
        self._populate_groups(target_architecture=target)

    def set_program_mode(self, mode: str) -> None:
        self._program_mode = mode
        if self._catalog_dialog is not None:
            self._catalog_dialog.close()
            self._catalog_dialog = None
        if self._task_ref:
            self._populate_groups(target_architecture=self.architecture)

    def select_architecture(self, architecture: str) -> None:
        model = training_model_definition(self._task_ref, architecture)
        catalog_model = bool(self._program_mode and training_mode_policy(self._program_mode).task_policy(self._task_ref).model_policy(architecture).exposure is TrainingModelExposure.CATALOG)
        if (model.extended or catalog_model) and architecture not in self._favorites:
            self.add_model(architecture)
        group_index = self.group_combo.findData(model.group_id)
        if group_index < 0:
            raise ValueError(f"Model group is unavailable: {model.group_id}")
        self.group_combo.blockSignals(True)
        self.group_combo.setCurrentIndex(group_index)
        self.group_combo.blockSignals(False)
        self._populate_models(target_architecture=model.architecture)

    def add_model(self, architecture: str) -> None:
        model = training_model_definition(self._task_ref, architecture)
        catalog_model = bool(self._program_mode and training_mode_policy(self._program_mode).task_policy(self._task_ref).model_policy(architecture).exposure is TrainingModelExposure.CATALOG)
        if not model.extended and not catalog_model:
            return
        self._favorites.add(model.architecture)
        self._save_favorites()
        self._populate_groups(target_architecture=model.architecture)

    def open_catalog(self) -> None:
        self._show_catalog(focus_search=False)

    def open_add_model(self) -> None:
        self._show_catalog(focus_search=True)

    def _show_catalog(self, *, focus_search: bool) -> None:
        dialog = self._catalog_dialog
        if dialog is None:
            dialog = TrainingModelCatalogDialog(
                task_ref=self._task_ref,
                favorites=self._favorites,
                program_mode=self._program_mode,
                parent=self.window(),
            )
            self._catalog_dialog = dialog
            dialog.model_added.connect(self.add_model)
            dialog.model_selected.connect(self.select_architecture)
            dialog.destroyed.connect(self._forget_catalog)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if focus_search:
            dialog.focus_search()

    def _forget_catalog(self) -> None:
        self._catalog_dialog = None

    def _load_favorites(self) -> set[str]:
        if self._settings_manager is None:
            return set()
        stored = self._settings_manager.get_setting(
            _FAVORITES_SETTING,
            [],
            expected_type=list,
        )
        return {str(value) for value in stored if isinstance(value, str)}

    def _save_favorites(self) -> None:
        if self._settings_manager is None:
            return
        self._settings_manager.set_setting(
            _FAVORITES_SETTING,
            sorted(self._favorites),
        )

    def _visible_models(self) -> tuple[TrainingModelDefinition, ...]:
        if self._program_mode is not None:
            try:
                task = training_mode_policy(self._program_mode).task_policy(self._task_ref)
            except ValueError:
                return tuple(model for model in training_models_for_task(self._task_ref) if model.architecture == self.architecture)
            return tuple(
                model for model in training_models_for_task(self._task_ref)
                if model.architecture == self.architecture
                or task.model_policy(model.architecture).exposure is TrainingModelExposure.FEATURED
                or (task.model_policy(model.architecture).exposure is TrainingModelExposure.CATALOG and model.architecture in self._favorites)
            )
        return tuple(
            model
            for model in training_models_for_task(self._task_ref)
            if not model.extended or model.architecture in self._favorites
        )

    def _populate_groups(self, *, target_architecture: str) -> None:
        models = self._visible_models()
        target = training_model_definition(self._task_ref, target_architecture)
        self.group_combo.blockSignals(True)
        self.group_combo.clear()
        for group in TRAINING_MODEL_GROUPS:
            if any(model.group_id == group.group_id for model in models):
                self.group_combo.addItem(_catalog_text(group.display_name), group.group_id)
        self.group_combo.setCurrentIndex(
            max(0, self.group_combo.findData(target.group_id))
        )
        self.group_combo.blockSignals(False)
        self._populate_models(target_architecture=target.architecture)

    def _populate_models(self, *, target_architecture: str = "") -> None:
        group_id = str(self.group_combo.currentData() or "")
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for model in self._visible_models():
            if model.group_id != group_id:
                continue
            label = model.display_name
            recommended = model.recommended
            if self._program_mode:
                recommended = training_mode_policy(self._program_mode).task_policy(self._task_ref).default_model_architecture == model.architecture
            if recommended:
                label += QCoreApplication.translate(
                    "TrainingModelSelector", " · рекомендуется"
                )
            self.model_combo.addItem(label, model.architecture)
            self.model_combo.setItemData(
                self.model_combo.count() - 1,
                _catalog_text(model.summary),
                Qt.ItemDataRole.ToolTipRole,
            )
        target_index = self.model_combo.findData(target_architecture)
        if target_architecture and target_index < 0:
            model = training_model_definition(self._task_ref, target_architecture)
            self.model_combo.addItem(model.display_name, model.architecture)
            target_index = self.model_combo.count() - 1
        self.model_combo.setCurrentIndex(target_index if target_index >= 0 else 0)
        self.model_combo.blockSignals(False)
        self._on_model_changed(self.model_combo.currentIndex())

    def _retranslate_catalog_projection(self):
        for index in range(self.group_combo.count()):
            group = training_model_group(str(self.group_combo.itemData(index)))
            self.group_combo.setItemText(index, _catalog_text(group.display_name))
        for index in range(self.model_combo.count()):
            model = training_model_definition(self._task_ref, str(self.model_combo.itemData(index)))
            label = model.display_name
            recommended = model.recommended
            if self._program_mode:
                recommended = training_mode_policy(self._program_mode).task_policy(self._task_ref).default_model_architecture == model.architecture
            if recommended:
                label += QCoreApplication.translate("TrainingModelSelector", " · рекомендуется")
            self.model_combo.setItemText(index, label)
            self.model_combo.setItemData(index, _catalog_text(model.summary), Qt.ItemDataRole.ToolTipRole)
        if self.architecture:
            model = training_model_definition(self._task_ref, self.architecture)
            group = training_model_group(model.group_id)
            self.summary_label.setText(f"<b>{model.display_name}</b> · {_catalog_text(group.display_name)}<br>" + _catalog_text(model.summary))

    def _on_group_changed(self, _index: int) -> None:
        self._populate_models()

    def _on_model_changed(self, _index: int) -> None:
        if not self.architecture:
            self._last_emitted_selection = ("", "")
            self.summary_label.clear()
            self.model_help_button.setEnabled(False)
            return
        model = training_model_definition(self._task_ref, self.architecture)
        group = training_model_group(model.group_id)
        self.summary_label.setText(
            f"<b>{model.display_name}</b> · {_catalog_text(group.display_name)}<br>"
            + _catalog_text(model.summary)
        )
        self.model_help_button.setEnabled(True)
        selection = (self._task_ref, model.architecture)
        if selection != self._last_emitted_selection:
            self._last_emitted_selection = selection
            self.architecture_changed.emit(model.architecture)

    def _current_group_help(self) -> tuple[str, LearningHelpContent]:
        group = training_model_group(str(self.group_combo.currentData() or ""))
        return f"model_group_{group.group_id}", _group_help_content(group)

    def _current_model_help(self) -> tuple[str, LearningHelpContent]:
        model = training_model_definition(self._task_ref, self.architecture)
        return f"training_model_{model.architecture}", _model_help_content(model)


__all__ = ["TrainingModelCatalogDialog", "TrainingModelSelector"]
