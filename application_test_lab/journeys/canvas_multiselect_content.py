"""Lines of one editing route; nothing is executed on import."""
from PySide6.QtCore import QT_TRANSLATE_NOOP

SCENARIO_ID = "demo.canvas-multiselect"
TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Несколько рамок: выбор, перемещение и отмена")
INTRO = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Исправляем две одинаково смещённые рамки одним перемещением. Собираем временный набор через Ctrl и Shift, оставляем третью рамку на месте и проверяем отмену и повтор изменения.")
DESCRIPTIONS = (
    ("source", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Две ошибки и одна правильная рамка"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В подготовленной разметке две верхние рамки смещены влево и вверх. Нижняя уже совпадает с деталью. Исправим только верхние: исходное изображение и третью рамку менять не нужно.")),
    ("select", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Собрать временный набор"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "С зажатым Ctrl выбираем первую рамку, с Shift добавляем вторую. Повторный Shift-клик не убирает уже выбранный объект. Подсветка набора показывает, какие рамки получат общее действие.")),
    ("toggle", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Исключить и вернуть объект"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Ctrl-клик по второй рамке исключает её из набора, но не удаляет из проекта. Ещё один Ctrl-клик возвращает её. Перед перемещением проверяем, что выбраны обе верхние рамки, а нижняя не выбрана.")),
    ("move", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сместить только выбранные рамки"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Тянем внутри первой выбранной рамки вправо и вниз. Обе рамки перемещаются вместе, расстояние между ними сохраняется. Отпускаем мышь и подтверждаем перенос. Верхние рамки должны совпасть с деталями, нижняя — остаться на месте.")),
    ("undo", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Отменить общее перемещение"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Курсор остаётся на Canvas. Нажимаем Ctrl+Z: одно перемещение отменяется для обеих рамок сразу. Проверяем возвращение к прежним положениям, а не исчезновение объектов.")),
    ("redo", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Повторить исправление"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Ctrl+Shift+Z повторяет исправление. Обе верхние рамки снова совпадают с деталями. Проверяем третью рамку и исходные пиксели: ни отмена, ни повтор не должны их изменять.")),
    ("single", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вернуться к одному объекту"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Обычный клик без модификаторов выбирает одну рамку и очищает временный набор. Теперь свойства относятся к одному объекту. Сам набор не создал новую группу или контейнер: в проекте остаются три отдельные рамки.")),
)
