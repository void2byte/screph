from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QSignalBlocker, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from gui.theme import resolve_theme_settings_manager
from ide_interaction.code_mode_settings import load_code_mode, save_code_mode
from llm.core.connections import LLMConnectionService
from llm.core.profiles import LLMProfileService
from llm.core.usage import LLMUsageStore
from runtime.agent_hosts.codex.settings import USE_DESKTOP_KEY, selected_source, use_desktop_ui
from runtime.agent_hosts.opencodex.client import OpenCodexConnection, cached_models
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.combobox import clear_standard_combo_items, set_combo_item_enabled
from ui_common.palette import make_secondary
from utils.app_paths import get_runtime_file

def _resolve_settings_manager(settings_manager=None):
    if settings_manager is not None:
        return settings_manager
    try:
        return resolve_theme_settings_manager(app=QApplication.instance())
    except Exception:
        return None


def _profile_service(settings_manager=None) -> LLMProfileService:
    return LLMProfileService(settings_manager=_resolve_settings_manager(settings_manager))


def _connection_service(settings_manager=None) -> LLMConnectionService:
    return LLMConnectionService(profile_service=_profile_service(settings_manager))


def current_codegen_role_selection(settings_manager=None) -> tuple[str, str]:
    settings_manager = _resolve_settings_manager(settings_manager)
    if settings_manager is not None:
        try:
            backend = str(
                settings_manager.get_setting("codegen.agent_backend", "auto")
                or "auto"
            ).strip().lower()
            if backend in {"", "auto", "codex"} and selected_source(settings_manager) == "opencodex":
                return (
                    "opencodex",
                    str(settings_manager.get_setting("codex_cli.model", "") or "").strip(),
                )
        except Exception:
            pass
    try:
        service = _profile_service(settings_manager)
        selection = service.get_role_selection("codegen")
    except Exception:
        return ("", "")
    profile_id = str(selection.profile_id or "")
    model_id = str(selection.model_id or "")
    if profile_id and not model_id:
        try:
            model_id = service.get_profile(profile_id).model
        except Exception:
            pass
    return profile_id, model_id


def list_codegen_available_models(settings_manager=None):
    settings_manager = _resolve_settings_manager(settings_manager)
    try:
        rows = list(_connection_service(settings_manager).list_available_models(role="codegen"))
    except Exception:
        rows = []
    if settings_manager is not None:
        try:
            if selected_source(settings_manager) == "opencodex":
                native = OpenCodexConnection(settings_manager)
                rows.extend(
                    _native_model_row(model)
                    for model in cached_models(native.base_url)
                )
        except Exception:
            pass
    return rows


def _native_model_row(model):
    from llm.core.connections import LLMAvailableModel

    return LLMAvailableModel(
        role="codegen",
        connection_id="opencodex",
        provider_label="OpenCodex",
        profile_id="opencodex",
        model_id=str(model.id),
        display_label=f"{model.label} · OpenCodex",
        source="opencodex",
        authenticated=True,
        configured=True,
    )


def describe_codegen_selection(settings_manager=None) -> tuple[str, str]:
    settings_manager = _resolve_settings_manager(settings_manager)
    try:
        profile_id, model_id = current_codegen_role_selection(settings_manager)
        if profile_id == "opencodex":
            if not model_id:
                raise ValueError("OpenCodex model is not configured")
            return (
                QCoreApplication.translate(
                    "CodegenUISettingsTab", "Codegen: {model} · OpenCodex"
                ).format(model=model_id),
                "#2e7d32",
            )
    except Exception:
        pass
    try:
        profile, model_id = _profile_service(settings_manager).resolve_profile_and_model(
            feature="codegen"
        )
    except Exception:
        return (
            QCoreApplication.translate(
                "CodegenUISettingsTab",
                "Сначала настройте доступ к LLM и выберите модель для Screph Code.",
            ),
            "#888",
        )
    return (
        QCoreApplication.translate(
            "CodegenUISettingsTab",
            "Codegen: {model} · {label}",
        ).format(model=model_id, label=profile.label),
        "#2e7d32",
    )


