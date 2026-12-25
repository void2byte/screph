"""Exact recorded source and a fresh photograph-processing execution."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ..demo_scenes import scene

TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Монеты: код и выполнение программы")
DESCRIPTION = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем записанный ответ агента и его Python-код в Screph Code, выполняем этот код в Запуске и проверке и сверяем таблицу, окружности и обработанную фотографию.")
INTRO_SPEECH = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Посмотрим ранее записанный запрос агенту и полученную программу подсчёта монет. Откроем её в Screph Code и выполним сейчас. Затем проверим таблицу, координаты найденных окружностей и фотографию с отметками.")

SCENES = (
    scene("applied-code.agent", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задача и записанный ответ агента"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В запросе указаны входная папка фотографий, область обработки, параметры поиска окружностей и форматы результата. Посмотрим ранее записанный ответ с Python-программой; во время показа новый запрос не отправляется."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Посмотрим задачу агенту и ранее записанный ответ с программой. В задаче заданы входная папка, область обработки, параметры поиска и форматы результата. Новый запрос при воспроизведении не отправляется.")),
    scene("applied-code.source", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Исходник в Screph Code"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем ровно Python-код из записанного ответа в редакторе Screph Code. Рядом находится исходная фотография монет. Код не исправляется перед выполнением."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем код из записанного ответа в Screph Code. В рабочей папке уже есть фотография монет. Перед выполнением исходник остаётся таким, каким его вернул агент.")),
    scene("applied-code.runtime", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выполнить программу"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запустим этот файл через цель «Конечный код» в Запуске и проверке. Дождёмся завершения процесса и проверим, что выполнена именно показанная версия программы."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем показанный файл в Запуске и проверке. Выполним программу через цель конечного кода, дождёмся завершения и сверим версию исходника с квитанцией запуска.")),
    scene("applied-code.json", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Количество и координаты"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Программа записала JSON с количеством монет и координатами окружностей в исходной фотографии. Сверим каждый центр и радиус с независимыми отметками; одного числа 12 для проверки недостаточно."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем JSON результата. В нём количество монет и координаты окружностей исходной фотографии. Проверим каждый центр и радиус по независимым отметкам. Одного числа двенадцать недостаточно.")),
    scene("applied-code.csv", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Таблица для дальнейшей работы"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем CSV с именем файла и количеством монет. Проверим согласованность таблицы и JSON; такой результат можно передать следующему шагу программы."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Посмотрим таблицу CSV с именем изображения и количеством монет. Сверим её с JSON. Таблицу можно использовать в следующем шаге программы.")),
    scene("applied-code.photo", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Фотография с найденными окружностями"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем обработанную фотографию через Захват. Окружности показывают найденные границы монет. В этом запуске проверяется обработка файлов; управление мышью и клавиатурой целевого приложения не выполняется."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем обработанную фотографию в Захвате. Сверим окружности с монетами на снимке. Этот запуск обрабатывает файлы; действий мышью или клавиатурой в целевом приложении здесь нет.")),
)
