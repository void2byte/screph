"""Exact-language text catalog for files and messages produced on project save."""

from __future__ import annotations


PROJECT_LANGUAGE_CODES = ("ru_RU", "en_US", "zh_CN")


_PROJECT_TEXTS: dict[str, dict[str, str]] = {
    "ru_RU": {
        "source_project_notice": (
            "Эта папка содержит канонические данные проекта и материалы для сборки. "
            "Рабочий код редактируется в родительской папке. Пересборка сохраняет "
            "ручные изменения и сообщает о конфликтах с обновлёнными шаблонами."
        ),
        "status_result_updated": "Обработка результата проекта завершена.",
        "script_pyautogui_title": "Скрипт автоматизации с использованием PyAutoGUI",
        "script_automation_title": "Скрипт автоматизации: {project_name}",
        "script_project": "Проект: {project_name}",
        "script_generated": "Сгенерирован: {timestamp}",
        "script_element_prefix": "элемент",
        "script_pyautogui_settings": "Настройки PyAutoGUI",
        "script_pyautogui_failsafe": ("Переместите мышь в угол экрана для прерывания"),
        "script_random_click_doc": "Клик в случайной точке внутри области.",
        "script_invalid_area": "Некорректная область: {(x, y, width, height)}",
        "script_automation_start": "Запуск автоматизации...",
        "script_missing_element": ("Элемент {target_id!r} отсутствует в проекте"),
        "script_click": "Клик по: {name}",
        "script_automation_complete": "Автоматизация завершена.",
        "script_automation_success": "Автоматизация успешно завершена.",
        "script_import_runtime": "Импорт библиотеки эмуляции ввода",
        "script_runtime_unavailable": (
            "Ошибка: automation_runtime недоступен. Убедитесь, что Screph "
            "установлен корректно."
        ),
        "script_main_doc": (
            "Основная функция автоматизации для проекта {project_name}."
        ),
        "status_script_exported": "Скрипт экспортирован: {path}",
        "save_project_path": "Проект сохранен: {path}",
        "save_project_dir": "Проект сохранен в:\n{path}",
        "save_tool_launched": "{tool} запущен.",
        "save_project_cv": "Проект сохранен для Screph CV: {path}",
        "save_uses_cv": "Используется Screph CV.",
        "save_project_automate": "Проект сохранен с Screph Automate: {path}",
        "save_uses_automate": "Используется Screph Automate.",
        "save_project_pyautogui": "Проект сохранен с PyAutoGUI: {path}",
        "save_uses_pyautogui": (
            "Используется PyAutoGUI для эмуляции. Для запуска через Screph "
            "установите или почините script.runtime во вкладке «Зависимости»."
        ),
        "status_code_tool": "Инструмент кода: {message}",
        "status_python_ready": "Python-среда: готова{manager}.",
        "status_python_state": "Python-среда: {message}",
        "env_preparation_disabled_diagnostic": (
            "Подготовка Python-среды отключена настройками сохранения."
        ),
        "env_preparation_disabled": (
            "Автоматическая подготовка Python-среды отключена."
        ),
        "env_existing_environment_diagnostic": (
            "Существующая .venv не принадлежит Screph и не была изменена."
        ),
        "env_existing_environment": (
            "Существующая .venv сохранена без изменений; файлы зависимостей "
            "подготовлены отдельно."
        ),
        "env_uv_missing_action": (
            "Для выбранного backend uv не найден. Выберите существующий uv или "
            "переключите менеджер среды на auto/venv."
        ),
        "env_uv_missing_error": (
            "uv выбран для проектной среды, но исполняемый файл uv не найден."
        ),
        "env_python_install_unavailable": (
            "Подходящий Python не найден, а uv недоступен для установки "
            "управляемого интерпретатора."
        ),
        "env_python_missing_action": (
            "Python {version} не найден. Выберите существующий интерпретатор или "
            "разрешите его установку."
        ),
        "env_python_missing_error": (
            "Python {version} не найден, а установка отсутствующих компонентов "
            "отключена."
        ),
        "env_existing_python_missing_packages": (
            "Выбранный существующий Python не содержит все выбранные версии "
            "baseline-пакетов."
        ),
        "env_shared_profile_title": "Общий Python runtime-профиль",
        "env_shared_profile_missing_action": (
            "Общий runtime-профиль с выбранными версиями ещё не создан."
        ),
        "env_shared_profile_missing_error": (
            "Общий runtime-профиль отсутствует, а установка компонентов отключена."
        ),
        "env_unowned_pyproject": (
            "Существующий pyproject.toml не принадлежит Screph; его код и "
            "зависимости не выполнялись автоматически."
        ),
        "env_stdlib_overlay": (
            "Локальная .venv содержит только проектные дополнения; базовые пакеты "
            "подключены из общего runtime-профиля."
        ),
        "env_dependency_sync_disabled": (
            "Среда создана, но автоматическая синхронизация зависимостей отключена."
        ),
        "env_existing_pyproject": (
            "Существующий pyproject.toml сохранён; его dependencies являются "
            "источником истины."
        ),
        "env_ready": (
            "Python-среда готова: базовые компоненты подключены из общего "
            "версионированного runtime-профиля."
        ),
        "env_prepared": (
            "Python-среда создана; зависимости ожидают явной синхронизации."
        ),
        "env_setup_failed": "Python-среда не подготовлена: {error}",
        "env_unfinished_shared_profile": (
            "Незавершённый общий runtime-профиль уже существует. Удалите или "
            "проверьте его вручную: {path}"
        ),
        "env_pyproject_required": (
            "Подготовка Python-среды требует существующий pyproject.toml, когда "
            "его автоматическое создание отключено."
        ),
        "env_uv_python_not_found_after_install": (
            "uv установил Python {version}, но не смог повторно его найти"
        ),
        "env_existing_uv_preserved": (
            "Существующий uv.toml сохранён; Screph задаёт shared cache через "
            "окружение процесса."
        ),
        "env_runtime_not_linked": (
            "automation_runtime не найден как файловый пакет; main.py может "
            "требовать запуск из Screph."
        ),
        "env_requirements_baseline_comment": (
            "Общая runtime-база и дополнения проекта для инструментов совместимости."
        ),
        "env_requirements_pyproject_comment": (
            "pyproject.toml содержит только зависимости проекта; runtime-профиль "
            "Screph является источником истины для базовых пакетов ниже."
        ),
        "env_requirements_add_comment": (
            "Изменяйте project.dependencies в pyproject.toml и повторяйте подготовку "
            "Python-среды в настройках сохранения проекта."
        ),
    },
    "en_US": {
        "source_project_notice": (
            "This directory contains canonical project data and build inputs. "
            "Edit working code in the parent directory. Rebuilding preserves "
            "manual changes and reports conflicts with updated templates."
        ),
        "status_result_updated": "Project result processing completed.",
        "script_pyautogui_title": "Automation script using PyAutoGUI",
        "script_automation_title": "Automation script: {project_name}",
        "script_project": "Project: {project_name}",
        "script_generated": "Generated: {timestamp}",
        "script_element_prefix": "element",
        "script_pyautogui_settings": "PyAutoGUI settings",
        "script_pyautogui_failsafe": ("Move the mouse to a screen corner to interrupt"),
        "script_random_click_doc": "Click a random point inside the area.",
        "script_invalid_area": "Invalid area: {(x, y, width, height)}",
        "script_automation_start": "Starting automation...",
        "script_missing_element": ("Element {target_id!r} is missing from the project"),
        "script_click": "Click: {name}",
        "script_automation_complete": "Automation completed.",
        "script_automation_success": "Automation completed successfully.",
        "script_import_runtime": "Import the input emulation library",
        "script_runtime_unavailable": (
            "Error: automation_runtime is unavailable. Make sure Screph is "
            "installed correctly."
        ),
        "script_main_doc": "Main automation function for project {project_name}.",
        "status_script_exported": "Script exported: {path}",
        "save_project_path": "Project saved: {path}",
        "save_project_dir": "Project saved to:\n{path}",
        "save_tool_launched": "{tool} launched.",
        "save_project_cv": "Project saved for Screph CV: {path}",
        "save_uses_cv": "Uses Screph CV.",
        "save_project_automate": "Project saved with Screph Automate: {path}",
        "save_uses_automate": "Uses Screph Automate.",
        "save_project_pyautogui": "Project saved with PyAutoGUI: {path}",
        "save_uses_pyautogui": (
            "Uses PyAutoGUI for emulation. To run through Screph, install or "
            "repair script.runtime on the Dependencies tab."
        ),
        "status_code_tool": "Code tool: {message}",
        "status_python_ready": "Python environment: ready{manager}.",
        "status_python_state": "Python environment: {message}",
        "env_preparation_disabled_diagnostic": (
            "Python environment preparation is disabled by the save settings."
        ),
        "env_preparation_disabled": (
            "Automatic Python environment preparation is disabled."
        ),
        "env_existing_environment_diagnostic": (
            "The existing .venv is not managed by Screph and was not changed."
        ),
        "env_existing_environment": (
            "The existing .venv was preserved; dependency files were prepared "
            "separately."
        ),
        "env_uv_missing_action": (
            "uv was not found for the selected backend. Choose an existing uv "
            "executable or switch the environment manager to auto/venv."
        ),
        "env_uv_missing_error": (
            "uv is selected for the project environment, but its executable was "
            "not found."
        ),
        "env_python_install_unavailable": (
            "No compatible Python was found, and uv is unavailable for installing "
            "a managed interpreter."
        ),
        "env_python_missing_action": (
            "Python {version} was not found. Choose an existing interpreter or "
            "allow it to be installed."
        ),
        "env_python_missing_error": (
            "Python {version} was not found, and installation of missing components "
            "is disabled."
        ),
        "env_existing_python_missing_packages": (
            "The selected existing Python does not contain every selected baseline "
            "package version."
        ),
        "env_shared_profile_title": "Shared Python runtime profile",
        "env_shared_profile_missing_action": (
            "A shared runtime profile with the selected versions has not been "
            "created yet."
        ),
        "env_shared_profile_missing_error": (
            "The shared runtime profile is missing, and component installation is "
            "disabled."
        ),
        "env_unowned_pyproject": (
            "The existing pyproject.toml is not managed by Screph; its code and "
            "dependencies were not executed automatically."
        ),
        "env_stdlib_overlay": (
            "The local .venv contains only project additions; baseline packages "
            "come from the shared runtime profile."
        ),
        "env_dependency_sync_disabled": (
            "The environment was created, but automatic dependency synchronization "
            "is disabled."
        ),
        "env_existing_pyproject": (
            "The existing pyproject.toml was preserved; its dependencies remain "
            "the source of truth."
        ),
        "env_ready": (
            "The Python environment is ready; baseline components come from the "
            "shared versioned runtime profile."
        ),
        "env_prepared": (
            "The Python environment was created; dependencies await explicit "
            "synchronization."
        ),
        "env_setup_failed": "Python environment was not prepared: {error}",
        "env_unfinished_shared_profile": (
            "An incomplete shared runtime profile already exists. Remove or inspect "
            "it manually: {path}"
        ),
        "env_pyproject_required": (
            "Python environment preparation requires an existing pyproject.toml "
            "when automatic creation is disabled."
        ),
        "env_uv_python_not_found_after_install": (
            "uv installed Python {version} but could not find it again"
        ),
        "env_existing_uv_preserved": (
            "The existing uv.toml was preserved; Screph configures the shared cache "
            "through the process environment."
        ),
        "env_runtime_not_linked": (
            "automation_runtime was not found as a filesystem package; main.py may "
            "need to be run from Screph."
        ),
        "env_requirements_baseline_comment": (
            "Shared runtime baseline plus project additions for compatibility tools."
        ),
        "env_requirements_pyproject_comment": (
            "pyproject.toml contains project-only dependencies; the Screph runtime "
            "profile is authoritative for the baseline below."
        ),
        "env_requirements_add_comment": (
            "Edit project.dependencies in pyproject.toml, then prepare the Python "
            "environment again in project save settings."
        ),
    },
    "zh_CN": {
        "source_project_notice": (
            "此目录包含项目的规范数据和构建输入。请在父目录中编辑工作代码。"
            "重新构建会保留手动修改，并报告与更新后模板的冲突。"
        ),
        "status_result_updated": "项目结果处理已完成。",
        "script_pyautogui_title": "使用 PyAutoGUI 的自动化脚本",
        "script_automation_title": "自动化脚本：{project_name}",
        "script_project": "项目：{project_name}",
        "script_generated": "生成时间：{timestamp}",
        "script_element_prefix": "元素",
        "script_pyautogui_settings": "PyAutoGUI 设置",
        "script_pyautogui_failsafe": "将鼠标移到屏幕角落即可中止",
        "script_random_click_doc": "在区域内随机位置单击。",
        "script_invalid_area": "无效区域：{(x, y, width, height)}",
        "script_automation_start": "开始自动化...",
        "script_missing_element": "项目中不存在元素 {target_id!r}",
        "script_click": "单击：{name}",
        "script_automation_complete": "自动化已完成。",
        "script_automation_success": "自动化已成功完成。",
        "script_import_runtime": "导入输入模拟库",
        "script_runtime_unavailable": (
            "错误：automation_runtime 不可用。请确认 Screph 已正确安装。"
        ),
        "script_main_doc": "项目 {project_name} 的主要自动化函数。",
        "status_script_exported": "脚本已导出：{path}",
        "save_project_path": "项目已保存：{path}",
        "save_project_dir": "项目已保存到：\n{path}",
        "save_tool_launched": "已启动 {tool}。",
        "save_project_cv": "项目已为 Screph CV 保存：{path}",
        "save_uses_cv": "使用 Screph CV。",
        "save_project_automate": "项目已使用 Screph Automate 保存：{path}",
        "save_uses_automate": "使用 Screph Automate。",
        "save_project_pyautogui": "项目已使用 PyAutoGUI 保存：{path}",
        "save_uses_pyautogui": (
            "使用 PyAutoGUI 进行模拟。如需通过 Screph 运行，请在“依赖项”"
            "选项卡中安装或修复 script.runtime。"
        ),
        "status_code_tool": "代码工具：{message}",
        "status_python_ready": "Python 环境：已就绪{manager}。",
        "status_python_state": "Python 环境：{message}",
        "env_preparation_disabled_diagnostic": ("保存设置已禁用 Python 环境准备。"),
        "env_preparation_disabled": "已禁用自动准备 Python 环境。",
        "env_existing_environment_diagnostic": (
            "现有 .venv 不由 Screph 管理，因此未作更改。"
        ),
        "env_existing_environment": (
            "现有 .venv 已保留且未作更改；依赖文件已单独准备。"
        ),
        "env_uv_missing_action": (
            "未找到所选后端所需的 uv。请选择现有的 uv，或将环境管理器切换为 auto/venv。"
        ),
        "env_uv_missing_error": "项目环境选择了 uv，但未找到 uv 可执行文件。",
        "env_python_install_unavailable": (
            "未找到兼容的 Python，且 uv 不可用于安装托管解释器。"
        ),
        "env_python_missing_action": (
            "未找到 Python {version}。请选择现有解释器或允许安装。"
        ),
        "env_python_missing_error": (
            "未找到 Python {version}，并且已禁用缺失组件的安装。"
        ),
        "env_existing_python_missing_packages": (
            "所选的现有 Python 不包含全部选定的基线包版本。"
        ),
        "env_shared_profile_title": "共享 Python 运行时配置",
        "env_shared_profile_missing_action": ("尚未创建包含所选版本的共享运行时配置。"),
        "env_shared_profile_missing_error": (
            "共享运行时配置不存在，并且已禁用组件安装。"
        ),
        "env_unowned_pyproject": (
            "现有 pyproject.toml 不由 Screph 管理；其代码和依赖项未自动执行。"
        ),
        "env_stdlib_overlay": (
            "本地 .venv 仅包含项目附加项；基线包来自共享运行时配置。"
        ),
        "env_dependency_sync_disabled": ("环境已创建，但已禁用自动依赖项同步。"),
        "env_existing_pyproject": (
            "现有 pyproject.toml 已保留；其中的 dependencies 仍是事实来源。"
        ),
        "env_ready": ("Python 环境已就绪；基线组件来自共享的版本化运行时配置。"),
        "env_prepared": "Python 环境已创建；依赖项等待显式同步。",
        "env_setup_failed": "未能准备 Python 环境：{error}",
        "env_unfinished_shared_profile": (
            "已存在未完成的共享运行时配置。请手动删除或检查：{path}"
        ),
        "env_pyproject_required": (
            "禁用自动创建时，Python 环境准备需要现有的 pyproject.toml。"
        ),
        "env_uv_python_not_found_after_install": (
            "uv 已安装 Python {version}，但无法再次找到它"
        ),
        "env_existing_uv_preserved": (
            "现有 uv.toml 已保留；Screph 通过进程环境配置共享缓存。"
        ),
        "env_runtime_not_linked": (
            "未找到文件系统形式的 automation_runtime 包；main.py 可能需要从 "
            "Screph 中运行。"
        ),
        "env_requirements_baseline_comment": (
            "供兼容工具使用的共享运行时基线及项目附加项。"
        ),
        "env_requirements_pyproject_comment": (
            "pyproject.toml 仅包含项目依赖项；下方基线包以 Screph 运行时配置为准。"
        ),
        "env_requirements_add_comment": (
            "请修改 pyproject.toml 中的 project.dependencies，然后在项目保存设置中重新准备 Python 环境。"
        ),
    },
}


def validate_project_language(language_code: object) -> str:
    """Return an exact supported UI language or fail explicitly."""

    language = str(language_code or "").strip()
    if language not in PROJECT_LANGUAGE_CODES:
        raise ValueError(f"Unsupported project language: {language!r}")
    return language


def project_text(language_code: object, key: str) -> str:
    """Return a project-facing string without falling back to another language."""

    language = validate_project_language(language_code)
    try:
        return _PROJECT_TEXTS[language][key]
    except KeyError as exc:
        raise KeyError(f"Unknown project text key: {key!r}") from exc


def validate_project_text_catalogs() -> None:
    """Fail when one language is missing a key used by another language."""

    reference_keys = set(_PROJECT_TEXTS[PROJECT_LANGUAGE_CODES[0]])
    for language in PROJECT_LANGUAGE_CODES[1:]:
        language_keys = set(_PROJECT_TEXTS[language])
        if language_keys != reference_keys:
            missing = sorted(reference_keys - language_keys)
            extra = sorted(language_keys - reference_keys)
            raise ValueError(
                f"Project text catalog mismatch for {language}: "
                f"missing={missing}, extra={extra}"
            )


validate_project_text_catalogs()
