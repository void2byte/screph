"""Russian screenplay: one causal change, two real runs, explicit save gate."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ..demo_scenes import scene

SCENARIO_ID = "demo.sequence-scene-boundaries"
TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Границы сцен: найти пропущенный переход")
INTRO = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "На серии из тринадцати кадров проверяем два перехода, меняем минимальный интервал и сравниваем результаты. Сохраняем сравнение, чтобы вернуться к нему и его настройкам.")
INTRO_SPEECH = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В этой короткой серии пристань сменяется ночным пейзажем, затем появляются горы. Найдём оба перехода и разберёмся, почему одна настройка скрывает второй. Сравним два запуска на тех же кадрах и проверим сохранение эксперимента.")

SCENES = (
    scene("scene_source", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Три сцены, два перехода"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Загружаем 13 изображений в Capture. Новые сцены начинаются с кадров 5 и 10. Это заранее заданный монтаж учебной серии."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем тринадцать изображений в Capture. На пятом кадре начинается ночь, на десятом появляются горы. Эти два перехода заданы самим монтажом. Будем проверять результат по ним.")),
    scene("scene_project", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохранить исходный проект"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сначала сохраняем проект с источником. Последующие запуски будут относиться к этому проекту."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохраним проект до обработки. Так оба запуска получат одну и ту же привязку к проекту. Учебные изображения лежат рядом с результатами этого показа.")),
    scene("scene_configure", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Порог и интервал между сценами"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбираем Native Scene Difference для всех 13 кадров. Порог — 0,35; минимальный интервал — 8 кадров."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В последовательностях выберем Native Scene Difference. Операция сравнивает соседние кадры. Порог оставим равным тридцати пяти сотым, а минимальный интервал зададим в восемь кадров. Обработаем всю серию.")),
    scene("scene_baseline", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запуск A: второй переход пропущен"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запуск A отмечает первый переход. На втором заметен скачок различия, но новая граница подавлена минимальным интервалом."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запустим обработку и дождёмся результата. Первый переход найден. На втором график тоже показывает резкое различие кадров, но новой границы нет: после предыдущей прошло только пять кадров, а мы разрешили не меньше восьми.")),
    scene("scene_navigation", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "От результата к исходному кадру"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбираем переход в таблице кадров и на графике. Capture показывает соответствующие изображения; индексы результата 4 и 9 соответствуют номерам 5 и 10."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выберем первый переход в таблице кадров, затем второй на графике. Исходное изображение меняется вместе с выбором. В результате отсчёт начинается с нуля, поэтому четвёртый и девятый индексы — это пятый и десятый кадры в Capture.")),
    scene("scene_candidate", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запуск B: изменить только интервал"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Закрепляем A. Меняем только минимальный интервал: 8 → 3. Запуск B на тех же кадрах отмечает оба перехода."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Закрепим первый запуск для сравнения. Уменьшим только минимальный интервал с восьми до трёх кадров и повторим обработку. Дождёмся результата: теперь отмечены оба перехода. Порог и исходные изображения остались прежними.")),
    scene("scene_compare", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сравнить один и тот же переход"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сравниваем A и B на втором переходе. Вход одинаковый; различается решение о границе сцены."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем сравнение на втором переходе. Оба результата относятся к одному исходному кадру и к одной серии. Величина различия кадров не изменилась, а решение о новой границе изменилось. Это и есть эффект выбранного интервала.")),
    scene("scene_experiment", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вернуться к сохранённому сравнению"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохраняем эксперимент и проект. После повторного открытия проверяем оба результата и выбранные настройки."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохраним эксперимент и проект. Затем откроем его снова и вернёмся к сравнению. Проверим оба результата и настройку минимального интервала. Так удачный вариант можно будет продолжить позже.")),
)
