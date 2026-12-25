"""Semantic structural SVG motion prototypes for the icon review tool.

Each animated frame is still SVG. The icon viewport never changes size; only
the geometry inside it is rearranged. Missing designs stay static instead of
falling back to arbitrary scale/rotation motion.
"""

from __future__ import annotations

from dataclasses import dataclass

from ui_common import icon_artwork as artwork


@dataclass(frozen=True, slots=True)
class StructuralMotionSpec:
    glyph: str
    description: str
    hover_ms: int = 260
    press_ms: int = 120


STRUCTURAL_MOTION: dict[str, StructuralMotionSpec] = {
    "training": StructuralMotionSpec(
        "training",
        "Слои сети расходятся, связи перестраиваются; нажатие сводит сигнал к выходу.",
        320,
        130,
    ),
    "dependencies": StructuralMotionSpec(
        "dependencies",
        "Модули расходятся в граф зависимостей; нажатие собирает ветви к центру.",
        300,
        130,
    ),
    "sliders": StructuralMotionSpec(
        "sliders",
        "Ползунки переходят в новую конфигурацию и фиксируются при нажатии.",
        280,
        110,
    ),
    "refresh": StructuralMotionSpec(
        "refresh",
        "Две части цикла перехватывают движение друг у друга, меняя разрыв контура.",
        300,
        120,
    ),
    "link": StructuralMotionSpec(
        "link",
        "Два звена сходятся и замыкают центральное соединение.",
        260,
        110,
    ),
    "unlink": StructuralMotionSpec(
        "unlink",
        "Звенья расходятся, а линия разрыва раскрывается между ними.",
        260,
        110,
    ),
    "lock": StructuralMotionSpec(
        "lock",
        "Дужка приподнимается при наведении и защёлкивается при нажатии.",
        260,
        100,
    ),
    "unlock": StructuralMotionSpec(
        "unlock",
        "Открытая дужка отходит дальше от корпуса и раскрывается при нажатии.",
        260,
        100,
    ),
    "detect": StructuralMotionSpec(
        "detect",
        "Углы рамки сходятся к объекту, а внутренняя область фокусируется.",
        280,
        110,
    ),
    "selector": StructuralMotionSpec(
        "selector",
        "Углы и перекрестие собираются вокруг точки выбора.",
        280,
        110,
    ),
    "account": StructuralMotionSpec("account", "Аватар поднимает голову и раскрывает плечи, как при входе в профиль."),
    "support": StructuralMotionSpec(
        "support",
        "Дуга гарнитуры раскрывается, амбушюры сходятся к голове, микрофон выдвигается к линии ответа.",
        300,
        120,
    ),
    "monitor": StructuralMotionSpec("monitor", "Экран раскрывает рабочую область, а подставка собирается под ним."),
    "llm_settings": StructuralMotionSpec(
        "llm_settings",
        "Узлы модели сходятся к центру, а параметры настройки перестраиваются на направляющих.",
        300,
        120,
    ),
    "ai_agent": StructuralMotionSpec(
        "ai_agent",
        "Корпус агента собирается, антенна поднимается, а искра активности раскрывается над ним.",
        300,
        120,
    ),
    "vision": StructuralMotionSpec("vision", "Зрачок фокусируется, а рамка компьютерного зрения подтягивается к цели."),
    "keyboard": StructuralMotionSpec("keyboard", "Клавиши перестраиваются в активный ряд и утапливаются при нажатии."),
    "code": StructuralMotionSpec("code", "Скобки раздвигаются и собирают строку кода в центре."),
    "mic": StructuralMotionSpec("mic", "Капсюль микрофона раскрывает волну сигнала и сжимается при записи."),
    "log": StructuralMotionSpec("log", "Строки журнала выстраиваются и подсвечивают текущую запись."),
    "book": StructuralMotionSpec("book", "Страницы раскрываются от корешка и сходятся к активной странице."),
    "activate": StructuralMotionSpec("activate", "Прицел сходится в центр и подтверждает активную точку."),
    "grid": StructuralMotionSpec("grid", "Ячейки меняют раскладку, показывая перестройку сетки."),
    "copy": StructuralMotionSpec("copy", "Листы расходятся и снова совмещаются как операция копирования."),
    "compare": StructuralMotionSpec("compare", "Половины кадра расходятся от линии сравнения и возвращаются к ней."),
    "line": StructuralMotionSpec("line", "Концы линии расходятся и фиксируют новый отрезок."),
    "undo": StructuralMotionSpec("undo", "Стрелка разворачивает траекторию назад к исходной точке."),
    "redo": StructuralMotionSpec("redo", "Стрелка протягивает траекторию вперёд к восстановленному состоянию."),
    "export": StructuralMotionSpec("export", "Стрелка проходит через границу контейнера и фиксируется снаружи."),
    "up": StructuralMotionSpec("up", "Шеврон собирается вверх из двух плеч."),
    "down": StructuralMotionSpec("down", "Шеврон собирается вниз из двух плеч."),
    "gallery": StructuralMotionSpec("gallery", "Карточки изображения расходятся веером и снова складываются в стопку."),
    "remove": StructuralMotionSpec("remove", "Минус сокращает содержимое рамки и схлопывает удаляемую область."),
    "edit": StructuralMotionSpec("edit", "Карандаш выдвигает наконечник к редактируемой точке."),
    "add_image": StructuralMotionSpec("add_image", "Изображение освобождает место, а знак добавления собирается рядом."),
    "new_file": StructuralMotionSpec("new_file", "Лист разворачивает угол и принимает знак нового документа."),
    "folder": StructuralMotionSpec("folder", "Крышка папки открывается, показывая доступ к содержимому."),
    "save": StructuralMotionSpec("save", "Верхний модуль диска опускается, а область сохранения фиксируется внутри."),
    "open_image": StructuralMotionSpec("open_image", "Папка открывается, а изображение поднимается из неё."),
    "update_image": StructuralMotionSpec("update_image", "Кадр изображения перестраивается к стрелке обновления."),
    "panel_left": StructuralMotionSpec("panel_left", "Левая панель раскрывается из края рабочей области."),
    "panel_right": StructuralMotionSpec("panel_right", "Правая панель раскрывается из края рабочей области."),
    "fit": StructuralMotionSpec("fit", "Внешние углы сходятся к содержимому и подгоняют его в рамку."),
    "layout": StructuralMotionSpec("layout", "Панели меняют пропорции и собираются в новую раскладку."),
    "reset": StructuralMotionSpec("reset", "Контур возврата собирается вокруг исходной позиции."),
    "minimap": StructuralMotionSpec("minimap", "Окно обзора перемещается по миникарте и центрируется."),
    "rectangle": StructuralMotionSpec("rectangle", "Углы прямоугольника раздвигаются из точки создания."),
    "ellipse": StructuralMotionSpec("ellipse", "Эллипс меняет оси, показывая интерактивное построение."),
    "polygon": StructuralMotionSpec("polygon", "Вершины полигона раздвигаются и замыкают контур."),
    "hierarchy": StructuralMotionSpec("hierarchy", "Дочерние узлы расходятся от родителя и собирают дерево."),
    "magnifier": StructuralMotionSpec("magnifier", "Линза фокусируется на детали, ручка смещается вслед за ней."),
    "fullscreen": StructuralMotionSpec("fullscreen", "Четыре угла раскрываются к границам полного экрана."),
    "mouse": StructuralMotionSpec("mouse", "Кнопки мыши разделяются, активная половина утапливается."),
    "click": StructuralMotionSpec("click", "Кнопка утапливается, а лучи клика расходятся от точки нажатия."),
    "scroll": StructuralMotionSpec("scroll", "Колесо и стрелки прокрутки проходят по вертикальному каналу."),
    "play": StructuralMotionSpec("play", "Треугольник раскрывается вперёд и собирается в точку старта."),
    "pause": StructuralMotionSpec("pause", "Две паузы расходятся и жёстко фиксируются при нажатии."),
    "stop": StructuralMotionSpec("stop", "Квадрат сжимается к центру и защёлкивается в стоп-состояние."),
    "record": StructuralMotionSpec("record", "Круг записи переходит в активное ядро и наружное кольцо."),
    "previous": StructuralMotionSpec("previous", "Треугольник подтягивается к границе предыдущего кадра."),
    "next": StructuralMotionSpec("next", "Треугольник подтягивается к границе следующего кадра."),
    "broadcast": StructuralMotionSpec("broadcast", "Дуги сигнала раскрываются от передатчика наружу."),
    "bell": StructuralMotionSpec("bell", "Колокол раскрывает юбку, а язычок смещается как при звонке."),
    "appearance": StructuralMotionSpec("appearance", "Области интерфейса меняют пропорции, показывая настройку внешнего вида."),
    "voice_settings": StructuralMotionSpec("voice_settings", "Полосы голоса превращаются в живую амплитуду."),
    "trash": StructuralMotionSpec("trash", "Крышка приподнимается, а содержимое корзины схлопывается вниз."),
    "settings": StructuralMotionSpec("settings", "Внутреннее колесо и внешние зубья расходятся как настройка механизма."),
    "arrow_right": StructuralMotionSpec("arrow_right", "Стрела собирает наконечник и протягивает направление вправо."),
    "attach": StructuralMotionSpec("attach", "Скрепка раскрывается и снова захватывает вложение."),
    "boundary_start": StructuralMotionSpec("boundary_start", "Маркер начала подтягивает кадр к левой границе."),
    "boundary_end": StructuralMotionSpec("boundary_end", "Маркер конца подтягивает кадр к правой границе."),
    "check": StructuralMotionSpec("check", "Две части галочки сходятся в точке подтверждения."),
    "clear_key": StructuralMotionSpec("clear_key", "Клавиша сдвигает крест к центру и стирает назначение."),
    "close": StructuralMotionSpec("close", "Плечи крестика сходятся и защёлкивают закрытие."),
    "cursor": StructuralMotionSpec("cursor", "Указатель вытягивает активный кончик к точке выбора."),
    "error": StructuralMotionSpec("error", "Крест ошибки собирается внутри предупреждающего кольца."),
    "event": StructuralMotionSpec("event", "Внутренняя точка события запускает расходящееся кольцо."),
    "external": StructuralMotionSpec("external", "Стрела выходит через открытый угол наружу."),
    "information": StructuralMotionSpec("information", "Точка информации переходит в активный штрих."),
    "key": StructuralMotionSpec("key", "Клавиша утапливается, а модификатор собирается рядом."),
    "lasso": StructuralMotionSpec("lasso", "Петля затягивается вокруг выбранной области."),
    "magnet": StructuralMotionSpec("magnet", "Полюса стягивают объект к центру магнита."),
    "move": StructuralMotionSpec("move", "Четыре направления раздвигаются от общего центра."),
    "plus": StructuralMotionSpec("plus", "Плечи знака добавления вырастают из центра."),
    "pointer_move": StructuralMotionSpec("pointer_move", "Указатель передаёт движение диагональной стрелке."),
    "question": StructuralMotionSpec("question", "Дуга вопроса сходится к точке ответа."),
    "release": StructuralMotionSpec("release", "Центральная связь размыкается и выпускает объект вверх."),
    "resize": StructuralMotionSpec("resize", "Диагональные маркеры расходятся, показывая изменение размера."),
    "seek_back": StructuralMotionSpec("seek_back", "Два кадра последовательно собираются в перемотку назад."),
    "seek_forward": StructuralMotionSpec("seek_forward", "Два кадра последовательно собираются в перемотку вперёд."),
    "send": StructuralMotionSpec("send", "Самолёт складывается по центральной линии и уходит вперёд."),
    "star": StructuralMotionSpec("star", "Лучевые вершины раскрываются вокруг активного центра."),
    "state": StructuralMotionSpec("state", "Ромб состояния перестраивает границу вокруг центрального узла."),
    "stream": StructuralMotionSpec("stream", "Кнопка воспроизведения выходит к краю потока внутри кольца."),
    "text": StructuralMotionSpec("text", "Текстовый штрих разворачивает перекладину и курсор ввода."),
    "timer": StructuralMotionSpec("timer", "Стрелка таймера проходит по циферблату, сохраняя корпус на месте."),
    "universal": StructuralMotionSpec("universal", "Курсор и универсальный маркер расходятся на два режима действия."),
    "volume": StructuralMotionSpec("volume", "Звуковые дуги расходятся от динамика и возвращаются внутрь."),
    "wait": StructuralMotionSpec("wait", "Песок пересыпается из верхней камеры песочных часов в нижнюю."),
    "warning": StructuralMotionSpec("warning", "Восклицательный знак собирается к точке внутри предупреждения."),
}


