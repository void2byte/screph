"""Offline documentation image rendering and GIF lifecycle."""

from __future__ import annotations

from io import BytesIO

from PIL import Image
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QImage, QMovie, QTextDocument
from PySide6.QtWidgets import QDialog, QLabel

from gui.docs.browser import DocumentationBrowser


PNG_URL = "https://screph.com/static/images/documentation/example." + "a" * 64 + ".png"
GIF_URL = "https://screph.com/static/images/documentation/motion." + "b" * 64 + ".gif"


def _png(size=(1600, 800), color="red") -> bytes:
    output = BytesIO()
    Image.new("RGB", size, color).save(output, format="PNG")
    return output.getvalue()


def _gif() -> bytes:
    output = BytesIO()
    frames = [Image.new("RGB", (32, 20), color) for color in ("red", "blue")]
    frames[0].save(output, format="GIF", save_all=True, append_images=frames[1:], duration=80, loop=0)
    return output.getvalue()


def _browser(qtbot) -> DocumentationBrowser:
    browser = DocumentationBrowser()
    qtbot.addWidget(browser)
    browser.resize(460, 320)
    browser.show()
    return browser


def _image_format(browser: DocumentationBrowser):
    block = browser.document().begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fmt = iterator.fragment().charFormat()
            if fmt.isImageFormat():
                return fmt.toImageFormat()
            iterator += 1
        block = block.next()
    raise AssertionError("document contains no image")


def test_png_comes_from_supplied_bytes_and_fits_viewport(qtbot):
    browser = _browser(qtbot)
    browser.set_content(f'<h1 id="top">Heading</h1><img src="{PNG_URL}"><p>Searchable words</p>', {PNG_URL: _png()})
    assert "Searchable words" in browser.toPlainText()
    assert browser.find("Searchable")
    image_format = _image_format(browser)
    assert image_format.name() == PNG_URL
    assert image_format.width() <= browser.viewport().width() - 20
    assert image_format.height() == round(image_format.width() / 2)
    assert browser.document().resource(QTextDocument.ResourceType.ImageResource, QUrl(PNG_URL)) is not None

    browser.resize(260, 320)
    qtbot.waitUntil(lambda: _image_format(browser).width() <= browser.viewport().width() - 20)
    assert browser.horizontalScrollBar().maximum() == 0
    browser.resize(2000, 320)
    qtbot.waitUntil(lambda: _image_format(browser).width() == 1600)


def test_missing_urls_never_fall_back_to_files_or_network(qtbot, tmp_path):
    browser = _browser(qtbot)
    local = tmp_path / "secret.png"
    local.write_bytes(_png((8, 8)))
    assert bytes(browser.loadResource(QTextDocument.ResourceType.ImageResource, QUrl.fromLocalFile(str(local)))) == b""
    assert bytes(browser.loadResource(QTextDocument.ResourceType.ImageResource, QUrl("https://example.invalid/image.png"))) == b""
    browser.set_content(f'<img src="{local.as_uri()}"><img src="https://example.invalid/image.png">', {})
    assert bytes(browser.document().resource(QTextDocument.ResourceType.ImageResource, QUrl.fromLocalFile(str(local)))) == b""
    assert bytes(browser.document().resource(QTextDocument.ResourceType.ImageResource, QUrl("https://example.invalid/image.png"))) == b""
    assert not browser.show_media(QUrl.fromLocalFile(str(local)))
    assert not browser.show_media(QUrl("https://example.invalid/image.png"))


def test_gif_animates_and_stops_on_pause_hide_replace_and_close(qtbot):
    browser = _browser(qtbot)
    events = []
    browser.has_animations_changed.connect(events.append)
    browser.set_content(f'<p>Motion</p><img src="{GIF_URL}">', {GIF_URL: _gif()})
    movie = browser._movies[GIF_URL][0]
    qtbot.waitUntil(lambda: movie.currentFrameNumber() >= 1, timeout=3000)
    frame = browser.document().resource(QTextDocument.ResourceType.ImageResource, QUrl(GIF_URL))
    assert isinstance(frame, QImage) and not frame.isNull()
    assert frame.pixelColor(0, 0) == QColor("blue")
    assert events == [True]

    browser.set_animations_enabled(False)
    assert movie.state() == QMovie.MovieState.Paused
    browser.set_animations_enabled(True)
    qtbot.waitUntil(lambda: movie.state() == QMovie.MovieState.Running)
    browser.hide()
    assert movie.state() == QMovie.MovieState.NotRunning
    browser.show()
    qtbot.waitUntil(lambda: movie.state() == QMovie.MovieState.Running)
    browser.set_content("<p>Replacement</p>", {})
    assert events == [True, False]
    assert not browser._movies

    browser.set_content(f'<img src="{GIF_URL}">', {GIF_URL: _gif()})
    replacement = browser._movies[GIF_URL][0]
    browser.close()
    assert replacement.state() == QMovie.MovieState.NotRunning


def test_media_dialog_uses_cached_bytes_and_has_gif_pause(qtbot):
    browser = _browser(qtbot)
    browser.set_content(f'<a href="{GIF_URL}"><img src="{GIF_URL}"></a>', {GIF_URL: _gif()})
    assert browser.show_media(QUrl(GIF_URL))
    dialog = next(iter(browser._media_dialogs))
    qtbot.waitUntil(dialog.isVisible)
    assert isinstance(dialog, QDialog)
    assert isinstance(dialog.findChild(QLabel, "documentation_media_image"), QLabel)
    viewer_movie = dialog._movie
    assert viewer_movie is not browser._movies[GIF_URL][0]
    assert bytes(dialog._buffer.data()) == _gif()
    qtbot.mouseClick(dialog._pause_button, Qt.MouseButton.LeftButton)
    assert viewer_movie.state() == QMovie.MovieState.Paused
    browser.set_content("<p>Next page</p>", {})
    assert not dialog.isVisible()
    assert viewer_movie.state() == QMovie.MovieState.NotRunning


def test_png_viewer_uses_natural_size(qtbot):
    browser = _browser(qtbot)
    browser.set_content(f'<a href="{PNG_URL}"><img src="{PNG_URL}"></a>', {PNG_URL: _png((240, 120))})
    assert browser.show_media(QUrl(PNG_URL))
    dialog = next(iter(browser._media_dialogs))
    image = dialog.findChild(QLabel, "documentation_media_image")
    assert image.pixmap().size().width() == 240
    assert image.pixmap().size().height() == 120
    assert not dialog._pause_button.isVisible()
    dialog.close()


def test_opening_another_viewer_closes_the_previous_movie(qtbot):
    browser = _browser(qtbot)
    browser.set_content(f'<a href="{GIF_URL}"><img src="{GIF_URL}"></a>', {GIF_URL: _gif()})
    assert browser.show_media(QUrl(GIF_URL))
    first = next(iter(browser._media_dialogs))
    first_movie = first._movie
    assert browser.show_media(QUrl(GIF_URL))
    second = next(iter(browser._media_dialogs))
    assert second is not first
    assert len(browser._media_dialogs) == 1
    assert not first.isVisible()
    assert first_movie.state() == QMovie.MovieState.NotRunning
    assert second.isVisible()