def _format_codegen_usage_summary(settings_manager=None) -> str:
    profile_id, _ = current_codegen_role_selection(settings_manager)
    summary = LLMUsageStore().summarize(profile_id=profile_id, feature="codegen")
    if summary.event_count <= 0:
        return QCoreApplication.translate(
            "CodegenUISettingsTab",
            "Для codegen пока нет локальных usage-событий.",
        )
    chips = [
        QCoreApplication.translate("CodegenUISettingsTab", "События: {count}").format(
            count=summary.event_count
        ),
        QCoreApplication.translate("CodegenUISettingsTab", "Токены: {tokens}").format(
            tokens=summary.total_tokens
        ),
    ]
    if summary.cost_usd is not None and summary.cost_usd > 0:
        chips.append(
            QCoreApplication.translate(
                "CodegenUISettingsTab",
                "Стоимость: ${cost:.4f}",
            ).format(cost=summary.cost_usd)
        )
    if summary.error_count > 0:
        chips.append(
            QCoreApplication.translate("CodegenUISettingsTab", "Ошибки: {count}").format(
                count=summary.error_count
            )
        )
    if summary.last_model:
        chips.append(
            QCoreApplication.translate(
                "CodegenUISettingsTab",
                "Последняя модель: {model}",
            ).format(model=summary.last_model)
        )
    return " · ".join(chips)


def _find_codegen_model_index(combo: QComboBox, profile_id: str, model_id: str) -> int:
    for index in range(combo.count()):
        payload = combo.itemData(index)
        if not isinstance(payload, dict):
            continue
        if str(payload.get("profile_id") or "") != str(profile_id or ""):
            continue
        if str(payload.get("model_id") or "") != str(model_id or ""):
            continue
        return index
    return -1


def _set_combo_item_text(combo: QComboBox, value: str, text: str) -> None:
    index = combo.findData(value)
    if index >= 0:
        combo.setItemText(index, text)


def _populate_codegen_model_combo(
    combo: QComboBox,
    *,
    rows: list[object],
    profile_id: str,
    model_id: str,
    settings_manager=None,
) -> None:
    combo.blockSignals(True)
    clear_standard_combo_items(combo)
    combo.addItem(
        QCoreApplication.translate("CodegenUISettingsTab", "Не настроено"),
        {"profile_id": "", "model_id": ""},
    )
    seen_pairs: set[tuple[str, str]] = set()
    for row in rows:
        payload = {
            "profile_id": str(getattr(row, "profile_id", "") or ""),
            "model_id": str(getattr(row, "model_id", "") or ""),
        }
        source = str(getattr(row, "source", "") or "").strip()
        if source == "opencodex":
            payload["source"] = source
        pair = (payload["profile_id"], payload["model_id"])
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        combo.addItem(str(getattr(row, "display_label", payload["model_id"]) or payload["model_id"]), payload)
    if profile_id and (profile_id, model_id) not in seen_pairs:
        label = QCoreApplication.translate(
            "CodegenUISettingsTab", "{model} · {profile} · сохранённый выбор (проверьте доступ)"
        ).format(
            model=model_id or QCoreApplication.translate("CodegenUISettingsTab", "Модель профиля не задана"),
            profile=profile_id,
        )
        fallback_payload = {"profile_id": profile_id, "model_id": model_id}
        if profile_id == "opencodex":
            fallback_payload["source"] = "opencodex"
        combo.addItem(label, fallback_payload)
        set_combo_item_enabled(combo, combo.count() - 1, False)
    index = _find_codegen_model_index(combo, profile_id, model_id)
    combo.setCurrentIndex(index if index >= 0 else 0)
    combo.blockSignals(False)


def refresh_codegen_llm_section(widget, *, reload_models: bool = False) -> None:
    status_label = getattr(widget, "codegen_llm_status_label", None)
    chat_status_label = getattr(widget, "codegen_chat_model_status_label", None)
    usage_label = getattr(widget, "codegen_llm_usage_label", None)
    settings_manager = _resolve_settings_manager(
        getattr(widget, "settings_manager", None)
    )
    profile_id, model_id = current_codegen_role_selection(settings_manager)
    cached_rows = getattr(widget, "_codegen_model_rows", None)
    rows = list(cached_rows or [])
    if reload_models:
        rows = list_codegen_available_models(settings_manager)
        try:
            widget._codegen_model_rows = list(rows)
        except Exception:
            pass

    for combo_name in ("codegen_model_combo", "codegen_chat_model_combo"):
        combo = getattr(widget, combo_name, None)
        if isinstance(combo, QComboBox):
            _populate_codegen_model_combo(
                combo,
                rows=rows,
                profile_id=profile_id,
                model_id=model_id,
                settings_manager=settings_manager,
            )

    if status_label is not None:
        text, color = describe_codegen_selection(settings_manager)
        status_label.setText(text)
        status_label.setStyleSheet(f"color: {color};")
    if chat_status_label is not None:
        text, color = describe_codegen_selection(settings_manager)
        chat_status_label.setText(text)
        chat_status_label.setStyleSheet(f"color: {color};")

    if usage_label is not None:
        usage_label.setText(_format_codegen_usage_summary(settings_manager))


