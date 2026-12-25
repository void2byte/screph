"""What each frame format and compression choice of the capture series costs.

The numbers were measured once: sizes and times through Capture's own encoder on application
frames of 1920x1032 pixels, recognition on a markup project of 707 bindings and on 2855 text
fields. They are facts about that measurement, shown as such; the window says where they
come from.
"""

from __future__ import annotations

from html import escape

from PySide6.QtCore import QEvent, QLocale, Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout

# PNG level -> megabytes per frame, milliseconds to encode, frames per second one writer keeps up with.
PNG_LEVELS = (
    (0, 5.96, 62, 16.0),
    (1, 1.69, 122, 8.0),
    (3, 1.60, 191, 5.0),
    (6, 1.45, 507, 2.0),
    (9, 1.42, 1333, 0.8),
)
# JPEG quality -> megabytes per frame, milliseconds to encode, largest change of a pixel channel (of 255).
JPEG_QUALITIES = (
    (100, 1.36, 22, 5),
    (98, 0.76, 16, 12),
    (95, 0.45, 14, 29),
    (90, 0.31, 13, 65),
    (80, 0.22, 12, 106),
    (70, 0.19, 12, 144),
)
# Share of checks whose result changed, per cent, at JPEG quality 98, 95 and 90 (colour 4:4:4).
RECOGNITION_QUALITIES = (98, 95, 90)
TEMPLATE_ON_JPEG_FRAME = (0.1, 0.2, 0.4)
TEMPLATE_CUT_FROM_JPEG = (0.1, 0.4, 0.8)
CONTOUR_TEMPLATE = (41.0, 53.0, 100.0)
COLOUR_BINDING = (9.0, 10.0, 12.0)
TEXT_READ_DIFFERENTLY = (5.2, 7.0, 9.1)
DIGITS_READ_DIFFERENTLY = (0.7, 1.3, 2.0)
TEXT_CONTROL_SHIFT = 6.6      # the same pixels moved by one pixel, no compression
DIGITS_CONTROL_SHIFT = 1.7
WRITE_QUEUE_MB = 128
DEFAULT_CAPTURE_FPS = 4


def number(locale: QLocale, value: float, decimals: int = 0) -> str:
    return locale.toString(float(value), "f", decimals)


def png_level_facts(level: int) -> tuple[float, int, float]:
    """Megabytes, encode milliseconds and sustainable frames per second of the nearest measured level."""
    row = min(PNG_LEVELS, key=lambda item: abs(item[0] - int(level)))
    return row[1], row[2], row[3]


def _table(headers, rows) -> str:
    head = "".join(f"<th align='left'>{escape(text)}</th>" for text in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>" for row in rows
    )
    return f"<table border='1' cellspacing='0' cellpadding='5'><tr>{head}</tr>{body}</table>"


