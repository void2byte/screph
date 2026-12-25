"""The flower lesson: how the project map on Canvas works and how to set its look."""
from PySide6.QtCore import QT_TRANSLATE_NOOP

from ..demo_scenes import scene

SCENARIO_ID = "demo.canvas-project-map"
TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Карта проекта на холсте")
INTRO = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проект из сорока снимков на одной карте: находим кадр, который забыли связать с остальными, доделываем его и настраиваем вид карты.")
INTRO_SPEECH = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Карта проекта в Скреп. Найдём снимок, который забыли связать с остальными, доделаем его и настроим вид карты.")
# The opening card speaks the language of the narration even where the interface has no translation of it.
CARDS = {
    "en-US": ("The project map on Canvas", "Forty photos of one project on a single map: find the frame that was not linked to the others, finish it, and set up how the map looks."),
    "zh-CN": ("画布上的项目地图", "一个项目的四十张照片都在一张地图上：找到忘了关联的那一帧，把它补完，再调整地图的外观。"),
}

SCENES = (
    scene("project", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проект из сорока снимков"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "На каждом снимке обведён цветок, рамка связана с образцом своего вида. По краям изображения лежат стопки соседних кадров."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В этом проекте сорок фотографий пяти видов цветов. На снимках обведены цветы, и почти каждый связан с образцом своего вида. На холсте сейчас образец подсолнуха, а у его краёв лежат стопки соседних кадров.")),
    scene("stacks", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Стопки соседних кадров"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Слева более ранние кадры, справа более поздние. Стопка раскрывается веером; «Развернуть ветку» выкладывает кадры рядом с изображением."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Слева собраны более ранние кадры, справа более поздние. Наведём указатель на стопку, и она раскроется веером. Любой снимок отсюда открывается щелчком. Кнопка «Развернуть ветку» выкладывает кадры рядом с изображением.")),
    scene("zoom_out", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "От снимка к карте"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Колесо мыши назад: вокруг снимка появляется карта проекта. На меньшем масштабе карта сама ведёт камеру."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Уменьшим изображение колесом мыши. Вокруг него проявляется карта проекта с соседними кадрами, рамками цветов и линиями связей. Отдалим ещё немного. Теперь камера принадлежит карте, и её можно свободно перемещать.")),
    scene("overview", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Перемещение по карте"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "«Вся сцена» показывает всё загруженное. Карту можно перетащить, мини-карта переносит камеру, мишень возвращает к открытому кадру."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Кнопка «Вся сцена» помещает в окно всё, что загружено на карту. Карту можно перетащить за пустое место. Мини-карта в углу показывает видимую часть, а щелчок по ней переносит камеру. Кнопка с мишенью возвращает к кадру, который открыт на холсте.")),
    scene("views", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Готовые представления"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "«Только кадры», «Монтаж и таймлайн», «Разметка и связи между кадрами» отбирают объекты для карты."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Список представлений отбирает объекты для карты. «Только кадры» убирает разметку. «Монтаж и таймлайн» показывает клипы, из которых собрана лента. Для нашей задачи подходит «Разметка и связи между кадрами».")),
    scene("find", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Найти пропущенный снимок"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Наведение на образец выделяет его связи. Линий шесть, у седьмого подсолнуха связи нет."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Наведём указатель на образец подсолнуха. Его связи выделились, остальные побледнели. К образцу ведут линии от шести снимков. У седьмого подсолнуха линии нет, его и пропустили при разметке.")),
    scene("enter", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Войти в кадр колесом"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Приближаем карточку колесом, и кадр открывается на холсте. Кнопка в шапке вписывает его целиком."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Подведём указатель к этому снимку и приблизим его колесом. Когда карточка становится достаточно крупной, кадр открывается на холсте. Кнопкой наверху впишем его целиком. Цветок на нём ещё не обведён.")),
    scene("markup", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Обвести цветок"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Инструмент «Прямоугольник» работает как обычно. Стрелки сдвигают рамку, Ctrl+Z отменяет лишний шаг."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выберем прямоугольник и обведём цветок. Рамки рисуются так же, как и без карты. Стрелками рамку можно сдвинуть точнее, а лишний шаг отменяет Контрол Зет.")),
    scene("link", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Связать кадры на карте"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Протягиваем линию от новой рамки к рамке образца. Связь хранится в проекте."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Снова отдалим изображение. Новая рамка уже есть на карте. Протянем от неё линию к рамке на образце. Связь создана, она хранится в проекте вместе с разметкой.")),
    scene("nodes", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Переставить и выбрать"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Кадр можно перетащить на удобное место. Щелчок по рамке на карте выбирает элемент на холсте."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Кадр на карте можно перетащить туда, где он удобнее. Щелчок по рамке выбирает этот элемент на холсте, и сразу открываются его свойства.")),
    scene("gear", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Окно «Вид карты»"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Без панели свойств карте больше места. Шестерёнка над холстом открывает настройки её вида."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Спрячем панель свойств, чтобы карте хватило места. Внешний вид карты настраивается в окне, которое открывает шестерёнка над холстом.")),
    scene("gear_links", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вид связей"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Форма, изгиб и толщина связей, бегущие стрелки направления."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сделаем связи прямыми, потом вернём дуги. Уменьшим изгиб и прибавим толщину, чтобы линии лучше читались. Бегущие стрелки показывают направление связи, флажок их отключает.")),
    scene("gear_layout", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Раскладка карты"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Слои по таймлайну, кольца вокруг центра, облака возле образца. Расстояние между узлами и «Упорядочить заново»."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Раскладка «Слои» ставит кадры в порядке таймлайна. «Кольца» размещают объекты вокруг центра карты. «Облака» собирают снимки возле их образца, вернёмся к ним. Раздвинем узлы, чтобы подписи не теснились. Кнопка «Упорядочить заново» забывает места, куда кадры перетащили вручную.")),
    scene("gear_nodes", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Миниатюры, подписи и глубина"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Размер миниатюр, подписи крупных узлов, перспектива или плоская карта."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Увеличим миниатюры, чтобы цветы были различимы издалека. Подписи можно оставить только у крупных узлов, а можно показывать по масштабу. В перспективе дальние объекты меньше и бледнее, а на плоской карте все одного масштаба.")),
    scene("gear_reach", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Охват карты"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сколько шагов от центра и сколько объектов показывает карта. Ореолы выделяют клипы."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вернём на карту клипы и остальные объекты. Для этого снова выберем в списке представление «Все объекты и связи». Охват определяет, какая часть проекта попадёт на карту. Один шаг оставляет только ближайших соседей. Восемь шагов и предел в двести пятьдесят шесть объектов показывают весь этот проект. Ореолы окрашивают облака в цвета клипов.")),
    scene("finish", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Все подсолнухи связаны"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "С образцом связаны семь снимков. Яркость карты вокруг изображения и «Сбросить» для исходного вида."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверим подсолнухи. Теперь с образцом связаны все семь снимков. Вернёмся к изображению и приглушим карту вокруг него, чтобы она не отвлекала от разметки. Эти настройки хранятся на вашем компьютере и не меняют проект. Кнопка «Сбросить» возвращает исходный вид.")),
)