def structural_motion_spec(glyph: str) -> StructuralMotionSpec | None:
    return STRUCTURAL_MOTION.get(glyph)


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _lerp(start: float, end: float, progress: float) -> float:
    return start + (end - start) * progress


def _f(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text if text not in {"", "-0"} else "0"


def _attrs(**values) -> str:
    return " ".join(
        f'{name.replace("_", "-")}="{value}"'
        for name, value in values.items()
        if value is not None
    )


def _path(d: str, **attrs) -> str:
    suffix = _attrs(**attrs)
    return f'<path d="{d}"{(" " + suffix) if suffix else ""}/>'


def _rect(x: float, y: float, width: float, height: float, radius: float = 1.5, **attrs) -> str:
    suffix = _attrs(**attrs)
    return (
        f'<rect x="{_f(x)}" y="{_f(y)}" width="{_f(width)}" height="{_f(height)}" '
        f'rx="{_f(radius)}"{(" " + suffix) if suffix else ""}/>'
    )


def _circle(x: float, y: float, radius: float, **attrs) -> str:
    suffix = _attrs(**attrs)
    return (
        f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(radius)}"'
        f'{(" " + suffix) if suffix else ""}/>'
    )


def _line(x1: float, y1: float, x2: float, y2: float, **attrs) -> str:
    suffix = _attrs(**attrs)
    return (
        f'<line x1="{_f(x1)}" y1="{_f(y1)}" x2="{_f(x2)}" y2="{_f(y2)}"'
        f'{(" " + suffix) if suffix else ""}/>'
    )


def _frame(body: str, ink: str, size: int) -> bytes:
    stroke = 2 if size <= 18 else 1.8
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
        f'viewBox="0 0 24 24" fill="none" stroke="{ink}" stroke-width="{stroke}" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    ).encode("utf-8")


def _training(ink: str, accent: str, hover: float, press: float) -> str:
    base_inputs = ((3.0, 7.0), (3.0, 17.0))
    hover_inputs = ((3.0, 5.4), (3.0, 18.6))
    press_inputs = ((4.2, 8.0), (4.2, 16.0))
    base_hidden = ((12.0, 5.0), (12.0, 19.0))
    hover_hidden = ((10.8, 8.0), (13.2, 16.0))
    press_hidden = ((10.5, 10.0), (13.5, 14.0))

    def point(base, over, down):
        return (
            _lerp(_lerp(base[0], over[0], hover), down[0], press),
            _lerp(_lerp(base[1], over[1], hover), down[1], press),
        )

    inputs = tuple(point(base, over, down) for base, over, down in zip(base_inputs, hover_inputs, press_inputs))
    hidden = tuple(point(base, over, down) for base, over, down in zip(base_hidden, hover_hidden, press_hidden))
    output = point((21.0, 12.0), (21.4, 12.0), (19.7, 12.0))

    connections = "".join(_line(*left, *right) for left in inputs for right in hidden)
    connections += "".join(_line(*node, *output) for node in hidden)
    accent_connections = "".join(
        _line(*left, *right, stroke=accent, stroke_opacity=_f(0.72 * hover))
        for left in inputs
        for right in hidden
    )
    accent_connections += "".join(
        _line(*node, *output, stroke=accent, stroke_opacity=_f(0.72 * hover))
        for node in hidden
    )
    nodes = "".join(_circle(*node, 1.65, fill=ink, stroke="none") for node in (*inputs, *hidden))
    nodes += _circle(*output, 1.65 + 0.45 * press, fill=ink, stroke="none")
    nodes += _circle(*output, 1.15 + 0.5 * press, fill=accent, fill_opacity=_f(hover), stroke="none")
    return connections + accent_connections + nodes


def _dependencies(ink: str, accent: str, hover: float, press: float) -> str:
    top_y = _lerp(_lerp(3.0, 2.2, hover), 3.2, press)
    top_h = _lerp(_lerp(8.0, 7.0, hover), 7.6, press)
    left_x = _lerp(_lerp(2.0, 0.5, hover), 3.3, press)
    right_x = _lerp(_lerp(16.0, 17.5, hover), 14.7, press)
    child_y = _lerp(_lerp(17.0, 17.8, hover), 16.4, press)
    branch_y = _lerp(_lerp(14.0, 13.4, hover), 14.5, press)
    left_center = left_x + 3.0
    right_center = right_x + 3.0

    connectors = _path(
        f"M12 {_f(top_y + top_h)}V{_f(branch_y)}"
        f"M{_f(left_center)} {_f(branch_y)}H{_f(right_center)}"
        f"M{_f(left_center)} {_f(branch_y)}V{_f(child_y)}"
        f"M{_f(right_center)} {_f(branch_y)}V{_f(child_y)}"
    )
    accent_connectors = _path(
        f"M12 {_f(top_y + top_h)}V{_f(branch_y)}"
        f"M{_f(left_center)} {_f(branch_y)}H{_f(right_center)}",
        stroke=accent,
        stroke_opacity=_f(0.78 * hover),
    )
    top = _rect(7.0, top_y, 10.0, top_h, 2.0) + _path(f"M10 {_f(top_y + 4)}h4")
    children = _rect(left_x, child_y, 6.0, 4.0, 1.0) + _rect(right_x, child_y, 6.0, 4.0, 1.0)
    return connectors + accent_connectors + top + children


def _sliders(ink: str, accent: str, hover: float, press: float) -> str:
    base = (12.0, 16.0, 8.0)
    over = (17.0, 8.0, 14.0)
    down = (14.0, 10.0, 17.0)
    xs = tuple(_lerp(_lerp(a, b, hover), c, press) for a, b, c in zip(base, over, down))
    body = []
    for x, y in zip(xs, (6.0, 12.0, 18.0)):
        body.append(_path(f"M3 {_f(y)}H{_f(x - 2)}M{_f(x + 2)} {_f(y)}H21"))
        body.append(_circle(x, y, 2.0))
        body.append(_circle(x, y, 1.05, fill=accent, fill_opacity=_f(0.72 * hover), stroke="none"))
    return "".join(body)


def _refresh(ink: str, accent: str, hover: float, press: float) -> str:
    top_angle = 42.0 * hover + 18.0 * press
    bottom_angle = 20.0 * hover + 34.0 * press
    top = (
        '<g transform="rotate(' + _f(top_angle) + ' 12 12)">'
        + _path("M21 5v6h-6")
        + _path("M4 9a8 8 0 0 1 13-5l4 4")
        + "</g>"
    )
    bottom = (
        '<g transform="rotate(' + _f(bottom_angle) + ' 12 12)">'
        + _path("M3 19v-6h6")
        + _path("M3 16l4 4a8 8 0 0 0 13-5")
        + "</g>"
    )
    chase = _circle(12.0, 12.0, 1.1 + 0.3 * press, fill=accent, fill_opacity=_f(0.6 * hover), stroke="none")
    return top + bottom + chase


