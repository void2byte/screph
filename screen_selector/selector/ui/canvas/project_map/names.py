"""Words the map uses for CV methods and for the states of its nodes."""

from __future__ import annotations

from collections import defaultdict

from PySide6.QtCore import QCoreApplication

from learning_workspace.run_states import run_state_label
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.registry import get_all_methods
from screen_selector.cv.panel.method_catalog import method_title
from screen_selector.program_mode_presentation import program_mode_display_name


class MethodTitles:
    """CV methods as the CV panel names them, told apart where two share a title.

    The registry holds every method by the time a project has one assigned. Titles are read from
    it once and again after a change of language.
    """

    def __init__(self):
        self._titles: dict[str, str] = {}

    def clear(self):
        self._titles.clear()

    def __call__(self, name: str) -> str:
        if not self._titles:
            self._titles.update(_registered_titles())
        if name not in self._titles:
            self._titles[name] = _saved_title(name) or name
        return self._titles[name]


def _registered_titles() -> dict[str, str]:
    titles, modes, same = {}, defaultdict(set), defaultdict(set)
    for mode in AppMode:
        for method in get_all_methods(cv_mode=mode):
            titles[method.name] = method_title(method)
            modes[method.name].add(mode.value)
            same[titles[method.name]].add(method.name)
    for title, names in same.items():
        for name in names:
            others = [modes[other] for other in names if other != name]
            if any(modes[name] & other for other in others):
                if name.strip("_") != title:
                    titles[name] = f"{title} ({name.strip('_')})"
            elif others and len(modes[name]) == 1:   # the variant of one program mode
                titles[name] = f"{title} ({program_mode_display_name(*modes[name])})"
    return titles


def _saved_title(name: str) -> str:
    """A method the user saved from code or from a request to AI has a title of its own."""
    from screen_selector.cv.pipeline.artifact_repository import NamedPipelineRepositoryError
    from screen_selector.cv.programmable.library import PRESET_PREFIX, ProgrammableOperationLibrary

    if not name.startswith(PRESET_PREFIX):
        return ""
    try:
        return ProgrammableOperationLibrary().load(name).title
    except (ValueError, NamedPipelineRepositoryError, OSError):   # deleted, or saved on another machine
        return (QCoreApplication.translate("CustomCVMethod", "Код Python") if ":python_code:" in name
                else QCoreApplication.translate("CustomCVMethod", "Запрос к ИИ"))


def tracking_state_label(state: str) -> str:
    return {
        "tracked": QCoreApplication.translate("CanvasMapLayer", "объект виден"),
        "occluded": QCoreApplication.translate("CanvasMapLayer", "перекрыт"),
        "lost": QCoreApplication.translate("CanvasMapLayer", "потерян"),
        "outside": QCoreApplication.translate("CanvasMapLayer", "вне кадра"),
    }.get(state, state)


def state_label(node) -> str:
    """The state of a node in words, empty for the usual one."""
    if node.ref.kind == "training_run":
        return run_state_label(node.state)
    return {
        ("clip", "historical"): QCoreApplication.translate("CanvasMapLayer", "нет на таймлайне"),
        ("track", "historical"): QCoreApplication.translate("CanvasMapLayer", "заменён другим треком"),
        ("observation", "confirmed"): QCoreApplication.translate("CanvasMapLayer", "подтверждено"),
        ("observation", "orphaned"): QCoreApplication.translate(
            "CanvasMapLayer", "подтверждённый элемент удалён или изменён"),
        ("observation", "manual"): QCoreApplication.translate("CanvasMapLayer", "отмечено вручную"),
        ("observation", "cv_candidate"): QCoreApplication.translate("CanvasMapLayer", "найдено CV, не подтверждено"),
        ("observation", "interpolation"): QCoreApplication.translate("CanvasMapLayer", "между отмеченными кадрами"),
        ("trained_model", "active"): QCoreApplication.translate("CanvasMapLayer", "активная"),
        ("trained_model", "published"): QCoreApplication.translate("CanvasMapLayer", "выпущена"),
    }.get((node.ref.kind, node.state), "")
