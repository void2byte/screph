"""A photographic project authored with geometry, features and history."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ..demo_scenes import scene

TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Монеты: от разметки к сохранённому проекту")
DESCRIPTION = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Создаём элемент и признак на фотографии монет, связываем их, проверяем Undo/Redo. Затем считаем круглые предметы и сохраняем проект с результатом обработки.")
INTRO_SPEECH = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Опишем монету элементом и признаком, свяжем их и проверим историю. Затем посчитаем монеты и сохраним проект с результатом обработки.")

SCENES = (
    scene("coins.source", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Фотография монет"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "На фотографии двенадцать монет. Начинаем с отдельного предмета и его признака."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем фотографию двенадцати монет. Сначала опишем отдельный предмет и его признак.")),
    scene("coins.agent", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "План работы с агентом"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Ранее записанный запрос и ответ агента: как разметить монету и проверить подсчёт."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Посмотрим запрос о разметке и подсчёте монет. Ответ агента получен заранее. Повторный показ не отправляет запрос.")),
    scene("coins.geometry", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Элемент по форме монеты"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбираем элемент и эллипс, обводим верхнюю левую монету."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выберем создание элемента и эллипс. Обведём верхнюю левую монету по её внешней границе.")),
    scene("coins.feature", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Признак предмета"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Прямоугольный признак описывает участок рельефа внутри монеты."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Теперь выберем признак и прямоугольник. Выделим участок рельефа внутри монеты.")),
    scene("coins.history", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Отмена и повтор разметки"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Отменяем создание признака и возвращаем его. Элемент монеты остаётся на месте."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Отменим создание признака и повторим действие. Проверим, что признак вернулся, а элемент монеты остался на месте.")),
    scene("coins.relation", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Связь элемента с признаком"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбираем монету, начинаем связь и указываем её признак. Связь появляется на Canvas и в информационной панели."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выберем монету и создадим связь с выделенным признаком. Так проект хранит не только рамки, но и их смысловую связь.")),
    scene("coins.region", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Область подсчёта"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Отдельная прямоугольная область охватывает все монеты."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Создадим отдельную область для подсчёта всех монет. Разметка одной монеты остаётся в проекте.")),
    scene("coins.configure", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Поиск окружностей"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задаём размеры монет и расстояние между центрами в операции поиска окружностей."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выберем поиск окружностей. Зададим радиусы монет и расстояние между центрами.")),
    scene("coins.first", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Первый расчёт"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сравниваем найденные окружности с двенадцатью монетами. Начальный порог допускает ложные срабатывания."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запустим обработку и сравним окружности с монетами. При начальном пороге остаются лишние окружности.")),
    scene("coins.adjust", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Уточнить подсчёт"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Повышаем порог подтверждения и повторяем расчёт."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Повысим порог подтверждения окружности. Повторим расчёт и проверим все двенадцать монет.")),
    scene("coins.result", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Результат у области"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Маска и сохранённая запись относятся к выбранной области. Диапазон радиусов рассчитан на масштаб этой фотографии."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Посмотрим маску и сохранённую запись у области. Для снимка с другим масштабом радиусы потребуется настроить заново.")),
    scene("coins.save", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохранить проект"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохраняем фотографию, элементы, признак, связь и результат обработки в проект."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохраним проект. В него войдут фотография, элементы, признак, связь и результат подсчёта. С этим проектом можно продолжить работу в коде.")),
    scene("coins.assets", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Артефакт признака"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Во вкладке Признаки выбираем фрагмент монеты, пересохраняем его артефакты и проверяем изображение."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем вкладку Признаки. Выберем созданный фрагмент монеты. Пересохраним его артефакты и посмотрим изображение и сведения о сохранённом файле.")),
)