def _link(ink: str, accent: str, hover: float, press: float) -> str:
    shift = 1.15 * hover + 0.85 * press
    left = (
        f'<g transform="translate({_f(shift)} {_f(-shift)})">'
        + _path("M8 16l-1 1a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0")
        + "</g>"
    )
    right = (
        f'<g transform="translate({_f(-shift)} {_f(shift)})">'
        + _path("M16 8l1-1a4 4 0 0 1 6 6l-5 5a4 4 0 0 1-6 0")
        + "</g>"
    )
    connector = _path("M9 15l6-6")
    connector += _path("M9 15l6-6", stroke=accent, stroke_opacity=_f(0.85 * hover))
    return left + right + connector


def _unlink(ink: str, accent: str, hover: float, press: float) -> str:
    shift = 1.1 * hover + 0.8 * press
    left = (
        f'<g transform="translate({_f(-shift)} {_f(shift)})">'
        + _path("M7 14l-1 1a3 3 0 0 1-4-4l4-4a3 3 0 0 1 4 0")
        + "</g>"
    )
    right = (
        f'<g transform="translate({_f(shift)} {_f(-shift)})">'
        + _path("M17 10l1-1a3 3 0 0 1 4 4l-4 4a3 3 0 0 1-4 0")
        + "</g>"
    )
    gap = 1.8 * hover + 1.2 * press
    slash = _path(f"M3 3L{_f(12 - gap)} {_f(12 - gap)}")
    slash += _path(f"M{_f(12 + gap)} {_f(12 + gap)}L21 21")
    slash += _circle(12.0, 12.0, 0.75 + 0.25 * press, fill=accent, fill_opacity=_f(0.8 * hover), stroke="none")
    return left + right + slash


def _lock(glyph: str, ink: str, accent: str, hover: float, press: float) -> str:
    body = _rect(4.0, 11.0, 16.0, 11.0, 2.0) + _path("M12 15v3")
    if glyph == "lock":
        openness = hover * (1.0 - press)
        shackle = _path("M7 11V7a5 5 0 0 1 10 0v4")
        angle = -24.0 * openness
        lift = -0.75 * openness
    else:
        openness = hover + 0.75 * press
        shackle = _path("M7 11V7a5 5 0 0 1 10 0")
        angle = -14.0 * hover - 12.0 * press
        lift = -0.55 * openness
    moving = f'<g transform="translate(0 {_f(lift)}) rotate({_f(angle)} 7 11)">{shackle}</g>'
    accent_mark = _path("M12 15v3", stroke=accent, stroke_opacity=_f(0.75 * hover))
    return body + moving + accent_mark


def _corners(left: float, top: float, right: float, bottom: float, arm: float) -> str:
    return _path(
        f"M{_f(left)} {_f(top + arm)}V{_f(top)}H{_f(left + arm)}"
        f"M{_f(right - arm)} {_f(top)}H{_f(right)}V{_f(top + arm)}"
        f"M{_f(left)} {_f(bottom - arm)}V{_f(bottom)}H{_f(left + arm)}"
        f"M{_f(right - arm)} {_f(bottom)}H{_f(right)}V{_f(bottom - arm)}"
    )


def _detect(ink: str, accent: str, hover: float, press: float) -> str:
    inset = 2.0 * hover + 1.2 * press
    left = 3.0 + inset
    top = 3.0 + inset
    right = 21.0 - inset
    bottom = 21.0 - inset
    arm = max(2.0, 5.0 - 0.65 * inset)
    inner_inset = 1.45 * hover + 0.85 * press
    inner = _rect(8.0 + inner_inset, 8.0 + inner_inset, 8.0 - 2 * inner_inset, 8.0 - 2 * inner_inset, 1.5)
    target = _circle(12.0, 12.0, 0.8 + 0.35 * press, fill=accent, fill_opacity=_f(0.85 * hover), stroke="none")
    return _corners(left, top, right, bottom, arm) + inner + target


def _selector(ink: str, accent: str, hover: float, press: float) -> str:
    inset = 1.8 * hover + 1.2 * press
    left = 3.0 + inset
    top = 3.0 + inset
    right = 21.0 - inset
    bottom = 21.0 - inset
    arm = max(2.0, 5.0 - 0.6 * inset)
    reach = _lerp(_lerp(5.0, 3.6, hover), 2.2, press)
    cross = _path(
        f"M12 {_f(12 - reach)}V{_f(12 + reach)}"
        f"M{_f(12 - reach)} 12H{_f(12 + reach)}"
    )
    center = _circle(12.0, 12.0, 0.8 + 0.35 * press, fill=accent, fill_opacity=_f(0.72 * hover), stroke="none")
    return _corners(left, top, right, bottom, arm) + cross + center


