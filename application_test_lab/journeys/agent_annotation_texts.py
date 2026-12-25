"""Lines of the external route and its audio catalog: one source."""
from PySide6.QtCore import QT_TRANSLATE_NOOP


def line(title, text):
    return title, text


DESCRIPTIONS = {
    "images": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Две фотографии вместо одного образца"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Размечаем людей и велосипеды на двух фотографиях. Загружаем оба изображения и выбираем их на таймлайне. Для этого маршрута нужны настроенное подключение агента, модель с поддержкой изображений и разрешение на их передачу; это не поиск детали по готовому образцу.")),
    "task": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Задача агенту"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Просим создать датасет обнаружения с двумя классами и предложить рамки на обоих кадрах. В задаче уточняем частично перекрытые и обрезанные объекты. Перед выполнением проверим предложенные действия.")),
    "create": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Создание датасета"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Проверяем название датасета и два класса в предложении агента. Подтверждаем создание: это ещё не разметка изображений.")),
    "annotate": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Отправка двух выбранных кадров"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Проверяем, что выбраны два кадра таймлайна и нужная модель. Подтверждение запускает настоящий запрос с изображениями. Полученные рамки сначала поступят на просмотр, а не сразу в датасет.")),
    "review": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Подготовка просмотра рамок"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Открываем исходное изображение и предложения модели. Проверяем границы и класс каждого объекта. Изображения ещё не добавлены в датасет.")),
    "regions": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Рамки и классы на выбранном изображении"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Сопоставляем каждую рамку с объектом: не пропущена ли его часть и не включён ли лишний фон. Затем отмечаем предложение для переноса в датасет.")),
    "save": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Перенос выбранных предложений"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Применяем отмеченные предложения. В датасет должны попасть два изображения и показанные рамки. Принятие предложений не заменяет отдельный статус проверки качества разметки.")),
    "saved": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Что записано в датасет"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Два изображения и их рамки сохранены. У образцов остаётся статус «Нужна проверка»: мы приняли предложения, но не отметили разметку как окончательно подтверждённую.")),
    "usage": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Расход этого диалога"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Открываем статистику выполненных запросов текущего диалога. Счётчик показывает расход, а не количество успешно размеченных объектов.")),
    "statistics": line(QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Вход, выход и кэш"),
        QT_TRANSLATE_NOOP("AgentAnnotationDemo", "Рассматриваем входные, выходные и кэшированные токены. Неизвестная стоимость не означает бесплатный запрос; качество рамок проверялось отдельно на изображениях.")),
}
CLASS_TEXTS = (QT_TRANSLATE_NOOP("AgentAnnotationDemo", "человек"), QT_TRANSLATE_NOOP("AgentAnnotationDemo", "велосипед"))