def _save_codegen_model_selection(widget, combo_name: str = "codegen_model_combo") -> None:
    combo = getattr(widget, combo_name, None)
    if combo is None:
        return
    payload = combo.currentData()
    if not isinstance(payload, dict):
        return
    settings_manager = _resolve_settings_manager(
        getattr(widget, "settings_manager", None)
    )
    profile_id = str(payload.get("profile_id") or "")
    model_id = str(payload.get("model_id") or "")
    source = str(payload.get("source") or "").strip().lower()
    if source == "opencodex" or profile_id == "opencodex":
        settings_manager.set_setting("codex_agent.source", "opencodex")
        settings_manager.set_setting("codex_cli.model", model_id)
    else:
        # A non-native row must clear a stale OpenCodex source so auto mode
        # cannot silently keep routing to the native engine.  The selected
        # codegen backend itself remains unchanged, preserving explicit
        # mismatch diagnostics.
        settings_manager.set_setting("codex_agent.source", "chatgpt")
        _profile_service(settings_manager).set_role_selection(
            "codegen", profile_id, model_id
        )
    refresh_codegen_llm_section(widget)
    refresh_status = getattr(widget, "_check_llm_status", None)
    if callable(refresh_status):
        try:
            refresh_status()
        except Exception:
            pass


def _new_code_task_target_info(target):
    if target == "codex_desktop":
        return QCoreApplication.translate("CodegenUISettingsTab",
            "Codex Desktop: выберите модель и отправляйте сообщения вручную в Codex. "
            "Ответ и статус выполнения автоматически в Screph не возвращаются. "
            "Проверьте результат в Codex; при необходимости скопируйте итог вручную.")
    return QCoreApplication.translate("CodegenUISettingsTab",
        "Выбор применяется к следующим передачам сохранённого проекта.")


def refresh_new_code_task_target(widget) -> None:
    """Project the actual code mode without changing an unrelated configured mode."""
    combo = getattr(widget, "new_code_task_target_combo", None)
    if not isinstance(combo, QComboBox):
        return
    settings = _resolve_settings_manager(getattr(widget, "settings_manager", None))
    mode = load_code_mode(settings, context="CodegenUISettingsTab")
    try:
        desktop_selected = mode == "codex_cli" and use_desktop_ui(settings)
    except (AttributeError, TypeError, ValueError):
        desktop_selected = False
    if mode == "codegen":
        target = "codegen"
    elif desktop_selected:
        target = "codex_desktop"
    else:
        target = "current_mode"
    with QSignalBlocker(combo):
        current_index = combo.findData("current_mode")
        if current_index >= 0:
            combo.removeItem(current_index)
        if target == "current_mode":
            label = QCoreApplication.translate(
                "CodegenUISettingsTab", "Текущий режим: {mode}"
            ).format(mode=mode)
            combo.addItem(label, "current_mode")
        combo.setCurrentIndex(combo.findData(target))
    info = getattr(widget, "new_code_task_target_info", None)
    if info is not None:
        info.setText(_new_code_task_target_info(target))


def _save_new_code_task_target(widget, index: int) -> None:
    combo = getattr(widget, "new_code_task_target_combo", None)
    if not isinstance(combo, QComboBox):
        return
    target = combo.itemData(index)
    if target not in {"codegen", "codex_desktop"}:
        return
    settings = _resolve_settings_manager(getattr(widget, "settings_manager", None))
    if settings is None:
        refresh_new_code_task_target(widget)
        return
    if target == "codegen":
        saved = save_code_mode(settings, "codegen", context="CodegenUISettingsTab")
    else:
        try:
            previous_desktop = use_desktop_ui(settings)
            saved = settings.set_setting(USE_DESKTOP_KEY, True) is not False
        except Exception:
            saved = False
            previous_desktop = None
        if saved:
            saved = save_code_mode(settings, "codex_cli", context="CodegenUISettingsTab")
            if not saved and previous_desktop is not None:
                try:
                    settings.set_setting(USE_DESKTOP_KEY, previous_desktop)
                except Exception:
                    pass
    if not saved:
        refresh_new_code_task_target(widget)
        return
    refresh_new_code_task_target(widget)


