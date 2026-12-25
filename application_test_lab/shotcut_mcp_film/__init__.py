"""Opt-in fixture for the Russian Codex/MCP/Shotcut film."""

SCENARIO_ID = "experimental.shotcut-mcp-workflow"
STAGE_IDS = ("codex_request", "create_region", "cv_results", "save_project", "sdk")


def story():
    """One finite, repository-owned source for phases and exact narration."""
    from hashlib import sha256
    import json
    from pathlib import Path
    raw = Path(__file__).with_name("story.json").read_bytes()
    if len(raw) > 64_000:
        raise ValueError("Shotcut MCP story exceeds its document budget")
    document = json.loads(raw)
    if (document.get("format") != "screph.shotcut-mcp-film.v1"
            or document.get("locale") != "ru-RU"
            or tuple(scene["id"] for scene in document["scenes"]) != STAGE_IDS):
        raise ValueError("Shotcut MCP story differs from its finite scene protocol")
    for scene in document["scenes"]:
        if any(not isinstance(scene.get(key), str) or not scene[key].strip()
               for key in ("title", "screenText", "speech")):
            raise ValueError("Every Shotcut MCP scene needs visible and spoken text")
    return document, sha256(raw).hexdigest()


def definitions():
    import os
    if os.environ.get("SCREPH_SHOTCUT_MCP_FILM") != "1":
        return ()
    from PySide6.QtCore import QCoreApplication as Q
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter as P
    return (ScenarioDefinition(
        SCENARIO_ID, "External", Q.translate("ApplicationTestLabCatalog", "Codex и MCP: проект Shotcut"),
        Q.translate("ApplicationTestLabCatalog", "Работа внешнего агента с редактируемым проектом через штатный MCP."),
        3600, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(
            P("project_path", "Рабочая копия проекта", "text", "", maximum=4096),
            P("project_sha256", "SHA-256 проекта", "text", "", maximum=64),
            P("tesseract_path", "Tesseract", "text", "", maximum=4096),
            P("record_video", "Запись", "bool", False),
            P("manual_temporal", Q.translate("ApplicationTestLabCatalog", "Ручные действия для временной записи"), "bool", False),
            P("manual_platform", Q.translate("ApplicationTestLabCatalog", "Платформа изолированного показа"),
              "choice", "offscreen", choices=("offscreen", "windows")),
            P("narration_asset_root", Q.translate("ApplicationTestLabCatalog", "Каталог озвучки"),
              "text", "", maximum=4096),
            P("narration_enabled", Q.translate("ApplicationTestLabCatalog", "Озвучка"), "bool", False),
            P("narration_locale", Q.translate("ApplicationTestLabCatalog", "Язык озвучки"),
              "text", "ru-RU", maximum=16),
            P("show_hints", Q.translate("ApplicationTestLabCatalog", "Текстовые подсказки"), "bool", False),
            P("screenshots", "Снимки", "bool", True),
            P("step_delay_ms", "Интервал проверки", "int", 50, minimum=10, maximum=1000),
        )),)


def create(context, parameters, parent=None):
    if not definitions():
        raise ValueError("Shotcut MCP experiment is not enabled")
    from .execution import create_execution
    values = {item.name: item.default for item in definitions()[0].parameters}
    values.update(parameters)
    return create_execution(context, values, parent)
