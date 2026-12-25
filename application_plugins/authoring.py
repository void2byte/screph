"""Create external personal workspaces with the installed, verified CDK."""
from __future__ import annotations
import json
from pathlib import Path
import shutil

from . import cdk
from .authoring_text import cdk_guide, documents, draft_text, normalize_locale
from .manifest import FORMAT, IDENTIFIER, checked_root, read_manifest


def default_plugins_root() -> Path:
    return Path.home() / "ScrephPlugins"


def _template(plugin_id, title, host):
    if host == "mode":
        return ('from mode_plugins.api import PluginSpec, PluginHandle\n\n'
                'def install(host):\n'
                '    from PySide6.QtWidgets import QLabel\n'
                f'    host.add_widget(QLabel({title!r}, host.parent), slot="cv.workspace")\n'
                '    return PluginHandle()\n\n'
                'def plugin():\n'
                f'    return PluginSpec(id={plugin_id!r}, mode="gui_automation", context={plugin_id!r}, '
                f'title={title!r}, install=install)\n')
    slot = {"application": "application.workspace", "code": "code.panel", "workspace": "workspace.panel"}[host]
    return ('from application_plugins import PluginContribution, PluginHandle\n\n'
            'def install(host):\n'
            '    from PySide6.QtWidgets import QLabel\n'
            f'    host.add_widget(QLabel({title!r}, host.parent), slot={slot!r})\n'
            '    return PluginHandle()\n\n'
            'def plugin():\n'
            f'    return PluginContribution(id={plugin_id!r}, title={title!r}, install=install)\n')


def prepare_authoring(*, plugin_id, title, objective, host="code", locale="ru-RU") -> dict:
    """Create only a NEW folder. Does not connect, import, submit or run a plugin."""
    locale = normalize_locale(locale)
    if (not isinstance(plugin_id, str) or not IDENTIFIER.fullmatch(plugin_id)
            or plugin_id.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL",
                *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
            or plugin_id.endswith(".")):
        raise ValueError("plugin_identity_invalid")
    if not isinstance(title, str) or not title.strip() or len(title) > 160:
        raise ValueError("plugin_title_invalid")
    if not isinstance(objective, str) or not objective.strip() or len(objective) > 32000:
        raise ValueError("plugin_objective_invalid")
    if host not in {"code", "application", "mode", "workspace"}:
        raise ValueError("plugin_host_kind_invalid")
    base = default_plugins_root().expanduser().absolute()
    for part in (base, *base.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ValueError("plugin_symlink_root")
    base.mkdir(parents=True, exist_ok=True)
    root = base / plugin_id
    root.mkdir(exist_ok=False)
    try:
        receipt = cdk.export_for_agent(root / "cdk")
        package = root / "plugin_src"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "plugin.py").write_text(_template(plugin_id, title, host), encoding="utf-8")
        manifest = {"format": FORMAT, "id": plugin_id, "title": title, "api_version": 1,
                    "entry_points": {host: "plugin_src.plugin:plugin"}}
        (root / "screph-plugin.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if locale == "ru-RU":
            (root / "README.md").write_text(
                f"# {title}\n\nЛичный плагин Screph. Контракт: `cdk/START_HERE.md` и `cdk/contract.json`.\n\n"
                "Откройте `UI_TASK.md` в Screph Code. Агент готовит изменения по вашему запросу; "
                "задание не отправляется автоматически. После проверки подключите эту папку "
                "через «Расширения…» и перезапустите Screph. Подключение разрешает исполнение "
                "локального Python с правами программы. pip и сеть для подключения не нужны.\n",
                encoding="utf-8")
            (root / "AGENTS.md").write_text(
                "# Правила личного плагина\n\n"
                "Читайте `UI_TASK.md` и поставленный `cdk/contract.json`. Используйте только "
                "доступные public/host contracts; owner_spi не является внешним API. "
                "Не ищите и не требуйте исходники Screph. Не меняйте среду, не устанавливайте "
                "пакеты, не используйте сеть и не подключайте/запускайте плагин автоматически. "
                "Не изменяйте Python sys.path. Внутри пакета используйте относительные imports. "
                "Qt UI принадлежит GUI thread; фоновые задачи отменяются и завершаются через "
                "PluginHandle перед удалением UI. Проверяйте доступные slots/services host.describe().\n",
                encoding="utf-8")
            (root / "UI_TASK.md").write_text(
                f"# Задача: {title}\n\nТип: Работа с кодом\nПлагин: `{plugin_id}`\n"
                f"Host: `{host}`\n\n{objective.strip()}\n\n"
                "Работайте только в этой личной папке. Прочитайте AGENTS.md, затем CDK. "
                "Шаблон уже реализует минимальный QWidget contribution; расширьте его по задаче. "
                "Отдельно укажите проверенные возможности и отсутствующие contracts. "
                "Не запускайте реальные действия без отдельного указания пользователя.\n",
                encoding="utf-8")
        else:
            for name, content in documents(locale, title=title, plugin_id=plugin_id,
                                           objective=objective, host=host).items():
                (root / name).write_text(content, encoding="utf-8")
        (root / "CDK_GUIDE.md").write_text(cdk_guide(locale), encoding="utf-8")
        (root / "authoring.json").write_text(json.dumps(
            {"format": "screph.plugin-authoring.v1", "locale": locale}, indent=2) + "\n", encoding="utf-8")
        read_manifest(root)
    except Exception:
        # Only the new directory reserved by this call can be removed.
        if (root.resolve().parent == base.resolve() and not root.is_symlink()
                and not (hasattr(root, "is_junction") and root.is_junction())):
            shutil.rmtree(root)
        raise
    return {"path": str(root.resolve()), "state": "prepared", "code_task": "UI_TASK.md",
            "cdk_root": receipt["path"], "connected": False}


def authoring_draft(path) -> dict:
    """Filesystem-only stage, suitable for an owner worker before GUI delivery."""
    root = checked_root(path)
    read_manifest(root)
    metadata = root / "authoring.json"
    locale = "ru-RU"
    if metadata.exists():
        with metadata.open("rb") as stream:
            raw = stream.read(1025)
        if len(raw) > 1024:
            raise ValueError("plugin_authoring_metadata_too_large")
        def unique_pairs(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError("plugin_authoring_metadata_invalid")
                value[key] = item
            return value
        value = json.loads(raw, object_pairs_hook=unique_pairs)
        if (not isinstance(value, dict) or set(value) != {"format", "locale"}
                or value["format"] != "screph.plugin-authoring.v1"):
            raise ValueError("plugin_authoring_metadata_invalid")
        locale = normalize_locale(value["locale"])
    task = root / "UI_TASK.md"
    message = draft_text(locale)
    if task.is_file():
        if task.stat().st_size > 128000:
            raise ValueError("plugin_authoring_task_too_large")
        message = draft_text(locale, task.read_text(encoding="utf-8"))
    return {"path": str(root), "message": message}


def open_authoring_draft(draft, *, settings_manager=None) -> dict:
    """GUI-thread delivery of a prepared local draft. Never submits a task."""
    from ide_interaction.codegen import open_codegen_plugin_task
    receipt = open_codegen_plugin_task(draft["path"], draft["message"], settings_manager=settings_manager)
    return {**receipt, "path": draft["path"], "task_submitted": False}


__all__ = ["prepare_authoring", "authoring_draft", "open_authoring_draft", "default_plugins_root"]