class CaptureEncodingHelpDialog(QDialog):
    """Modeless reference window opened by the help button of the encoding settings."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("captureEncodingHelpDialog")
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        layout = QVBoxLayout(self)
        self.browser = QTextBrowser(self)
        self.browser.setObjectName("captureEncodingHelpText")
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        layout.addWidget(self.browser, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.rejected.connect(self.close)
        layout.addWidget(self.buttons)
        self.retranslate_ui()
        self._fit_to_screen()

    def _fit_to_screen(self) -> None:
        metrics = self.fontMetrics()
        width, height = metrics.averageCharWidth() * 110, metrics.height() * 44
        screen = self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(width, available.width() * 9 // 10)
            height = min(height, available.height() * 9 // 10)
        self.resize(width, height)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Формат и сжатие кадров: что меняет каждая настройка"))
        position = self.browser.verticalScrollBar().value()
        self.browser.setHtml(self._html())
        self.browser.verticalScrollBar().setValue(position)

    def _html(self) -> str:
        locale = self.locale()
        megabytes = self.tr("{value} МБ")
        milliseconds = self.tr("{value} мс")
        per_second = self.tr("{value} кадров/с")
        percent = self.tr("{value} %")

        def mb(value):
            return megabytes.format(value=number(locale, value, 2))

        def ms(value):
            return milliseconds.format(value=number(locale, value))

        def fps(value):
            return per_second.format(value=number(locale, value, 0 if value >= 2 else 1))

        def share(value, decimals=1):
            return percent.format(value=number(locale, value, decimals))

        def shares(values):
            # One precision per table row: whole numbers stay whole.
            decimals = 0 if all(float(v).is_integer() for v in values) else 1
            return [share(v, decimals) for v in values]

        png_rows = [[str(level), mb(size), ms(encode), fps(rate)] for level, size, encode, rate in PNG_LEVELS]
        jpeg_rows = [[str(quality), mb(size), ms(encode), str(change)]
                     for quality, size, encode, change in JPEG_QUALITIES]
        recognition_rows = [
            [self.tr("Обычный шаблон ищется на JPEG-кадре: потеряно находок")]
            + shares(TEMPLATE_ON_JPEG_FRAME),
            [self.tr("Шаблон вырезан с JPEG-кадра и ищется на кадре без сжатия: потеряно находок")]
            + shares(TEMPLATE_CUT_FROM_JPEG),
            [self.tr("Шаблон со сравнением по контурам: потеряно находок")]
            + shares(CONTOUR_TEMPLATE),
            [self.tr("Цветовая привязка: изменилось число найденных областей")]
            + shares(COLOUR_BINDING),
            [self.tr("Текст прочитан иначе")] + shares(TEXT_READ_DIFFERENTLY),
            [self.tr("Цифры прочитаны иначе")] + shares(DIGITS_READ_DIFFERENTLY),
        ]
        parts = [
            "<h2>{}</h2>".format(escape(self.tr("Формат и сжатие кадров серии"))),
            "<p>{}</p>".format(escape(self.tr(
                "Настройки действуют на кадры записи и серии, которые Screph сохраняет на диск. "
                "PNG хранит кадр без потерь: при любом уровне сжатия картинка одна и та же до пикселя, "
                "меняются только размер файла и время записи. JPEG меняет сами пиксели."))),

            "<h3>{}</h3>".format(escape(self.tr("PNG: без потерь"))),
            _table([self.tr("Уровень сжатия"), self.tr("Размер кадра"), self.tr("Запись кадра"),
                    self.tr("Запись успевает за")], png_rows),
            "<p>{}</p>".format(escape(self.tr(
                "Кадры записывает один поток. Если кадр кодируется дольше, чем проходит времени между "
                "кадрами, кадры копятся в очереди на {queue} МБ; когда она заполнена, запись "
                "останавливается с сообщением «диск не успевает за записью». Частота записи по "
                "умолчанию — {fps} кадра в секунду. Уровень 0 пишет быстрее всех и занимает больше "
                "всего места. Уровень 1 уменьшает файл в 3,5 раза и вдвое снижает предельную частоту. "
                "Уровни выше 3 почти не уменьшают файл, а пишут в разы дольше.").format(
                    queue=WRITE_QUEUE_MB, fps=DEFAULT_CAPTURE_FPS))),

            "<h3>{}</h3>".format(escape(self.tr("JPEG: с потерями"))),
            _table([self.tr("Качество"), self.tr("Размер кадра"), self.tr("Запись кадра"),
                    self.tr("Наибольшее изменение пикселя, из 255")], jpeg_rows),
            "<p>{}</p>".format(escape(self.tr(
                "JPEG пишется быстрее любого PNG и занимает в несколько раз меньше места. Цвет "
                "сохраняется в полном разрешении (4:4:4), поэтому цветной текст и тонкие линии не "
                "размываются. Прозрачность в JPEG не сохраняется. Кадр становится доступен после "
                "записи и обратного чтения файла, чтобы программа показывала те же пиксели, что "
                "лежат на диске. Уже сохранённый JPEG повторно сжимать не стоит: каждое пережатие "
                "меняет пиксели ещё раз."))),

            "<h3>{}</h3>".format(escape(self.tr("Что JPEG меняет в распознавании"))),
            "<p>{}</p>".format(escape(self.tr(
                "Программа, которая распознаёт кадр прямо из памяти, от этой настройки не зависит. "
                "Числа ниже относятся к случаям, когда JPEG-кадр используют для разметки или "
                "проверяют на нём привязки."))),
            _table([self.tr("Что проверялось")] + [
                self.tr("Качество {quality}").format(quality=quality) for quality in RECOGNITION_QUALITIES
            ], recognition_rows),
            "<p>{}</p>".format(escape(self.tr(
                "Для сравнения: если те же пиксели без всякого сжатия сдвинуть на 1 пиксель, текст "
                "читается иначе в {text} полей, цифры — в {digits}. JPEG с качеством 95 меняет чтение "
                "текста не сильнее, чем такой сдвиг. Шаблоны теряются только там, где счёт и так был "
                "у самого порога. Сильнее всего страдают сравнение по контурам и цветовые привязки с "
                "узким диапазоном: они ошибаются при любом качестве.").format(
                    text=share(TEXT_CONTROL_SHIFT), digits=share(DIGITS_CONTROL_SHIFT)))),

            "<h3>{}</h3>".format(escape(self.tr("Что выбрать"))),
            "<ul>"
            + "".join("<li>{}</li>".format(escape(text)) for text in (
                self.tr("Кадры, с которых делают разметку и на которых проверяют распознавание, — PNG."),
                self.tr("Запись для просмотра, отчёта или архива — JPEG с качеством 95."),
                self.tr("Долгая запись, когда важно место, а кадр нужен без потерь, — PNG уровня 1."),
                self.tr("Запись с высокой частотой кадров — PNG уровня 0 или JPEG."),
                self.tr("Качество JPEG ниже 90 для кадров интерфейса не подходит: пиксели меняются "
                        "на десятки уровней, и ошибок распознавания становится заметно больше."),
            ))
            + "</ul>",
            "<p><small>{}</small></p>".format(escape(self.tr(
                "Откуда числа: замер 11 декабря 2026 года на кадрах приложения 1920×1032 пикселя, "
                "процессор Intel Core i7-8750H; распознавание — 707 привязок одного проекта "
                "разметки и 2855 текстовых полей. На другом компьютере и на других кадрах размеры "
                "и время будут другими, соотношения между вариантами сохраняются."))),
        ]
        return "".join(parts)