def retranslate_settings_tab(widget) -> None:
    if hasattr(widget, "new_code_task_group"):
        widget.new_code_task_group.setTitle(
            QCoreApplication.translate("CodegenUISettingsTab", "Новые кодовые задачи")
        )
    if hasattr(widget, "new_code_task_target_label"):
        widget.new_code_task_target_label.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Открывать в:")
        )
    if hasattr(widget, "new_code_task_target_combo"):
        for value, source_text in (
            ("codegen", "Screph Code"),
            ("codex_desktop", "Codex Desktop"),
        ):
            _set_combo_item_text(
                widget.new_code_task_target_combo,
                value,
                QCoreApplication.translate("CodegenUISettingsTab", source_text),
            )
        refresh_new_code_task_target(widget)
    if hasattr(widget, "new_code_task_target_info"):
        widget.new_code_task_target_info.setText(_new_code_task_target_info(
            widget.new_code_task_target_combo.currentData()))
    if hasattr(widget, "llm_group"):
        widget.llm_group.setTitle(
            QCoreApplication.translate("CodegenUISettingsTab", "Модель для Screph Code")
        )
    if hasattr(widget, "llm_info_label"):
        widget.llm_info_label.setText(
            QCoreApplication.translate(
                "CodegenUISettingsTab",
                "Ключи и профили доступа настраиваются в разделе «Подключения к моделям». Здесь выбирается модель для Screph Code.",
            )
        )
    if hasattr(widget, "codegen_model_label"):
        widget.codegen_model_label.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Модель:")
        )
    if hasattr(widget, "refresh_codegen_models_btn"):
        widget.refresh_codegen_models_btn.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Обновить модели")
        )
    if hasattr(widget, "open_shared_llm_settings_btn"):
        widget.open_shared_llm_settings_btn.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Открыть подключения к моделям")
        )
    if hasattr(widget, "codegen_llm_usage_caption"):
        widget.codegen_llm_usage_caption.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Локальная usage-статистика")
        )
    refresh_codegen_llm_section(widget, reload_models=False)

    if hasattr(widget, "editor_group"):
        widget.editor_group.setTitle(
            QCoreApplication.translate("CodegenUISettingsTab", "Редактор Monaco")
        )
    editor_labels = {
        "editor_theme_label": QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Тема:"),
        "editor_font_size_label": QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Размер шрифта:"),
        "editor_tab_size_label": QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Размер табуляции:"),
        "editor_insert_spaces_label": QT_TRANSLATE_NOOP(
            "CodegenUISettingsTab",
            "Пробелы вместо Tab:",
        ),
        "editor_word_wrap_label": QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Перенос строк:"),
        "editor_minimap_label": QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Мини-карта:"),
        "editor_render_whitespace_label": QT_TRANSLATE_NOOP(
            "CodegenUISettingsTab",
            "Пробельные символы:",
        ),
        "editor_bracket_colorization_label": QT_TRANSLATE_NOOP(
            "CodegenUISettingsTab",
            "Цветные пары скобок:",
        ),
    }
    for attribute, source_text in editor_labels.items():
        if hasattr(widget, attribute):
            getattr(widget, attribute).setText(
                QCoreApplication.translate("CodegenUISettingsTab", source_text)
            )
    if hasattr(widget, "editor_theme_combo"):
        for value, source_text in (
            ("auto", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "По теме приложения")),
            ("light", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Светлая")),
            ("dark", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Тёмная")),
            ("high_contrast", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Высокая контрастность")),
        ):
            _set_combo_item_text(
                widget.editor_theme_combo,
                value,
                QCoreApplication.translate("CodegenUISettingsTab", source_text),
            )
    if hasattr(widget, "editor_word_wrap_combo"):
        for value, source_text in (
            ("off", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Отключён")),
            ("on", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "По ширине окна")),
            ("wordWrapColumn", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "По колонке Monaco")),
            ("bounded", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "По меньшей границе")),
        ):
            _set_combo_item_text(
                widget.editor_word_wrap_combo,
                value,
                QCoreApplication.translate("CodegenUISettingsTab", source_text),
            )
    if hasattr(widget, "editor_render_whitespace_combo"):
        for value, source_text in (
            ("none", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Не показывать")),
            ("boundary", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "На границах слов")),
            ("selection", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "В выделении")),
            ("trailing", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "В конце строк")),
            ("all", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Все")),
        ):
            _set_combo_item_text(
                widget.editor_render_whitespace_combo,
                value,
                QCoreApplication.translate("CodegenUISettingsTab", source_text),
            )
    if hasattr(widget, "language_services_caption"):
        widget.language_services_caption.setText(
            QCoreApplication.translate(
                "CodegenUISettingsTab",
                "Языковые возможности текущего стека",
            )
        )

    if hasattr(widget, "openhands_group"):
        widget.openhands_group.setTitle(
            QCoreApplication.translate(
                "CodegenUISettingsTab", "OpenHands workspace"
            )
        )
    openhands_labels = {
        "openhands_workspace_mode_label": QT_TRANSLATE_NOOP(
            "CodegenUISettingsTab",
            "Режим выполнения:",
        ),
        "openhands_remote_host_label": "Agent server:",
        "openhands_remote_working_dir_label": QT_TRANSLATE_NOOP(
            "CodegenUISettingsTab",
            "Общий workspace на сервере:",
        ),
        "openhands_remote_api_key_secret_id_label": QT_TRANSLATE_NOOP(
            "CodegenUISettingsTab",
            "Идентификатор секрета API key:",
        ),
        "openhands_remote_timeout_label": QT_TRANSLATE_NOOP(
            "CodegenUISettingsTab",
            "Тайм-аут ответа:",
        ),
    }
    for attribute, source_text in openhands_labels.items():
        if hasattr(widget, attribute):
            getattr(widget, attribute).setText(
                QCoreApplication.translate("CodegenUISettingsTab", source_text)
            )
    if hasattr(widget, "openhands_workspace_mode_combo"):
        for value, source_text in (
            ("local", QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Локально в процессе Screph")),
            ("remote_shared", QT_TRANSLATE_NOOP(
                "CodegenUISettingsTab",
                "Удалённый agent server + общий mount",
            )),
        ):
            _set_combo_item_text(
                widget.openhands_workspace_mode_combo,
                value,
                QCoreApplication.translate("CodegenUISettingsTab", source_text),
            )
    refresh_openhands = getattr(
        widget, "_refresh_openhands_workspace_status", None
    )
    if callable(refresh_openhands):
        refresh_openhands()

    if hasattr(widget, "paths_group"):
        widget.paths_group.setTitle(
            QCoreApplication.translate("CodegenUISettingsTab", "Пути по умолчанию")
        )
    if hasattr(widget, "project_dir_label"):
        widget.project_dir_label.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Папка с проектами:")
        )
    if hasattr(widget, "output_dir_label"):
        widget.output_dir_label.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Папка вывода:")
        )

    if hasattr(widget, "deps_group"):
        widget.deps_group.setTitle(
            QCoreApplication.translate(
                "CodegenUISettingsTab", "Runtime-зависимости"
            )
        )
    if hasattr(widget, "deps_status_label"):
        current = str(widget.deps_status_label.text() or "").strip()
        if not current or current == QCoreApplication.translate(
            "CodegenUISettingsTab",
            "Нажмите «Проверить», чтобы проверить зависимости",
        ):
            widget.deps_status_label.setText(
                QCoreApplication.translate(
                    "CodegenUISettingsTab",
                    "Нажмите «Проверить», чтобы проверить зависимости",
                )
            )
    if hasattr(widget, "check_deps_btn"):
        widget.check_deps_btn.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Проверить всё")
        )
    if hasattr(widget, "install_python_btn"):
        widget.install_python_btn.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Настроить Python")
        )
    if hasattr(widget, "install_pyautogui_btn"):
        widget.install_pyautogui_btn.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Настроить automation")
        )
    if hasattr(widget, "save_settings_btn"):
        widget.save_settings_btn.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Сохранить настройки")
        )
    if hasattr(widget, "reset_settings_btn"):
        widget.reset_settings_btn.setText(
            QCoreApplication.translate("CodegenUISettingsTab", "Сбросить по умолчанию")
        )


