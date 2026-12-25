"""Versioned teaching metadata; methods, recipes and fixtures retain their owners."""
from PySide6.QtCore import QCoreApplication
from .catalog import EXERCISE


def step_content(exercise=EXERCISE):
    # Literal translate calls below are deliberately extractable by lupdate.
    content = {
        "unavailable": (
            QCoreApplication.translate("CVEdgesPractice", "Упражнение недоступно в этом режиме"),
            QCoreApplication.translate("CVPractice", "Операция {method} недоступна. Переключите программу в общий режим или выберите другое упражнение.").format(method=exercise.method_id),
            "",
        ),
        "attempt_done": (
            QCoreApplication.translate("CVEdgesPractice", "Самостоятельная попытка завершена"),
            QCoreApplication.translate("CVEdgesPractice", "Новый расчёт проверен, качество отмечено вами. Это самооценка одной попытки, а не автоматическое подтверждение освоения CV. Результат остаётся в обычном проекте."),
            "",
        ),
        "source": (
            QCoreApplication.translate("CVEdgesPractice", "Откройте изображение"),
            QCoreApplication.translate("CVEdgesPractice", "Цель: выделить полезные границы объекта и уменьшить лишние детали. Откройте свой кадр или учебный пример Camera."),
            "canvas",
        ),
        "roi": (
            QCoreApplication.translate("CVEdgesPractice", "Выделите область объекта"),
            QCoreApplication.translate("CVEdgesPractice", "В палитре выберите «Создать → Элемент» и прямоугольник. Протяните рамку вокруг объекта, оставив немного фона. Можно выбрать уже созданный элемент."),
            "rectangle",
        ),
        "method": (
            QCoreApplication.translate("CVEdgesPractice", "Выберите поиск границ"),
            QCoreApplication.translate("CVEdgesPractice", "Выберите операцию Edges (Canny). Обрабатывайте выделенную область; режим для всего изображения должен быть выключен."),
            "method",
        ),
        "calculate": (
            QCoreApplication.translate("CVEdgesPractice", "Получите актуальный результат"),
            QCoreApplication.translate("CVPractice", "Нажмите «Пересчитать и сохранить». Проверьте маску в предпросмотре. После изменения области или параметров нужен новый расчёт."),
            "calculate",
        ),
        "compare": (
            QCoreApplication.translate("CVEdgesPractice", "Сравните действие порогов"),
            QCoreApplication.translate("CVEdgesPractice", "Измените нижний или верхний порог и пересчитайте. Если границы не изменились, попробуйте заметнее изменить порог. Цель — увидеть эффект, а не повторить определённые числа."),
            "threshold",
        ),
        "review": (
            QCoreApplication.translate("CVEdgesPractice", "Оцените границы"),
            QCoreApplication.translate("CVEdgesPractice", "Сравните два реальных результата. Сохранился ли нужный контур? Стало ли меньше лишних деталей на фоне? При необходимости измените параметры и пересчитайте ещё раз."),
            "preview",
        ),
        "complete": (
            QCoreApplication.translate("CVEdgesPractice", "Попробуйте самостоятельно"),
            QCoreApplication.translate("CVEdgesPractice", "Теперь найдите границы другого объекта на изображении Coffee или на своём новом кадре. В самостоятельной попытке останется только цель, без пошаговых подсказок."),
            "",
        ),
        "changed": (
            QCoreApplication.translate("CVEdgesPractice", "Контекст упражнения изменился"),
            QCoreApplication.translate("CVEdgesPractice", "Открыт другой проект или источник. Продолжите упражнение с ним либо закройте помощь. Выполненные действия остаются в документе."),
            "",
        ),
        "independent": (
            QCoreApplication.translate("CVEdgesPractice", "Самостоятельная попытка"),
            QCoreApplication.translate("CVEdgesPractice", "На другом изображении выделите объект и получите его границы без лишних деталей фона. Когда результат устроит, отметьте два признака качества и завершите попытку. Можно вернуться к помощи; попытка будет отмечена как выполненная с подсказками."),
            "",
        ),
    }
    if exercise.method_id == "Color":
        content.update(
            source=(QCoreApplication.translate("CVEdgesPractice", "Откройте изображение"),
                    QCoreApplication.translate("CVPractice", "Цель: отделить цветную область от светлого фона. Откройте Coffee или свой цветной кадр."), "canvas"),
            method=(QCoreApplication.translate("CVPractice", "Выберите выделение по цвету"),
                    QCoreApplication.translate("CVPractice", "Выберите операцию Color (HSV) для выделенной области. Начните с диапазона H от 0 до 40: он охватывает тёплые оттенки Coffee."), "method"),
            compare=(QCoreApplication.translate("CVPractice", "Отделите цвет от серого фона"),
                     QCoreApplication.translate("CVPractice", "Увеличьте S min и пересчитайте. Посмотрите, какие светлые и серые участки исчезли из маски. Если изменений нет, измените границу диапазона заметнее."), "threshold"),
            review=(QCoreApplication.translate("CVPractice", "Оцените цветовую маску"),
                    QCoreApplication.translate("CVPractice", "Сравните обе маски: сохранилась ли нужная цветная область и исключён ли лишний фон? При необходимости уточните H, S или V и пересчитайте."), "preview"),
            complete=(QCoreApplication.translate("CVEdgesPractice", "Попробуйте самостоятельно"),
                      QCoreApplication.translate("CVPractice", "Выделите рыжие участки на изображении Chelsea или цветной объект на своём новом кадре. Диапазон нужно подобрать заново."), ""),
            independent=(QCoreApplication.translate("CVEdgesPractice", "Самостоятельная попытка"),
                         QCoreApplication.translate("CVPractice", "На другом изображении получите маску выбранного цвета с минимумом лишнего фона. Оцените два признака качества. Возврат к помощи отмечается в истории попытки."), ""),
        )
    elif exercise.method_id == "AdaptiveThreshold":
        content.update(
            source=(QCoreApplication.translate("CVEdgesPractice", "Откройте изображение"),
                    QCoreApplication.translate("CVPractice", "Цель: отделить мелкие детали от неоднородного фона локальным порогом. Откройте Text или свой кадр с текстом."), "canvas"),
            method=(QCoreApplication.translate("CVPractice", "Выберите локальный порог"),
                    QCoreApplication.translate("CVPractice", "Выберите операцию Adaptive Threshold для выделенной области. Начните с Block size 11 и C 2."), "method"),
            compare=(QCoreApplication.translate("CVPractice", "Сравните размер окрестности"),
                     QCoreApplication.translate("CVPractice", "Измените Block size, например с 11 до 31, и пересчитайте. Сравните мелкие детали и фон. Затем можно уточнить C; полезный результат зависит от масштаба деталей."), "threshold"),
            review=(QCoreApplication.translate("CVPractice", "Оцените детали и фон"),
                    QCoreApplication.translate("CVPractice", "Сравните две маски. Буквы или другие нужные детали должны различаться, а пятна фона — не мешать. Если детали пропали или слились, измените окрестность или C."), "preview"),
            complete=(QCoreApplication.translate("CVEdgesPractice", "Попробуйте самостоятельно"),
                      QCoreApplication.translate("CVPractice", "Отделите деления и стрелки на Clock или детали на своём новом кадре. Подберите окрестность под их размер без пошаговых подсказок."), ""),
            independent=(QCoreApplication.translate("CVEdgesPractice", "Самостоятельная попытка"),
                         QCoreApplication.translate("CVPractice", "На другом изображении получите маску, в которой нужные мелкие детали различимы на фоне. Оцените два признака качества. Можно вернуться к помощи."), ""),
        )
    return content


