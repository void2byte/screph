"""Setup narration adjusted for the user's current, unchanged project."""

from dataclasses import replace

from PySide6.QtCore import QT_TRANSLATE_NOOP

from .setup_tour.content import SCENES


LIVE_SETUP_SCENES = tuple(
    replace(
        scene,
        narration=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog",
            "На изображении можно задать цель и сравнить результат с исходником: "
            "остался ли контур детали, исчез ли фон, читается ли нужный текст. "
            "Изменение параметров требует нового расчёта. Сохранённый результат "
            "и добавление объектов в разметку — отдельные действия. Здесь показываем "
            "элементы панели; сам подбор в этом обзоре не запускается."
        ),
    ) if scene.surface == "cv_work" else scene
    for scene in SCENES
)


__all__ = ["LIVE_SETUP_SCENES"]