def setup_settings_tab(
    widget,
    parent: QWidget,
    default_projects_dir: str,
    embedded: bool = False,
) -> None:
    if embedded:
        content = parent
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
    else:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(15)

    target_group = QGroupBox(
        QCoreApplication.translate("CodegenUISettingsTab", "Новые кодовые задачи")
    )
    widget.new_code_task_group = target_group
    target_layout = QFormLayout(target_group)
    widget.new_code_task_target_combo = QComboBox(target_group)
    widget.new_code_task_target_combo.setObjectName("newCodeTaskTargetCombo")
    widget.new_code_task_target_combo.addItem(
        QCoreApplication.translate("CodegenUISettingsTab", "Screph Code"), "codegen"
    )
    widget.new_code_task_target_combo.addItem(
        QCoreApplication.translate("CodegenUISettingsTab", "Codex Desktop"), "codex_desktop"
    )
    widget.new_code_task_target_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Открывать в:")
    )
    target_layout.addRow(widget.new_code_task_target_label, widget.new_code_task_target_combo)
    widget.new_code_task_target_info = QLabel(target_group)
    widget.new_code_task_target_info.setObjectName("newCodeTaskTargetInfo")
    widget.new_code_task_target_info.setWordWrap(True)
    target_layout.addRow(widget.new_code_task_target_info)
    layout.addWidget(target_group)
    refresh_new_code_task_target(widget)
    widget.new_code_task_target_combo.currentIndexChanged.connect(
        lambda index: _save_new_code_task_target(widget, index)
    )

    llm_group = QGroupBox(
        QCoreApplication.translate("CodegenUISettingsTab", "Модель для Screph Code")
    )
    widget.llm_group = llm_group
    widget._codegen_model_rows = []
    llm_layout = QVBoxLayout(llm_group)
    llm_layout.setSpacing(8)
    widget.llm_info_label = QLabel(
        QCoreApplication.translate(
            "CodegenUISettingsTab",
            "Ключи и профили доступа настраиваются в разделе «Подключения к моделям». Здесь выбирается модель для Screph Code.",
        )
    )
    widget.llm_info_label.setWordWrap(True)
    make_secondary(widget.llm_info_label)
    llm_layout.addWidget(widget.llm_info_label)

    llm_form = QFormLayout()
    widget.codegen_model_combo = QComboBox()
    widget.codegen_model_combo.currentIndexChanged.connect(
        lambda _index: _save_codegen_model_selection(widget, "codegen_model_combo")
    )
    widget.codegen_model_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Модель:")
    )
    llm_form.addRow(widget.codegen_model_label, widget.codegen_model_combo)
    llm_layout.addLayout(llm_form)

    widget.codegen_llm_status_label = QLabel("")
    widget.codegen_llm_status_label.setWordWrap(True)
    widget.codegen_llm_status_label.setStyleSheet("color: #888;")
    llm_layout.addWidget(widget.codegen_llm_status_label)

    widget.codegen_llm_usage_caption = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Локальная usage-статистика")
    )
    widget.codegen_llm_usage_caption.setStyleSheet("font-weight: 600;")
    llm_layout.addWidget(widget.codegen_llm_usage_caption)

    widget.codegen_llm_usage_label = QLabel("")
    widget.codegen_llm_usage_label.setWordWrap(True)
    widget.codegen_llm_usage_label.setStyleSheet("color: #888;")
    llm_layout.addWidget(widget.codegen_llm_usage_label)

    llm_actions = QHBoxLayout()
    widget.refresh_codegen_models_btn = QPushButton(
        QCoreApplication.translate("CodegenUISettingsTab", "Обновить модели")
    )
    widget.refresh_codegen_models_btn.clicked.connect(
        lambda: refresh_codegen_llm_section(widget, reload_models=True)
    )
    llm_actions.addWidget(widget.refresh_codegen_models_btn)
    widget.open_shared_llm_settings_btn = QPushButton(
        QCoreApplication.translate("CodegenUISettingsTab", "Открыть подключения к моделям")
    )
    widget.open_shared_llm_settings_btn.clicked.connect(widget._open_llm_settings)
    llm_actions.addWidget(widget.open_shared_llm_settings_btn)
    llm_actions.addStretch()
    llm_layout.addLayout(llm_actions)
    layout.addWidget(llm_group)

    editor_group = QGroupBox(
        QCoreApplication.translate("CodegenUISettingsTab", "Редактор Monaco")
    )
    widget.editor_group = editor_group
    editor_layout = QFormLayout(editor_group)

    widget.editor_theme_combo = QComboBox()
    for label, value in (
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "По теме приложения"), "auto"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Светлая"), "light"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Тёмная"), "dark"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Высокая контрастность"), "high_contrast"),
    ):
        widget.editor_theme_combo.addItem(
            QCoreApplication.translate("CodegenUISettingsTab", label),
            value,
        )
    widget.editor_theme_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Тема:")
    )
    editor_layout.addRow(widget.editor_theme_label, widget.editor_theme_combo)

    widget.editor_font_size_spin = QSpinBox()
    widget.editor_font_size_spin.setRange(10, 32)
    widget.editor_font_size_spin.setSuffix(" px")
    widget.editor_font_size_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Размер шрифта:")
    )
    editor_layout.addRow(
        widget.editor_font_size_label,
        widget.editor_font_size_spin,
    )

    widget.editor_tab_size_spin = QSpinBox()
    widget.editor_tab_size_spin.setRange(1, 8)
    widget.editor_tab_size_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Размер табуляции:")
    )
    editor_layout.addRow(widget.editor_tab_size_label, widget.editor_tab_size_spin)

    widget.editor_insert_spaces_checkbox = QCheckBox()
    widget.editor_insert_spaces_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Пробелы вместо Tab:")
    )
    editor_layout.addRow(
        widget.editor_insert_spaces_label,
        widget.editor_insert_spaces_checkbox,
    )

    widget.editor_word_wrap_combo = QComboBox()
    for label, value in (
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Отключён"), "off"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "По ширине окна"), "on"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "По колонке Monaco"), "wordWrapColumn"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "По меньшей границе"), "bounded"),
    ):
        widget.editor_word_wrap_combo.addItem(
            QCoreApplication.translate("CodegenUISettingsTab", label),
            value,
        )
    widget.editor_word_wrap_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Перенос строк:")
    )
    editor_layout.addRow(
        widget.editor_word_wrap_label,
        widget.editor_word_wrap_combo,
    )

    widget.editor_minimap_checkbox = QCheckBox()
    widget.editor_minimap_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Мини-карта:")
    )
    editor_layout.addRow(
        widget.editor_minimap_label,
        widget.editor_minimap_checkbox,
    )

    widget.editor_render_whitespace_combo = QComboBox()
    for label, value in (
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Не показывать"), "none"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "На границах слов"), "boundary"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "В выделении"), "selection"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "В конце строк"), "trailing"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Все"), "all"),
    ):
        widget.editor_render_whitespace_combo.addItem(
            QCoreApplication.translate("CodegenUISettingsTab", label),
            value,
        )
    widget.editor_render_whitespace_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Пробельные символы:")
    )
    editor_layout.addRow(
        widget.editor_render_whitespace_label,
        widget.editor_render_whitespace_combo,
    )

    widget.editor_bracket_colorization_checkbox = QCheckBox()
    widget.editor_bracket_colorization_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Цветные пары скобок:")
    )
    editor_layout.addRow(
        widget.editor_bracket_colorization_label,
        widget.editor_bracket_colorization_checkbox,
    )

    widget.language_services_caption = QLabel(
        QCoreApplication.translate(
            "CodegenUISettingsTab",
            "Языковые возможности текущего стека",
        )
    )
    widget.language_services_caption.setStyleSheet("font-weight: 600;")
    editor_layout.addRow(widget.language_services_caption)
    widget.language_services_status_label = QLabel("")
    widget.language_services_status_label.setWordWrap(True)
    make_secondary(widget.language_services_status_label)
    editor_layout.addRow(widget.language_services_status_label)
    layout.addWidget(editor_group)

    openhands_group = QGroupBox(
        QCoreApplication.translate("CodegenUISettingsTab", "OpenHands workspace")
    )
    widget.openhands_group = openhands_group
    openhands_layout = QFormLayout(openhands_group)

    widget.openhands_workspace_mode_combo = QComboBox()
    for label, value in (
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Локально в процессе Screph"), "local"),
        (QT_TRANSLATE_NOOP("CodegenUISettingsTab", "Удалённый agent server + общий mount"), "remote_shared"),
    ):
        widget.openhands_workspace_mode_combo.addItem(
            QCoreApplication.translate("CodegenUISettingsTab", label),
            value,
        )
    widget.openhands_workspace_mode_combo.currentIndexChanged.connect(
        widget._refresh_openhands_workspace_status
    )
    widget.openhands_workspace_mode_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Режим выполнения:")
    )
    openhands_layout.addRow(
        widget.openhands_workspace_mode_label,
        widget.openhands_workspace_mode_combo,
    )

    widget.openhands_remote_host_edit = QLineEdit()
    widget.openhands_remote_host_edit.setPlaceholderText(
        "https://agent.example.internal"
    )
    widget.openhands_remote_host_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Agent server:")
    )
    openhands_layout.addRow(
        widget.openhands_remote_host_label,
        widget.openhands_remote_host_edit,
    )

    widget.openhands_remote_working_dir_edit = QLineEdit()
    widget.openhands_remote_working_dir_edit.setPlaceholderText("/workspace")
    widget.openhands_remote_working_dir_label = QLabel(
        QCoreApplication.translate(
            "CodegenUISettingsTab", "Общий workspace на сервере:"
        )
    )
    openhands_layout.addRow(
        widget.openhands_remote_working_dir_label,
        widget.openhands_remote_working_dir_edit,
    )

    widget.openhands_remote_api_key_secret_id_edit = QLineEdit()
    widget.openhands_remote_api_key_secret_id_edit.setPlaceholderText(
        "codegen.openhands.remote_api_key"
    )
    widget.openhands_remote_api_key_secret_id_edit.setToolTip(
        QCoreApplication.translate(
            "CodegenUISettingsTab",
            "Здесь хранится только идентификатор секрета, не сам API key.",
        )
    )
    widget.openhands_remote_api_key_secret_id_label = QLabel(
        QCoreApplication.translate(
            "CodegenUISettingsTab", "Идентификатор секрета API key:"
        )
    )
    openhands_layout.addRow(
        widget.openhands_remote_api_key_secret_id_label,
        widget.openhands_remote_api_key_secret_id_edit,
    )

    widget.openhands_remote_timeout_spin = QSpinBox()
    widget.openhands_remote_timeout_spin.setRange(30, 3600)
    widget.openhands_remote_timeout_spin.setSuffix(" s")
    widget.openhands_remote_timeout_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Тайм-аут ответа:")
    )
    openhands_layout.addRow(
        widget.openhands_remote_timeout_label,
        widget.openhands_remote_timeout_spin,
    )

    widget.openhands_workspace_status_label = QLabel("")
    widget.openhands_workspace_status_label.setWordWrap(True)
    make_secondary(widget.openhands_workspace_status_label)
    openhands_layout.addRow(widget.openhands_workspace_status_label)
    layout.addWidget(openhands_group)

    paths_group = QGroupBox(
        QCoreApplication.translate("CodegenUISettingsTab", "Пути по умолчанию")
    )
    widget.paths_group = paths_group
    paths_layout = QFormLayout(paths_group)

    project_dir_layout = QHBoxLayout()
    widget.project_dir_edit = QLineEdit()
    widget.project_dir_edit.setText(
        default_projects_dir or str(get_runtime_file("automation_runtime", "project"))
    )
    project_dir_layout.addWidget(widget.project_dir_edit)
    project_dir_btn = QPushButton("...")
    project_dir_btn.clicked.connect(widget._select_default_project_dir)
    project_dir_layout.addWidget(project_dir_btn)
    widget.project_dir_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Папка с проектами:")
    )
    paths_layout.addRow(widget.project_dir_label, project_dir_layout)

    output_dir_layout = QHBoxLayout()
    widget.output_dir_edit = QLineEdit()
    output_dir_layout.addWidget(widget.output_dir_edit)
    output_dir_btn = QPushButton("...")
    output_dir_btn.clicked.connect(widget._select_default_output_dir)
    output_dir_layout.addWidget(output_dir_btn)
    widget.output_dir_label = QLabel(
        QCoreApplication.translate("CodegenUISettingsTab", "Папка вывода:")
    )
    paths_layout.addRow(widget.output_dir_label, output_dir_layout)
    layout.addWidget(paths_group)

    deps_group = QGroupBox(
        QCoreApplication.translate(
            "CodegenUISettingsTab", "Runtime-зависимости"
        )
    )
    widget.deps_group = deps_group
    deps_layout = QVBoxLayout(deps_group)

    widget.deps_status_label = QLabel(
        QCoreApplication.translate(
            "CodegenUISettingsTab", "Нажмите «Проверить», чтобы проверить зависимости"
        )
    )
    widget.deps_status_label.setWordWrap(True)
    deps_layout.addWidget(widget.deps_status_label)

    deps_actions_layout = QHBoxLayout()
    check_deps_btn = QPushButton(
        QCoreApplication.translate("CodegenUISettingsTab", "Проверить всё")
    )
    check_deps_btn.clicked.connect(widget._check_all_dependencies)
    deps_actions_layout.addWidget(check_deps_btn)
    widget.check_deps_btn = check_deps_btn

    install_python_btn = QPushButton(
        QCoreApplication.translate("CodegenUISettingsTab", "Настроить Python")
    )
    install_python_btn.clicked.connect(widget._install_python)
    deps_actions_layout.addWidget(install_python_btn)
    widget.install_python_btn = install_python_btn

    install_pyautogui_btn = QPushButton(
        QCoreApplication.translate("CodegenUISettingsTab", "Настроить automation")
    )
    install_pyautogui_btn.clicked.connect(widget._install_pyautogui)
    deps_actions_layout.addWidget(install_pyautogui_btn)
    widget.install_pyautogui_btn = install_pyautogui_btn
    deps_actions_layout.addStretch()
    deps_layout.addLayout(deps_actions_layout)

    layout.addWidget(deps_group)
    layout.addStretch()

    buttons_layout = QHBoxLayout()

    save_btn = QPushButton(
        QCoreApplication.translate("CodegenUISettingsTab", "Сохранить настройки")
    )
    save_btn.clicked.connect(widget._save_settings)
    save_btn.setStyleSheet(
        "background-color: #4caf50; color: white; font-weight: bold; padding: 10px;"
    )
    buttons_layout.addWidget(save_btn)
    widget.save_settings_btn = save_btn

    reset_btn = QPushButton(
        QCoreApplication.translate("CodegenUISettingsTab", "Сбросить по умолчанию")
    )
    reset_btn.clicked.connect(widget._reset_settings)
    buttons_layout.addWidget(reset_btn)
    widget.reset_settings_btn = reset_btn
    layout.addLayout(buttons_layout)

    if not embedded:
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)

        tab_layout = QVBoxLayout(parent)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        tab_layout.addWidget(scroll)

    refresh_codegen_llm_section(widget, reload_models=False)

