"""Conservative routing of presentations to working or educational windows."""
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from .demonstrations import DEMONSTRATIONS


CURRENT_WINDOW_DEMOS = frozenset({"demo.setup-models-accounts"})
_CURRENT_REASON = QT_TRANSLATE_NOOP(
    "DemonstrationPlayback", "Показ открывает разделы настроек и возвращает их прежнее расположение. Проект не изменяется.")
_EDUCATIONAL_REASON = QT_TRANSLATE_NOOP(
    "DemonstrationPlayback", "Показ использует учебные данные и изменяет состояние инструментов. Отдельное окно сохраняет вашу рабочую сессию.")
_OVERVIEW_REASON = QT_TRANSLATE_NOOP(
    "DemonstrationPlayback", "Показ загружает подготовленный проект и открывает его рабочую копию в Screph Code.")
_CAPTURE_REASON = QT_TRANSLATE_NOOP(
    "DemonstrationPlayback", "Показ меняет источник и содержимое таймлайна захвата. Ваша запись остаётся в рабочем окне.")
_EXECUTION_REASON = QT_TRANSLATE_NOOP(
    "DemonstrationPlayback", "Показ запускает обработку или агента и сохраняет результаты в учебной рабочей области.")


@dataclass(frozen=True)
class PlaybackRoute:
    scenario_id: str
    mode: str
    reason: str


def live_application():
    app = QCoreApplication.instance()
    return getattr(app, "_screph_controller", None)


def current_selector(application):
    if application is None:
        return None
    from screen_selector.selector.app import get_main_window_instance
    return get_main_window_instance()


def live_unavailable_reason(application, selector):
    from .live_navigation import LiveSetupNavigation
    available, reason = LiveSetupNavigation.availability(
        selector, getattr(application, "main_window", None))
    if not available:
        return reason
    capture = getattr(selector, "screen_capture_widget", None)
    if capture is not None and capture.is_recording():
        return QCoreApplication.translate('DemonstrationPlayback', "В рабочем окне идёт запись кадров.")
    jobs = getattr(getattr(getattr(selector, "cv_panel_widget", None), "context_ports", None), "jobs", None)
    if jobs is not None and jobs.is_running:
        return QCoreApplication.translate('DemonstrationPlayback', "В рабочем окне выполняется обработка изображения.")
    voice = getattr(getattr(application, "voice_session_runtime", None), "service", None)
    if voice is not None and voice.active_session_id is not None:
        return QCoreApplication.translate('DemonstrationPlayback', "В программе идёт голосовой ввод.")
    service = getattr(selector, "screenshot_service", None)
    if service is not None and service.is_screenshot_pending():
        return QCoreApplication.translate('DemonstrationPlayback', "В рабочем окне ещё подготавливается снимок.")
    if selector.frame_service.startup_pending:
        return QCoreApplication.translate('DemonstrationPlayback', "В рабочем окне ещё восстанавливается проект.")
    return ""


def playback_routes(ids, application=None):
    """Fail closed: new and unaudited catalog entries use an educational process."""
    known = {definition.scenario_id for definition in DEMONSTRATIONS}
    if not set(ids).issubset(known):
        raise ValueError("Unknown demonstration")
    selector = current_selector(application) if set(ids) & CURRENT_WINDOW_DEMOS else None
    result = []
    for scenario_id in ids:
        mode, reason = "isolated", _EDUCATIONAL_REASON
        if scenario_id in CURRENT_WINDOW_DEMOS:
            unavailable = live_unavailable_reason(application, selector)
            if not unavailable:
                mode, reason = "current", _CURRENT_REASON
            else:
                reason = QCoreApplication.translate('DemonstrationPlayback', "Для показа в текущей программе сейчас недоступна рабочая область: {reason}").format(reason=unavailable)
        elif scenario_id == "demo.program-overview":
            reason = _OVERVIEW_REASON
        elif scenario_id in {"demo.video-import", "demo.screen-capture", "demo.screen-capture-codex"}:
            reason = _CAPTURE_REASON
        elif scenario_id in {"demo.project-code", "demo.cv-ai-method", "demo.cv-code-method", "agent.annotation-demo.external"}:
            reason = _EXECUTION_REASON
        result.append(PlaybackRoute(scenario_id, mode, QCoreApplication.translate('DemonstrationPlayback', reason)))
    return tuple(result)


def route_groups(routes):
    """Keep catalog order while sharing one host for adjacent compatible routes."""
    groups = []
    for route in routes:
        if groups and groups[-1][0].mode == route.mode:
            groups[-1].append(route)
        else:
            groups.append([route])
    return tuple(tuple(group) for group in groups)