def _navigation_semantic(glyph: str, ink: str, accent: str, hover: float, press: float) -> str:
    if glyph == "account":
        head_y = _lerp(_lerp(7.0, 5.9, hover), 7.0, press)
        head_r = _lerp(_lerp(4.0, 3.65, hover), 4.15, press)
        shoulder = _lerp(_lerp(8.0, 9.2, hover), 7.1, press)
        neck_y = _lerp(_lerp(19.0, 18.0, hover), 19.4, press)
        return _circle(12, head_y, head_r) + _path(
            f"M{_f(12 - shoulder)} 21v-2a{_f(shoulder)} {_f(shoulder)} 0 0 1 {_f(shoulder * 2)} 0v2"
            f"M12 {_f(head_y + head_r)}V{_f(neck_y)}",
            stroke=accent if hover > 0 else None,
            stroke_opacity=_f(0.45 * hover) if hover > 0 else None,
        )

    if glyph == "support":
        crown_y = _lerp(_lerp(12.0, 10.6, hover), 12.4, press)
        half = _lerp(_lerp(8.0, 8.8, hover), 7.2, press)
        cup_y = _lerp(_lerp(12.0, 11.4, hover), 12.5, press)
        cup_h = _lerp(_lerp(7.0, 8.0, hover), 6.2, press)
        mic_end_x = _lerp(_lerp(12.0, 10.4, hover), 12.8, press)
        mic_end_y = _lerp(_lerp(22.0, 21.0, hover), 22.2, press)
        return (
            _path(
                f"M{_f(12-half)} {_f(crown_y+1)}v-1a{_f(half)} {_f(half)} 0 0 1 {_f(half*2)} 0v1"
            )
            + _rect(12 - half - 1.0, cup_y, 4.0, cup_h, 2.0)
            + _rect(12 + half - 3.0, cup_y, 4.0, cup_h, 2.0)
            + _path(
                f"M{_f(12+half-3)} {_f(cup_y+cup_h)}"
                f"C{_f(12+half-3)} {_f(20.5+0.5*hover)} 15 {_f(mic_end_y)} {_f(mic_end_x)} {_f(mic_end_y)}"
            )
            + _circle(
                mic_end_x - 1.8,
                mic_end_y,
                0.8 + 0.25 * hover,
                fill=accent,
                fill_opacity=_f(0.9 * hover),
                stroke="none",
            )
        )

    if glyph == "monitor":
        inset = 0.7 * hover + 0.35 * press
        screen = _rect(3 + inset, 3 + inset, 18 - inset * 2, 14 - inset * 1.4, 2)
        stand_top = _lerp(_lerp(17.0, 16.1, hover), 17.2, press)
        stand_bottom = _lerp(_lerp(21.0, 22.0, hover), 20.4, press)
        base_half = _lerp(_lerp(4.0, 5.0, hover), 3.3, press)
        activity = _path(
            f"M6 {_f(12.5 - hover)}L10 {_f(9.5 + press)}L14 {_f(11.2 - hover)}L18 {_f(7.5 + 1.2 * press)}",
            stroke=accent,
            stroke_opacity=_f(0.72 * hover),
        )
        return screen + _path(
            f"M12 {_f(stand_top)}V{_f(stand_bottom)}M{_f(12 - base_half)} {_f(stand_bottom)}H{_f(12 + base_half)}"
        ) + activity

    if glyph == "llm_settings":
        node_spread = _lerp(_lerp(5.0, 5.8, hover), 4.2, press)
        center_x = _lerp(_lerp(9.0, 10.0, hover), 9.4, press)
        knob_a = _lerp(_lerp(17.0, 19.2, hover), 16.0, press)
        knob_b = _lerp(_lerp(19.0, 16.2, hover), 20.0, press)
        knob_c = _lerp(_lerp(16.0, 18.4, hover), 15.3, press)
        left_x = 4.0
        top_y = 12.0 - node_spread
        bottom_y = 12.0 + node_spread
        network = (
            _path(
                f"M{_f(left_x)} {_f(top_y)}L{_f(center_x)} 12L{_f(left_x)} {_f(bottom_y)}"
                f"M{_f(left_x)} {_f(top_y)}V{_f(bottom_y)}M{_f(center_x)} 12H13"
            )
            + _circle(left_x, top_y, 1.4 + 0.15 * hover, fill=ink, stroke="none")
            + _circle(left_x, bottom_y, 1.4 + 0.15 * hover, fill=ink, stroke="none")
            + _circle(center_x, 12, 1.6 + 0.2 * press, fill=accent if hover > 0.05 else ink, stroke="none")
        )
        rails = _path("M14 7H21M14 12H21M14 17H21")
        knobs = (
            _circle(knob_a, 7, 1.5, fill=accent if hover > 0.05 else ink, stroke="none")
            + _circle(knob_b, 12, 1.5, fill=ink, stroke="none")
            + _circle(knob_c, 17, 1.5, fill=ink, stroke="none")
        )
        return network + rails + knobs

    if glyph == "assistant":
        bubble_y = _lerp(_lerp(5.0, 4.2, hover), 5.3, press)
        bubble_h = _lerp(_lerp(14.0, 14.8, hover), 13.2, press)
        eye_gap = _lerp(_lerp(3.0, 3.6, hover), 2.3, press)
        mouth_half = _lerp(_lerp(3.0, 4.0, hover), 2.1, press)
        tail_x = _lerp(_lerp(8.0, 9.5, hover), 7.0, press)
        return (
            _rect(3, bubble_y, 18, bubble_h, 3)
            + _path(f"M{_f(tail_x)} {_f(bubble_y + bubble_h)}L5 22v{_f(-(22 - bubble_y - bubble_h))}")
            + _circle(12 - eye_gap, 11, 0.9 + 0.25 * press, fill=ink, stroke="none")
            + _circle(12 + eye_gap, 11, 0.9 + 0.25 * press, fill=ink, stroke="none")
            + _path(f"M{_f(12 - mouth_half)} 15Q12 {_f(16.2 + hover)} {_f(12 + mouth_half)} 15")
            + _circle(12, 15.4, 0.9 + 0.35 * press, fill=accent, fill_opacity=_f(0.62 * hover), stroke="none")
        )

    if glyph == "ai_agent":
        inset = _lerp(_lerp(0.0, 0.7, hover), 0.25, press)
        body_y = _lerp(_lerp(7.0, 6.2, hover), 7.5, press)
        body_h = _lerp(_lerp(12.0, 13.0, hover), 11.0, press)
        eye_gap = _lerp(_lerp(4.0, 4.7, hover), 3.2, press)
        antenna_top = _lerp(_lerp(4.0, 2.8, hover), 4.6, press)
        mouth_half = _lerp(_lerp(3.0, 4.3, hover), 2.0, press)
        spark = _path(
            f"M20 {_f(2.0-0.6*hover)}V{_f(6.0+0.4*hover)}"
            f"M{_f(18.0-0.4*hover)} 4H{_f(22.0+0.4*hover)}",
            stroke=accent,
            stroke_opacity=_f(0.95 * hover),
        )
        return (
            _rect(4 + inset, body_y, 16 - 2 * inset, body_h, 3)
            + _path(
                f"M12 {_f(body_y)}V{_f(antenna_top)}M{_f(9.0-0.5*hover)} {_f(antenna_top)}H{_f(15.0+0.5*hover)}"
            )
            + _circle(12 - eye_gap, 12, 0.8 + 0.3 * press, fill=ink, stroke="none")
            + _circle(12 + eye_gap, 12, 0.8 + 0.3 * press, fill=ink, stroke="none")
            + _path(
                f"M{_f(12-mouth_half)} 16Q12 {_f(16.8+0.9*hover)} {_f(12+mouth_half)} 16"
            )
            + spark
        )

    if glyph == "vision":
        pupil = _lerp(_lerp(3.0, 1.7, hover), 2.5, press)
        eye_height = _lerp(_lerp(7.0, 5.2, hover), 6.3, press)
        inset = 1.3 * hover + 0.7 * press
        eye = _path(
            f"M2 12Q5 {_f(12-eye_height)} 12 {_f(12-eye_height)}Q19 {_f(12-eye_height)} 22 12"
            f"Q19 {_f(12+eye_height)} 12 {_f(12+eye_height)}Q5 {_f(12+eye_height)} 2 12Z"
        )
        corners = _corners(3 + inset, 2 + inset, 21 - inset, 22 - inset, 3)
        return eye + _circle(12, 12, pupil) + corners + _circle(
            12, 12, 0.8 + 0.4 * press, fill=accent, fill_opacity=_f(0.75 * hover), stroke="none"
        )

    if glyph == "keyboard":
        body = _rect(2, 5, 20, 14, 2)
        active = int(round(hover * 3))
        for row, y in enumerate((9.0, 12.0)):
            for col, x in enumerate((6.0, 10.0, 14.0, 18.0)):
                dip = (0.7 + 0.5 * press) if col == active and row == 1 else 0.0
                body += _rect(x - 1.0, y - 0.75 + dip, 2.0, 1.5, 0.35,
                              fill=accent if col == active and row == 1 else "none",
                              fill_opacity=_f(0.68 * hover) if col == active and row == 1 else None)
        space_w = _lerp(_lerp(10.0, 12.0, hover), 8.0, press)
        return body + _rect(12 - space_w / 2, 15.2 + 0.5 * press, space_w, 1.6, 0.5)

    if glyph == "code":
        gap = _lerp(_lerp(3.0, 4.5, hover), 2.2, press)
        y = _lerp(_lerp(14.0, 13.3, hover), 14.4, press)
        slash = _lerp(_lerp(0.0, 1.0, hover), -0.6, press)
        return (
            _rect(2, 3, 20, 18, 2)
            + _path("M2 7h20")
            + _path(f"M{_f(12-gap)} 11L{_f(12-gap-3)} {_f(y)}L{_f(12-gap)} 17")
            + _path(f"M{_f(12+gap)} 11L{_f(12+gap+3)} {_f(y)}L{_f(12+gap)} 17")
            + _path(f"M{_f(11+slash)} 17L{_f(13+slash)} 11", stroke=accent, stroke_opacity=_f(0.72 * hover))
        )

    if glyph == "mic":
        width = _lerp(_lerp(6.0, 7.2, hover), 5.2, press)
        top = _lerp(_lerp(3.0, 2.5, hover), 3.6, press)
        bottom = _lerp(_lerp(14.0, 15.0, hover), 13.0, press)
        wave = _lerp(_lerp(6.0, 7.2, hover), 5.0, press)
        capsule = _rect(12 - width / 2, top, width, bottom - top, width / 2)
        pickup = _path(f"M{_f(12-wave)} 10v1a{_f(wave)} {_f(wave)} 0 0 0 {_f(wave*2)} 0v-1")
        stand = _path("M12 17v4M9 21h6")
        signal = _path(
            f"M4 {_f(8-hover)}Q2 12 4 {_f(16+hover)}M20 {_f(8-hover)}Q22 12 20 {_f(16+hover)}",
            stroke=accent,
            stroke_opacity=_f(0.72 * hover),
        )
        return capsule + pickup + stand + signal

    if glyph == "log":
        lengths = (
            _lerp(_lerp(8.0, 11.0, hover), 7.0, press),
            _lerp(_lerp(8.0, 6.0, hover), 10.0, press),
            _lerp(_lerp(5.0, 9.0, hover), 4.0, press),
        )
        body = _rect(4, 3, 16, 18, 1.5)
        for index, (y, length) in enumerate(zip((7.0, 12.0, 17.0), lengths)):
            body += _line(8, y, 8 + length, y)
            if index == 1:
                body += _circle(7, y, 0.8 + 0.25 * press, fill=accent, fill_opacity=_f(hover), stroke="none")
        return body

    if glyph == "book":
        spread = _lerp(_lerp(0.0, 1.7, hover), -0.6, press)
        lift = _lerp(_lerp(0.0, -1.0, hover), 0.5, press)
        left = _path(
            f"M12 {_f(5+lift)}C{_f(9-spread)} {_f(3-lift)} {_f(5-spread)} 3 {_f(2-spread)} 4v16"
            f"C{_f(5-spread)} 19 {_f(9-spread)} 19 12 21Z"
        )
        right = _path(
            f"M12 {_f(5+lift)}C{_f(15+spread)} {_f(3-lift)} {_f(19+spread)} 3 {_f(22+spread)} 4v16"
            f"C{_f(19+spread)} 19 {_f(15+spread)} 19 12 21Z"
        )
        return left + right + _line(12, 5 + lift, 12, 21, stroke=accent, stroke_opacity=_f(0.65 * hover))

    raise KeyError(glyph)


