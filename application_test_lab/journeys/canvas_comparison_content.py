"""Comparison lines: one input, a separate mask and on-screen-only inversion."""
from PySide6.QtCore import QT_TRANSLATE_NOOP

SCENARIO_ID = "demo.canvas-comparison"
TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Исходник и маска: сравнение в двух окнах")
INTRO = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем два окна просмотра одной детали, вычисляем Canny только для правого и сравниваем границы с исходником. Проверяем, почему инверсия показа не изменяет маску и не создаёт разметку.")

DESCRIPTIONS = (
    ("source", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Деталь до обработки"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "На изображении деталь с отверстиями и внутренними линиями. Для поиска её формы нужны границы. Сначала оставим исходник перед глазами, чтобы затем заметить потерянные детали или лишние линии маски.")),
    ("split", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Два окна одного изображения"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В меню расположения выбираем два окна слева и справа. Пока оба показывают один исходник. Это не два проекта: каждое окно выбирает своё содержимое для просмотра.")),
    ("configure", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Обработка только правого окна"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем настройки правого окна, вкладку «Обработка», и создаём рабочее представление. Выбираем Canny. Здесь обрабатывается всё изображение этого представления, а левый исходник остаётся неизменным.")),
    ("calculate", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вычислить, а не только настроить"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задаём пороги 45 и 135, сглаживание 3 и нажимаем «Обновить». Новую маску можно оценивать только после окончания расчёта. Изменённые поля сами по себе ещё не являются результатом.")),
    ("compare", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Исходник слева, маска справа"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Справа появилась вычисленная маска. Сравните внешний контур, отверстия и внутренние линии с деталью слева. Белые линии обозначают границы, а не заполненную форму объекта. Элементы разметки от этого расчёта не появились.")),
    ("invert", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Инверсия — только способ просмотра"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В настройках правого окна выбираем показ «Инверсия». Чёрный и белый меняются местами только на экране. Параметры Canny и данные вычисленной маски остаются прежними; новый расчёт не запускается.")),
    ("restore", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вернуть показ вычисленной маски"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Возвращаем показ «Результат»: справа снова белые границы на чёрном фоне. Сравниваем оба окна перед закрытием. Вернулись к показу той же маски, а не выполнили Canny повторно.")),
    ("close", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Закрыть только дополнительное окно"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Закрываем правое окно просмотра. Слева остаётся исходное изображение: его пиксели и разметка не изменены. Для повторения на своём изображении выберите нужное представление, настройте обработку и отдельно обновите результат.")),
)