def lesson_title(exercise):
    return {
        "Edges": QCoreApplication.translate("CVEdgesPractice", "Практика: область и границы"),
        "Color": QCoreApplication.translate("CVPractice", "Цвет: объект и фон"),
        "AdaptiveThreshold": QCoreApplication.translate("CVPractice", "Локальный порог: детали и фон"),
    }[exercise.method_id]


def rubric_labels(exercise):
    return {
        "Edges": (QCoreApplication.translate("CVEdgesPractice", "Нужный контур виден"),
                  QCoreApplication.translate("CVEdgesPractice", "Лишние детали фона не мешают")),
        "Color": (QCoreApplication.translate("CVPractice", "Нужная цветная область сохранена"),
                  QCoreApplication.translate("CVPractice", "Лишний фон исключён из маски")),
        "AdaptiveThreshold": (QCoreApplication.translate("CVPractice", "Нужные мелкие детали различимы"),
                              QCoreApplication.translate("CVEdgesPractice", "Лишние детали фона не мешают")),
    }[exercise.method_id]


def lesson_explanation(exercise):
    return {
        "Edges": QCoreApplication.translate("CVPractice", "Пороги Canny определяют, какие перепады яркости становятся границами. Более низкие пороги сохраняют слабые детали, но часто добавляют шум."),
        "Color": QCoreApplication.translate("CVPractice", "H задаёт оттенок, S — насыщенность, V — яркость. У серых и белых областей насыщенность мала, поэтому S min помогает исключить их. Белый цвет маски означает попадание в выбранный диапазон."),
        "AdaptiveThreshold": QCoreApplication.translate("CVPractice", "Block size задаёт нечётный размер локальной окрестности. C смещает порог относительно её яркости. Слишком маленькая окрестность может потерять широкие детали, слишком большая — включить пятна фона."),
    }[exercise.method_id]