def _action_semantic(glyph: str, ink: str, accent: str, hover: float, press: float) -> str:
    if glyph == "activate":
        radius = _lerp(_lerp(3.0, 5.0, hover), 2.2, press)
        reach = _lerp(_lerp(5.0, 3.0, hover), 1.8, press)
        return _rect(3, 3, 18, 18) + _circle(12, 12, radius) + _path(
            f"M12 {_f(12-reach)}V{_f(12+reach)}M{_f(12-reach)} 12H{_f(12+reach)}"
        ) + _circle(12, 12, 0.8 + 0.45 * press, fill=accent, fill_opacity=_f(hover), stroke="none")

    if glyph == "grid":
        x1 = _lerp(_lerp(9.0, 7.2, hover), 10.0, press)
        x2 = _lerp(_lerp(15.0, 16.8, hover), 14.0, press)
        y1 = _lerp(_lerp(9.0, 10.5, hover), 8.0, press)
        y2 = _lerp(_lerp(15.0, 13.5, hover), 16.0, press)
        return _rect(3, 3, 18, 18) + _path(f"M{_f(x1)} 3v18M{_f(x2)} 3v18M3 {_f(y1)}h18M3 {_f(y2)}h18")

    if glyph == "copy":
        offset = _lerp(_lerp(0.0, 2.0, hover), 0.6, press)
        back = _rect(3 - offset * 0.35, 3 - offset * 0.35, 13, 13, 1.5)
        front = _rect(8 + offset, 8 + offset * 0.55, 13 - offset * 0.7, 13 - offset * 0.7, 1.5)
        return back + front + _path("M16 4V3H3v13h1", stroke=accent, stroke_opacity=_f(0.6 * hover))

    if glyph == "compare":
        gap = _lerp(_lerp(0.0, 2.0, hover), 0.7, press)
        left = _rect(3 - gap, 4, 9 + gap, 16, 1.5)
        right = _rect(12, 4, 9 + gap, 16, 1.5)
        arrows = _path(f"M{_f(7-gap)} 9L{_f(5-gap)} 12L{_f(7-gap)} 15M{_f(17+gap)} 9L{_f(19+gap)} 12L{_f(17+gap)} 15")
        return left + right + _line(12, 2, 12, 22, stroke=accent, stroke_opacity=_f(0.8 * hover)) + arrows

    if glyph == "line":
        d = _lerp(_lerp(0.0, 2.0, hover), -0.7, press)
        return _line(6 - d, 18 + d, 18 + d, 6 - d) + _circle(4 - d, 20 + d, 2) + _circle(20 + d, 4 - d, 2) + _circle(
            12, 12, 0.8, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none"
        )

    if glyph in {"undo", "redo"}:
        sign = -1 if glyph == "undo" else 1
        tip = 3 if sign < 0 else 21
        stem = _lerp(_lerp(10.0, 12.0, hover), 8.0, press)
        if sign < 0:
            return _path(f"M8 4L3 9l5 5M3 9h{_f(stem)}a7 7 0 0 1 7 7v4") + _circle(
                tip + 4 * hover, 9, 0.7 + 0.25 * press, fill=accent, fill_opacity=_f(hover), stroke="none"
            )
        return _path(f"M16 4l5 5-5 5M21 9H{_f(21-stem)}a7 7 0 0 0-7 7v4") + _circle(
            tip - 4 * hover, 9, 0.7 + 0.25 * press, fill=accent, fill_opacity=_f(hover), stroke="none"
        )

    if glyph == "export":
        tip_y = _lerp(_lerp(15.0, 18.0, hover), 20.0, press)
        shaft_top = _lerp(_lerp(3.0, 5.0, hover), 7.0, press)
        return _path(f"M12 {_f(shaft_top)}V{_f(tip_y)}M8 {_f(tip_y-4)}l4 4 4-4M3 16v5h18v-5") + _line(
            12, 4, 12, tip_y, stroke=accent, stroke_opacity=_f(0.65 * hover)
        )

    if glyph in {"up", "down"}:
        sign = -1 if glyph == "up" else 1
        center_y = _lerp(_lerp(12.0, 10.0 if sign < 0 else 14.0, hover), 12.0, press)
        spread = _lerp(_lerp(7.0, 8.5, hover), 5.5, press)
        rise = 3.5
        if sign < 0:
            return _path(f"M{_f(12-spread)} {_f(center_y+rise)}L12 {_f(center_y-rise)}L{_f(12+spread)} {_f(center_y+rise)}")
        return _path(f"M{_f(12-spread)} {_f(center_y-rise)}L12 {_f(center_y+rise)}L{_f(12+spread)} {_f(center_y-rise)}")

    if glyph == "gallery":
        spread = _lerp(_lerp(0.0, 2.0, hover), 0.5, press)
        return _rect(3 + spread, 4 - spread * 0.3, 18, 16, 1.5) + _path(
            f"M{_f(1-spread)} {_f(7+spread)}v15h17M{_f(4+spread)} 18l5-5 4 3 4-6 4 6"
        ) + _circle(8 + spread, 9 - spread * 0.3, 1.2)

    if glyph == "remove":
        inset = _lerp(_lerp(0.0, 1.2, hover), 3.0, press)
        bar = _lerp(_lerp(10.0, 13.0, hover), 6.0, press)
        return _rect(3 + inset, 3 + inset, 18 - 2 * inset, 18 - 2 * inset, 1.5) + _line(12 - bar / 2, 12, 12 + bar / 2, 12)

    if glyph == "edit":
        tip = _lerp(_lerp(0.0, 1.7, hover), 3.0, press)
        return _path(
            f"M{_f(4-tip)} {_f(16+tip)}L16 4l4 4L{_f(8-tip*0.3)} {_f(20+tip*0.3)}l{_f(-5-tip*0.4)} {_f(1+tip*0.2)}Z"
            "M13 7l4 4"
        ) + _circle(3.2, 20.8, 0.9, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none")

    if glyph == "add_image":
        shrink = _lerp(_lerp(0.0, 1.0, hover), 2.0, press)
        plus = _lerp(_lerp(4.0, 5.0, hover), 3.0, press)
        return _rect(3, 3, 15 - shrink, 15 - shrink, 1.5) + _path("M4 15l5-5 5 5") + _path(
            f"M18 {_f(18-plus)}V{_f(18+plus)}M{_f(18-plus)} 18H{_f(18+plus)}",
            stroke=accent,
            stroke_opacity=_f(0.5 + 0.5 * hover),
        )

    if glyph == "new_file":
        fold = _lerp(_lerp(5.0, 7.0, hover), 4.0, press)
        plus = _lerp(_lerp(3.5, 4.7, hover), 2.5, press)
        return _path(f"M5 2h{_f(14-fold)}l{_f(fold)} { _f(fold)}v{_f(20-fold)}H5ZM{_f(19-fold)} 2v{_f(fold+1)}H19") + _path(
            f"M12 {_f(14.5-plus)}V{_f(14.5+plus)}M{_f(12-plus)} 14.5H{_f(12+plus)}",
            stroke=accent,
            stroke_opacity=_f(0.55 + 0.45 * hover),
        )

    if glyph == "folder":
        opening = _lerp(_lerp(0.0, 3.0, hover), 1.0, press)
        return _path(f"M3 7V5h7l2 3h9v{_f(12-opening)}H3Z") + _path(
            f"M3 8L{_f(11-opening)} {_f(8-opening)}L{_f(21+opening*0.35)} {_f(8+opening*0.6)}",
            stroke=accent,
            stroke_opacity=_f(0.7 * hover),
        )

    if glyph == "save":
        slot_y = _lerp(_lerp(3.0, 5.0, hover), 3.4, press)
        panel_y = _lerp(_lerp(13.0, 11.5, hover), 13.8, press)
        return _path("M3 3h15l3 3v15H3Z") + _rect(7, slot_y, 10, 6, 0.4) + _rect(7, panel_y, 10, 21 - panel_y, 0.5) + _line(
            14, slot_y + 2, 14, slot_y + 4, stroke=accent, stroke_opacity=_f(0.72 * hover)
        )

    if glyph == "open_image":
        opening = _lerp(_lerp(0.0, 2.7, hover), 0.7, press)
        rise = _lerp(_lerp(0.0, -2.0, hover), -3.0, press)
        folder = _path(f"M3 7V5h7l2 3h9v12H3ZM3 8L11 {_f(8-opening)}L21 {_f(8+opening*0.4)}")
        image = _path(f"M5 {_f(18+rise)}l4-3 3 2 3-4 4 5") + _circle(8, 12 + rise, 1)
        return folder + image

    if glyph == "update_image":
        zoom = _lerp(_lerp(0.0, 1.0, hover), 2.0, press)
        image = _rect(3 + zoom * 0.3, 4 + zoom * 0.3, 18 - zoom * 0.6, 16 - zoom * 0.6, 1.5) + _path("M4 18l5-5 4 3 4-6 4 6") + _circle(8, 9, 1.2)
        arrow = _path(f"M{_f(15-zoom)} 1h{_f(7+zoom)}v{_f(7+zoom)}M22 1L{_f(16-zoom)} {_f(7+zoom)}", stroke=accent)
        return image + arrow

    raise KeyError(glyph)


def _workspace_semantic(glyph: str, ink: str, accent: str, hover: float, press: float) -> str:
    if glyph in {"panel_left", "panel_right"}:
        left = glyph == "panel_left"
        divider = _lerp(_lerp(9.0 if left else 15.0, 12.0, hover), 7.0 if left else 17.0, press)
        dots_x = 6 if left else 18
        dots_x = _lerp(dots_x, divider + (-2.0 if left else 2.0), hover)
        body = _rect(3, 3, 18, 18)
        body += _line(divider, 3, divider, 21, stroke=accent, stroke_opacity=_f(0.45 + 0.55 * hover))
        for y in (8, 12, 16):
            body += _circle(dots_x, y, 0.7 + 0.2 * press, fill=ink, stroke="none")
        return body

    if glyph == "fit":
        inset = _lerp(_lerp(0.0, 2.2, hover), 0.7, press)
        inner = _lerp(_lerp(0.0, -1.4, hover), 0.7, press)
        return _corners(3 + inset, 3 + inset, 21 - inset, 21 - inset, 5 - inset * 0.6) + _rect(
            7 + inner, 7 + inner, 10 - 2 * inner, 10 - 2 * inner, 1.0
        )

    if glyph == "layout":
        vertical = _lerp(_lerp(12.0, 9.0, hover), 14.0, press)
        horizontal = _lerp(_lerp(12.0, 15.0, hover), 9.0, press)
        return _rect(3, 3, 18, 18) + _path(f"M{_f(vertical)} 3v18M{_f(vertical)} {_f(horizontal)}h{_f(21-vertical)}")

    if glyph == "reset":
        cut = _lerp(_lerp(9.0, 12.0, hover), 7.0, press)
        hand = _lerp(_lerp(17.0, 14.0, hover), 18.5, press)
        return _path(f"M3 3v6h6M3 9a9 9 0 1 1 1 10M12 7v6h{_f(hand-12)}") + _circle(
            cut, 9, 0.8, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none"
        )

    if glyph == "minimap":
        vx = _lerp(_lerp(12.0, 8.0, hover), 13.0, press)
        vy = _lerp(_lerp(5.0, 10.0, hover), 7.0, press)
        return _rect(3, 4, 18, 16) + _circle(8, 9, 1.2) + _path("M4 18l5-5 4 3 4-6 4 6") + _rect(
            vx, vy, 8, 7, 0.8, stroke=accent, stroke_opacity=_f(0.6 + 0.4 * hover)
        )

    if glyph == "rectangle":
        inset = _lerp(_lerp(0.0, -1.3, hover), 1.5, press)
        return _rect(3 + inset, 5 + inset, 18 - 2 * inset, 14 - 2 * inset, 0.8) + _path(
            f"M8 {_f(2+inset)}V{_f(8-inset)}M5 {_f(5+inset)}H{_f(11-inset)}",
            stroke=accent,
            stroke_opacity=_f(0.65 * hover),
        )

    if glyph == "ellipse":
        rx = _lerp(_lerp(9.0, 7.0, hover), 10.0, press)
        ry = _lerp(_lerp(7.0, 9.0, hover), 5.5, press)
        return f'<ellipse cx="12" cy="12" rx="{_f(rx)}" ry="{_f(ry)}"/>' + _line(
            12-rx, 12, 12+rx, 12, stroke=accent, stroke_opacity=_f(0.55 * hover)
        )

    if glyph == "polygon":
        amount = _lerp(_lerp(0.0, 1.5, hover), -0.6, press)
        pts = ((4-amount, 6), (15, 3-amount), (21+amount, 13), (13, 21+amount), (2-amount, 14))
        body = _path("M" + "L".join(f"{_f(x)} {_f(y)}" for x, y in pts) + "Z")
        for x, y in pts[:3]:
            body += _circle(x, y, 1 + 0.2 * press, fill=accent if hover > 0 else "none", fill_opacity=_f(0.6 * hover) if hover > 0 else None)
        return body

    if glyph == "hierarchy":
        spread = _lerp(_lerp(0.0, 2.0, hover), -0.8, press)
        top_y = _lerp(_lerp(2.0, 1.0, hover), 3.0, press)
        left_x, right_x = 2-spread, 16+spread
        branch_y = _lerp(_lerp(13.0, 12.0, hover), 14.0, press)
        return _rect(9, top_y, 6, 6) + _rect(left_x, 16, 6, 6) + _rect(right_x, 16, 6, 6) + _path(
            f"M12 {_f(top_y+6)}V{_f(branch_y)}M{_f(left_x+3)} {_f(branch_y)}H{_f(right_x+3)}M{_f(left_x+3)} {_f(branch_y)}V16M{_f(right_x+3)} {_f(branch_y)}V16"
        )

    if glyph == "magnifier":
        radius = _lerp(_lerp(7.0, 8.2, hover), 5.8, press)
        cx = _lerp(_lerp(10.0, 9.0, hover), 11.0, press)
        cy = _lerp(_lerp(10.0, 9.0, hover), 11.0, press)
        return _circle(cx, cy, radius) + _line(cx + radius * 0.72, cy + radius * 0.72, 21, 21) + _circle(
            cx, cy, 1.0 + 0.3 * press, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none"
        )

    if glyph == "fullscreen":
        out = _lerp(_lerp(0.0, -2.0, hover), 1.0, press)
        return _corners(3 + out, 3 + out, 21 - out, 21 - out, 5 + max(0, -out * 0.5))

    raise KeyError(glyph)


def _input_media_semantic(glyph: str, ink: str, accent: str, hover: float, press: float) -> str:
    if glyph == "mouse":
        split = _lerp(_lerp(0.0, 1.0, hover), 0.35, press)
        dip = 1.2 * press
        return _rect(6, 2, 12, 20, 6) + _path(
            f"M{_f(12-split)} 3V{_f(10+dip)}M{_f(12+split)} 3V10M7 {_f(10+dip)}H17"
        ) + _circle(9.5, 7 + dip, 0.8, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none")

    if glyph == "click":
        dip = _lerp(_lerp(0.0, 0.8, hover), 2.0, press)
        rays = _lerp(_lerp(0.0, 1.0, hover), 1.8, press)
        return _path(f"M12 3a6 6 0 0 0-6 6v7a6 6 0 0 0 12 0v-4M12 3v{_f(8+dip)}M6 {_f(11+dip)}h6") + _path(
            f"M17 {_f(3-rays)}L{_f(19+rays)} {_f(1-rays)}M19 7H{_f(22+rays)}M17 10L{_f(20+rays)} {_f(12+rays)}",
            stroke=accent,
            stroke_opacity=_f(0.55 + 0.45 * hover),
        )

    if glyph == "scroll":
        wheel_y = _lerp(_lerp(10.0, 15.0, hover), 8.0, press)
        return _path("M7 3v18M3 7l4-4 4 4M3 17l4 4 4-4") + _path(f"M17 7v10M14 {_f(wheel_y)}l3-3 3 3") + _circle(
            17, wheel_y, 0.85, fill=accent, fill_opacity=_f(0.75 * hover), stroke="none"
        )

    if glyph == "play":
        nose = _lerp(_lerp(21.0, 23.0, hover), 18.0, press)
        back = _lerp(_lerp(7.0, 5.8, hover), 8.4, press)
        top = _lerp(_lerp(3.0, 2.0, hover), 5.0, press)
        bottom = 24 - top
        return _path(f"M{_f(back)} {_f(top)}L{_f(nose)} 12L{_f(back)} {_f(bottom)}Z", fill=ink, stroke="none") + _circle(
            nose-1.3, 12, 0.9, fill=accent, fill_opacity=_f(0.65 * hover), stroke="none"
        )

    if glyph == "pause":
        gap = _lerp(_lerp(5.0, 7.0, hover), 4.0, press)
        height = _lerp(_lerp(16.0, 18.0, hover), 13.0, press)
        return _line(12-gap/2, 12-height/2, 12-gap/2, 12+height/2, stroke_width=4) + _line(
            12+gap/2, 12-height/2, 12+gap/2, 12+height/2, stroke_width=4
        )

    if glyph == "stop":
        size = _lerp(_lerp(14.0, 11.0, hover), 8.0, press)
        radius = _lerp(_lerp(2.0, 3.0, hover), 1.0, press)
        return _rect(12-size/2, 12-size/2, size, size, radius, fill=ink, stroke="none") + _rect(
            12-size/3, 12-size/3, size*2/3, size*2/3, radius*0.5,
            fill=accent, fill_opacity=_f(0.55 * hover), stroke="none"
        )

    if glyph == "record":
        outer = _lerp(_lerp(7.0, 8.5, hover), 6.0, press)
        inner = _lerp(_lerp(0.0, 3.5, hover), 5.0, press)
        return _circle(12, 12, outer, fill=ink, stroke="none") + _circle(
            12, 12, inner, fill=accent, fill_opacity=_f(0.78 * hover), stroke="none"
        )

    if glyph in {"previous", "next"}:
        forward = glyph == "next"
        shift = _lerp(_lerp(0.0, 2.0, hover), 0.5, press) * (1 if forward else -1)
        if forward:
            return _line(18 + shift, 4, 18 + shift, 20) + _path(
                f"M{_f(5+shift)} 4L{_f(15+shift)} 12L{_f(5+shift)} 20Z",
                fill=accent if hover > 0 else "none",
                fill_opacity=_f(0.45 * hover) if hover > 0 else None,
            )
        return _line(6 + shift, 4, 6 + shift, 20) + _path(
            f"M{_f(19+shift)} 4L{_f(9+shift)} 12L{_f(19+shift)} 20Z",
            fill=accent if hover > 0 else "none",
            fill_opacity=_f(0.45 * hover) if hover > 0 else None,
        )

    if glyph == "broadcast":
        near = _lerp(_lerp(6.0, 4.8, hover), 6.8, press)
        far = _lerp(_lerp(2.0, 0.5, hover), 3.2, press)
        return _circle(12, 18, 1.5 + 0.35 * press) + _path(
            f"M{_f(near)} 14a7 7 0 0 1 {_f(24-2*near)} 0M{_f(far)} 10a12 12 0 0 1 {_f(24-2*far)} 0"
        ) + _circle(12, 18, 0.9, fill=accent, fill_opacity=_f(0.8 * hover), stroke="none")

    raise KeyError(glyph)


def _settings_semantic(glyph: str, ink: str, accent: str, hover: float, press: float) -> str:
    if glyph == "bell":
        sway = _lerp(_lerp(0.0, 1.4, hover), -0.7, press)
        mouth = _lerp(_lerp(16.0, 18.0, hover), 14.0, press)
        return _path(f"M{_f(4-sway)} 17h{_f(mouth)}l-2-4V9a6 6 0 0 0-12 0v4Z") + _path(
            f"M{_f(9+sway)} 21h6",
            stroke=accent,
            stroke_opacity=_f(0.65 * hover),
        ) + _circle(12 + sway, 19.7 + 0.8 * press, 1.0, fill=accent, fill_opacity=_f(0.75 * hover), stroke="none")

    if glyph == "appearance":
        divider = _lerp(_lerp(9.0, 12.0, hover), 7.0, press)
        top = _lerp(_lerp(8.0, 6.0, hover), 10.0, press)
        return _rect(3, 3, 18, 18) + _path(f"M3 {_f(top)}h18M{_f(divider)} {_f(top)}v{_f(21-top)}") + _circle(
            5.5, 5.5, 0.7 + 0.2 * press, fill=accent, fill_opacity=_f(0.8 * hover), stroke="none"
        )

    if glyph == "voice_settings":
        base = (7.0, 4.0, 9.0, 4.0, 7.0)
        over = (10.0, 7.0, 3.0, 9.0, 5.0)
        down = (5.0, 9.0, 6.0, 4.0, 10.0)
        xs = (3, 8, 13, 18, 22)
        body = ""
        for x, a, b, c in zip(xs, base, over, down):
            half = _lerp(_lerp(a, b, hover), c, press)
            body += _line(x, 12-half, x, 12+half, stroke=accent if hover > 0 else None, stroke_opacity=_f(0.45+0.55*hover) if hover > 0 else None)
        return body

    if glyph == "trash":
        lid_lift = _lerp(_lerp(0.0, -2.0, hover), -3.0, press)
        squeeze = _lerp(_lerp(0.0, 0.5, hover), 2.0, press)
        body = _path(f"M{_f(5+squeeze)} 6l1 15h{_f(12-2*squeeze)}l1-15")
        lid = _path(f"M3 {_f(6+lid_lift)}h18M9 {_f(3+lid_lift)}h6")
        slots = _path(f"M10 {_f(10+squeeze)}v{_f(7-squeeze)}M14 {_f(10+squeeze)}v{_f(7-squeeze)}")
        return body + lid + slots + _circle(12, 19, 0.8, fill=accent, fill_opacity=_f(0.6 * hover), stroke="none")

    if glyph == "settings":
        inner = _lerp(_lerp(3.0, 4.4, hover), 2.2, press)
        tooth = _lerp(_lerp(0.0, 0.8, hover), -0.35, press)
        gear = _path(
            f"M{_f(9-tooth)} 3h{_f(6+2*tooth)}l.5 3 2.5 1 2.5-1 2 5-2.5 1.5v2L22 16l-2.5 4-2.5-1-2 1-.5 2h{_f(-5-2*tooth)}L9 20l-2-1-2.5 1L2 16l2.5-1.5v-2L2 11l2-5 3 1 2-1Z"
        )
        return gear + _circle(12, 12.5, inner) + _circle(
            12, 12.5, 1.0 + 0.35 * press, fill=accent, fill_opacity=_f(0.65 * hover), stroke="none"
        )

    raise KeyError(glyph)


def _remaining_semantic(glyph: str, ink: str, accent: str, hover: float, press: float) -> str:
    if glyph == "arrow_right":
        tip = _lerp(_lerp(21.0, 23.0, hover), 19.0, press)
        root = _lerp(_lerp(14.0, 12.0, hover), 15.5, press)
        return _line(3, 12, tip, 12) + _path(f"M{_f(root)} 5L{_f(tip)} 12L{_f(root)} 19")

    if glyph == "attach":
        opening = _lerp(_lerp(0.0, 1.8, hover), 0.4, press)
        return _path(
            f"M{_f(8-opening)} 12l7-7a4 4 0 0 1 6 6L10 22a6 6 0 0 1-8-8L13 3"
            f"M{_f(6-opening)} 16L{_f(16+opening)} 6"
        ) + _circle(10, 12, 0.8, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none")

    if glyph in {"boundary_start", "boundary_end"}:
        end = glyph == "boundary_end"
        shift = _lerp(_lerp(0.0, 2.0, hover), 0.5, press) * (1 if end else -1)
        if end:
            return _line(19 + shift, 4, 19 + shift, 20) + _path(
                f"M{_f(15+shift)} 4L{_f(4+shift)} 12L{_f(15+shift)} 20Z"
            )
        return _line(5 + shift, 4, 5 + shift, 20) + _path(
            f"M{_f(9+shift)} 4L{_f(20+shift)} 12L{_f(9+shift)} 20Z"
        )

    if glyph == "check":
        joint_x = _lerp(_lerp(9.0, 10.5, hover), 9.0, press)
        joint_y = _lerp(_lerp(17.0, 15.5, hover), 17.0, press)
        return _path(f"M4 12L{_f(joint_x)} {_f(joint_y)}L20 6") + _circle(
            joint_x, joint_y, 0.9, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none"
        )

    if glyph == "clear_key":
        inset = _lerp(_lerp(0.0, 1.0, hover), 0.4, press)
        cross = _lerp(_lerp(6.0, 8.0, hover), 4.0, press)
        return _path(f"M{_f(8+inset)} 4h{_f(14-inset)}v16H{_f(8+inset)}l-7-8Z") + _path(
            f"M{_f(15-cross/2)} {_f(12-cross/2)}L{_f(15+cross/2)} {_f(12+cross/2)}"
            f"M{_f(15+cross/2)} {_f(12-cross/2)}L{_f(15-cross/2)} {_f(12+cross/2)}",
            stroke=accent,
            stroke_opacity=_f(0.5 + 0.5 * hover),
        )

    if glyph == "close":
        spread = _lerp(_lerp(7.0, 9.0, hover), 5.0, press)
        return _path(
            f"M{_f(12-spread)} {_f(12-spread)}L{_f(12+spread)} {_f(12+spread)}"
            f"M{_f(12+spread)} {_f(12-spread)}L{_f(12-spread)} {_f(12+spread)}"
        )

    if glyph == "cursor":
        tip_x = _lerp(_lerp(4.0, 2.5, hover), 5.3, press)
        tip_y = _lerp(_lerp(2.0, 1.0, hover), 3.2, press)
        return _path(f"M{_f(tip_x)} {_f(tip_y)}L20 13l-8 1-4 7Z", fill=ink, stroke="none") + _circle(
            tip_x, tip_y, 1.0, fill=accent, fill_opacity=_f(0.75 * hover), stroke="none"
        )

    if glyph == "error":
        spread = _lerp(_lerp(4.0, 5.0, hover), 3.0, press)
        return _circle(12, 12, 9) + _path(
            f"M{_f(12-spread)} {_f(12-spread)}L{_f(12+spread)} {_f(12+spread)}"
            f"M{_f(12+spread)} {_f(12-spread)}L{_f(12-spread)} {_f(12+spread)}",
            stroke=accent,
            stroke_opacity=_f(0.55 + 0.45 * hover),
        )

    if glyph == "event":
        inner = _lerp(_lerp(2.0, 4.3, hover), 1.4, press)
        return _circle(12, 12, 8) + _circle(12, 12, inner) + _circle(
            12, 12, 0.8 + 0.35 * press, fill=accent, fill_opacity=_f(0.75 * hover), stroke="none"
        )

    if glyph == "external":
        reach = _lerp(_lerp(0.0, 2.0, hover), 0.6, press)
        return _path(f"M{_f(14-reach)} 3h{_f(7+reach)}v{_f(7+reach)}M21 3L{_f(10-reach)} {_f(14+reach)}") + _path(
            f"M10 4H3v17h17v{_f(-7-reach)}"
        )

    if glyph == "information":
        dot_y = _lerp(_lerp(6.0, 8.0, hover), 6.0, press)
        line_top = _lerp(_lerp(11.0, 9.0, hover), 12.0, press)
        return _circle(12, 12, 9) + _circle(12, dot_y, 0.9, fill=accent, fill_opacity=_f(0.75 * hover), stroke="none") + _line(
            12, line_top, 12, 18
        )

    if glyph == "key":
        dip = _lerp(_lerp(0.0, 0.7, hover), 1.6, press)
        plus = _lerp(_lerp(3.0, 4.0, hover), 2.0, press)
        return _rect(3, 6 + dip, 14, 14 - dip, 3) + _line(7, 13 + dip, 13, 13 + dip) + _path(
            f"M20 {_f(5-plus)}V{_f(5+plus)}M{_f(20-plus)} 5H{_f(20+plus)}",
            stroke=accent,
            stroke_opacity=_f(0.55 + 0.45 * hover),
        )

    if glyph == "lasso":
        tighten = _lerp(_lerp(0.0, 2.0, hover), 3.0, press)
        return _path(
            f"M{_f(17-tighten)} 16c{_f(7-tighten)}-2 { _f(6-tighten)}-12-5-12C0 4 0 14 9 17"
            f"c5 2 { _f(11-tighten)} 1 { _f(10-tighten)} 4-1 2-5 1-4-2l1-3"
        ) + _circle(16, 16, 0.9, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none")

    if glyph == "magnet":
        gap = _lerp(_lerp(6.0, 4.0, hover), 2.0, press)
        return _path(f"M4 3v10a8 8 0 0 0 16 0V3h-5v10a3 3 0 0 1-6 0V3ZM4 7h5M15 7h5") + _circle(
            12, 13-gap/2, 1.0 + 0.3 * press, fill=accent, fill_opacity=_f(0.75 * hover), stroke="none"
        )

    if glyph == "move":
        reach = _lerp(_lerp(10.0, 12.0, hover), 8.0, press)
        return _path(
            f"M12 {_f(12-reach)}V{_f(12+reach)}M{_f(12-reach)} 12H{_f(12+reach)}"
            f"M8 6l4-4 4 4M8 18l4 4 4-4M6 8l-4 4 4 4M18 8l4 4-4 4"
        )

    if glyph == "plus":
        reach = _lerp(_lerp(9.0, 11.0, hover), 6.5, press)
        return _path(f"M12 {_f(12-reach)}V{_f(12+reach)}M{_f(12-reach)} 12H{_f(12+reach)}")

    if glyph == "pointer_move":
        reach = _lerp(_lerp(6.0, 8.0, hover), 4.0, press)
        return _path("M3 3l6 16 3-6 6-3Z") + _path(
            f"M15 3H{_f(15+reach)}V{_f(3+reach)}M{_f(15+reach)} 3L15 {_f(3+reach)}",
            stroke=accent,
            stroke_opacity=_f(0.55 + 0.45 * hover),
        )

    if glyph == "question":
        hook_drop = _lerp(_lerp(5.0, 7.0, hover), 4.0, press)
        return _circle(12, 12, 9) + _path(f"M9 8a3 3 0 0 1 6 0c0 3-3 2-3 {_f(hook_drop)}") + _circle(
            12, 17, 0.9 + 0.25 * press, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none"
        )

    if glyph == "release":
        lift = _lerp(_lerp(0.0, -2.0, hover), -3.0, press)
        return _path(f"M4 {_f(16-lift)}l8-5 8 5M4 21h16M12 {_f(3+lift)}v5M8 {_f(7+lift)}l4 4 4-4") + _circle(
            12, 11, 0.8, fill=accent, fill_opacity=_f(0.65 * hover), stroke="none"
        )

    if glyph == "resize":
        inset = _lerp(_lerp(0.0, -1.3, hover), 1.0, press)
        return _rect(3, 3, 18, 18) + _path(
            f"M{_f(8+inset)} {_f(16-inset)}L{_f(16-inset)} {_f(8+inset)}"
            f"M{_f(11+inset)} {_f(8+inset)}H{_f(16-inset)}V{_f(13-inset)}"
            f"M{_f(8+inset)} {_f(11+inset)}V{_f(16-inset)}H{_f(13-inset)}"
        )

    if glyph in {"seek_back", "seek_forward"}:
        forward = glyph == "seek_forward"
        shift = _lerp(_lerp(0.0, 2.0, hover), 0.7, press) * (1 if forward else -1)
        if forward:
            return _path(f"M{_f(2+shift)} 5l9 7-9 7ZM{_f(13+shift)} 5l9 7-9 7Z")
        return _path(f"M{_f(11+shift)} 5L2 12l9 7ZM{_f(22+shift)} 5l-9 7 9 7Z")

    if glyph == "send":
        fold = _lerp(_lerp(0.0, 2.0, hover), 3.2, press)
        return _path(f"M2 3L{_f(22+fold)} 12L2 21l{_f(4+fold*0.4)}-9Z") + _line(
            6 + fold*0.4, 12, 22 + fold, 12, stroke=accent, stroke_opacity=_f(0.65 * hover)
        )

    if glyph == "star":
        spread = _lerp(_lerp(0.0, 1.2, hover), -0.5, press)
        return _path(
            f"M12 {_f(2-spread)}l{_f(3+spread*0.2)} 6 {_f(7+spread)} 1-5 5 1 {_f(8+spread)}-6-4-6 4 1-8-5-5 {_f(7+spread)}-1Z"
        ) + _circle(12, 12, 1.0, fill=accent, fill_opacity=_f(0.65 * hover), stroke="none")

    if glyph == "state":
        inset = _lerp(_lerp(0.0, 1.5, hover), 2.5, press)
        return _path(f"M12 {_f(2+inset)}L{_f(22-inset)} 12L12 {_f(22-inset)}L{_f(2+inset)} 12Z") + _circle(
            12, 12, 2 + 0.6 * hover - 0.7 * press
        ) + _circle(12, 12, 0.8, fill=accent, fill_opacity=_f(0.7 * hover), stroke="none")

    if glyph == "stream":
        radius = _lerp(_lerp(9.0, 10.0, hover), 8.0, press)
        nose = _lerp(_lerp(17.0, 19.0, hover), 16.0, press)
        return _circle(12, 12, radius) + _path(f"M10 7L{_f(nose)} 12L10 17Z", fill=ink, stroke="none") + _circle(
            nose-1, 12, 0.8, fill=accent, fill_opacity=_f(0.65 * hover), stroke="none"
        )

    if glyph == "text":
        width = _lerp(_lerp(16.0, 19.0, hover), 12.0, press)
        cursor_x = _lerp(_lerp(12.0, 17.0, hover), 14.0, press)
        return _path(f"M{_f(12-width/2)} 6V3H{_f(12+width/2)}v3M12 3v18M8 21h8") + _line(
            cursor_x, 10, cursor_x, 18, stroke=accent, stroke_opacity=_f(0.7 * hover)
        )

    if glyph == "timer":
        hand_x = _lerp(_lerp(15.0, 18.0, hover), 13.0, press)
        hand_y = _lerp(_lerp(17.0, 14.0, hover), 10.5, press)
        return _circle(12, 14, 8) + _path("M9 2h6M12 2v4M19 6l2-2") + _path(
            f"M12 10v5L{_f(hand_x)} {_f(hand_y)}",
            stroke=accent,
            stroke_opacity=_f(0.55 + 0.45 * hover),
        )

    if glyph == "universal":
        split = _lerp(_lerp(0.0, 2.0, hover), 0.6, press)
        cursor = _path(f"M{_f(3-split)} 2l12 8-6 1-3 5Z", fill=ink, stroke="none")
        controls = _path(
            f"M{_f(16+split)} 14h6M{_f(19+split)} 11v6M{_f(12+split)} 20h8M{_f(16+split)} 16v7",
            stroke=accent,
            stroke_opacity=_f(0.6 + 0.4 * hover),
        )
        return cursor + controls

    if glyph == "volume":
        near = _lerp(_lerp(17.0, 16.0, hover), 18.0, press)
        far = _lerp(_lerp(20.0, 22.0, hover), 19.0, press)
        return _path("M3 9h4l6-5v16l-6-5H3Z") + _path(
            f"M{_f(near)} 8a6 6 0 0 1 0 8M{_f(far)} 5a10 10 0 0 1 0 14"
        )

    if glyph == "wait":
        sand = _lerp(_lerp(0.0, 1.0, hover), 2.0, press)
        return _path("M5 3h14M5 21h14M7 3v4l10 10v4M17 3v4L7 17v4") + _path(
            f"M9 {_f(6+sand)}H15L12 {_f(10+sand)}ZM9 {_f(18-sand)}H15L12 {_f(14-sand)}Z",
            fill=accent,
            fill_opacity=_f(0.7 * hover),
            stroke="none",
        )

    if glyph == "warning":
        line_bottom = _lerp(_lerp(14.0, 16.0, hover), 13.0, press)
        dot_y = _lerp(_lerp(18.0, 17.0, hover), 19.0, press)
        return _path("M12 2l10 19H2Z") + _line(12, 8, 12, line_bottom) + _circle(
            12, dot_y, 0.9, fill=accent, fill_opacity=_f(0.75 * hover), stroke="none"
        )

    raise KeyError(glyph)


def structural_svg_bytes(
    glyph: str,
    ink: str,
    accent: str,
    size: int = 24,
    *,
    hover: float = 0.0,
    press: float = 0.0,
) -> bytes:
    """Return one interpolated SVG frame for a supported structural prototype."""

    hover = _clamp(hover)
    press = _clamp(press)
    if glyph not in STRUCTURAL_MOTION or (hover <= 0.0 and press <= 0.0):
        return artwork.svg_bytes(glyph, ink, accent, size)

    if glyph == "training":
        body = _training(ink, accent, hover, press)
    elif glyph == "dependencies":
        body = _dependencies(ink, accent, hover, press)
    elif glyph == "sliders":
        body = _sliders(ink, accent, hover, press)
    elif glyph == "refresh":
        body = _refresh(ink, accent, hover, press)
    elif glyph == "link":
        body = _link(ink, accent, hover, press)
    elif glyph == "unlink":
        body = _unlink(ink, accent, hover, press)
    elif glyph in {"lock", "unlock"}:
        body = _lock(glyph, ink, accent, hover, press)
    elif glyph == "detect":
        body = _detect(ink, accent, hover, press)
    elif glyph == "selector":
        body = _selector(ink, accent, hover, press)
    elif glyph in {
        "account", "support", "monitor", "assistant", "llm_settings", "ai_agent", "vision",
        "keyboard", "code", "mic", "log", "book",
    }:
        body = _navigation_semantic(glyph, ink, accent, hover, press)
    elif glyph in {
        "activate", "grid", "copy", "compare", "line", "undo", "redo", "export", "up", "down",
        "gallery", "remove", "edit", "add_image", "new_file", "folder", "save", "open_image", "update_image",
    }:
        body = _action_semantic(glyph, ink, accent, hover, press)
    elif glyph in {
        "panel_left", "panel_right", "fit", "layout", "reset", "minimap", "rectangle", "ellipse", "polygon",
        "hierarchy", "magnifier", "fullscreen",
    }:
        body = _workspace_semantic(glyph, ink, accent, hover, press)
    elif glyph in {"mouse", "click", "scroll", "play", "pause", "stop", "record", "previous", "next", "broadcast"}:
        body = _input_media_semantic(glyph, ink, accent, hover, press)
    elif glyph in {"bell", "appearance", "voice_settings", "trash", "settings"}:
        body = _settings_semantic(glyph, ink, accent, hover, press)
    elif glyph in {
        "arrow_right", "attach", "boundary_start", "boundary_end", "check", "clear_key", "close", "cursor",
        "error", "event", "external", "information", "key", "lasso", "magnet", "move", "plus", "pointer_move",
        "question", "release", "resize", "seek_back", "seek_forward", "send", "star", "state", "stream", "text",
        "timer", "universal", "volume", "wait", "warning",
    }:
        body = _remaining_semantic(glyph, ink, accent, hover, press)
    else:  # pragma: no cover - the finite map above owns the supported set.
        return artwork.svg_bytes(glyph, ink, accent, size)
    return _frame(body, ink, size)


__all__ = [
    "STRUCTURAL_MOTION",
    "StructuralMotionSpec",
    "structural_motion_spec",
    "structural_svg_bytes",
]
