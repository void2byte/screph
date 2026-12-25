"""Offline media rendering for the embedded documentation browser."""

from __future__ import annotations

from collections.abc import Mapping

from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QByteArray, QBuffer, QEvent, QIODevice, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QImage, QMovie, QPixmap, QTextDocument
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
)


class _MediaDialog(QDialog):
    """Show one cached image at its natural size, with its own GIF playback."""

    def __init__(self, data: bytes, animated: bool, parent: QTextBrowser):
        super().__init__(parent)
        self.setObjectName("documentation_media_dialog")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._movie: QMovie | None = None
        self._buffer: QBuffer | None = None

        layout = QVBoxLayout(self)
        self._image = QLabel(self)
        self._image.setObjectName("documentation_media_image")
        self._image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        area = QScrollArea(self)
        area.setObjectName("documentation_media_scroll_area")
        area.setWidgetResizable(False)
        area.setWidget(self._image)
        layout.addWidget(area, 1)

        controls = QHBoxLayout()
        self._pause_button = QPushButton(self)
        self._pause_button.setObjectName("documentation_media_pause")
        self._pause_button.clicked.connect(self._toggle_pause)
        controls.addWidget(self._pause_button)
        controls.addStretch(1)
        layout.addLayout(controls)

        if animated:
            self._buffer = QBuffer(self)
            self._buffer.setData(QByteArray(data))
            self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            self._movie = QMovie(self._buffer, QByteArray(b"gif"), self)
            self._image.setMovie(self._movie)
            self._movie.start()
        else:
            pixmap = QImage.fromData(data)
            self._image.setPixmap(QPixmap.fromImage(pixmap))
        self._image.adjustSize()
        self._pause_button.setVisible(animated)
        self.resize(min(max(self._image.width() + 48, 320), 1100), min(max(self._image.height() + 96, 240), 800))
        self._retranslate()

    def _retranslate(self) -> None:
        self.setWindowTitle(self.tr("Иллюстрация документации"))
        self._image.setAccessibleName(self.tr("Иллюстрация документации"))
        paused = self._movie is not None and self._movie.state() == QMovie.MovieState.Paused
        set_compact_icon(
            self._pause_button,
            self.tr("Продолжить анимацию") if paused else self.tr("Приостановить анимацию"),
            glyph="play" if paused else "pause",
        )

    def _toggle_pause(self) -> None:
        if self._movie is None:
            return
        self._movie.setPaused(self._movie.state() != QMovie.MovieState.Paused)
        self._retranslate()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate()

    def closeEvent(self, event) -> None:
        if self._movie is not None:
            self._movie.stop()
        super().closeEvent(event)

    def hideEvent(self, event) -> None:
        if self._movie is not None:
            self._movie.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._movie is not None and self._movie.state() == QMovie.MovieState.NotRunning:
            self._movie.start()


class DocumentationBrowser(QTextBrowser):
    """QTextBrowser that displays only media supplied with the current page."""

    has_animations_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._resources: dict[str, bytes] = {}
        self._image_sizes: dict[str, tuple[int, int]] = {}
        self._movies: dict[str, tuple[QMovie, QBuffer]] = {}
        self._media_dialogs: set[_MediaDialog] = set()
        self._animations_enabled = True
        self._has_animations = False
        self._updating_image_sizes = False

    def set_content(self, html: str, resources: Mapping[str, bytes]) -> None:
        self._close_media_dialogs()
        self._clear_movies()
        self._resources = dict(resources)
        self._image_sizes.clear()
        for url, data in self._resources.items():
            image = QImage.fromData(data)
            if not image.isNull():
                self._image_sizes[url] = (image.width(), image.height())

        # QTextDocument may retain resources from the previous page. A fresh
        # document ensures removed URLs cannot display stale bytes.
        self.setDocument(QTextDocument(self))
        self.setHtml(html)
        self._fit_images()

        used_urls = self._used_image_urls()
        for url in used_urls:
            if url.lower().endswith(".gif") and url in self._resources:
                self._create_movie(url, self._resources[url])
        has_animations = bool(self._movies)
        if has_animations != self._has_animations:
            self._has_animations = has_animations
            self.has_animations_changed.emit(has_animations)
        self._sync_movies()

    def loadResource(self, resource_type: int, name: QUrl):
        # In particular, never delegate missing URLs to QTextBrowser: its
        # default loader can read local files.
        data = self._resources.get(name.toString(QUrl.FullyEncoded))
        return QByteArray(data) if data is not None else QByteArray()

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        self._sync_movies()

    def show_media(self, url: QUrl) -> bool:
        key = url.toString(QUrl.FullyEncoded)
        data = self._resources.get(key)
        if data is None or key not in self._image_sizes:
            return False
        self._close_media_dialogs()
        dialog = _MediaDialog(data, key.lower().endswith(".gif"), self)
        self._media_dialogs.add(dialog)
        dialog.destroyed.connect(lambda _obj=None, item=dialog: self._media_dialogs.discard(item))
        dialog.show()
        return True

    def _used_image_urls(self) -> set[str]:
        urls: set[str] = set()
        block = self.document().begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                fmt = iterator.fragment().charFormat()
                if fmt.isImageFormat():
                    urls.add(fmt.toImageFormat().name())
                iterator += 1
            block = block.next()
        return urls

    def _fit_images(self) -> None:
        if self._updating_image_sizes:
            return
        self._updating_image_sizes = True
        try:
            available = max(1, self.viewport().width() - 24)
            cursor = self.textCursor()
            old_position = cursor.position()
            old_anchor = cursor.anchor()
            scroll = self.verticalScrollBar().value()
            block = self.document().begin()
            while block.isValid():
                iterator = block.begin()
                while not iterator.atEnd():
                    fragment = iterator.fragment()
                    fmt = fragment.charFormat()
                    if fmt.isImageFormat():
                        image_fmt = fmt.toImageFormat()
                        dimensions = self._image_sizes.get(image_fmt.name())
                        if dimensions:
                            width, height = dimensions
                            rendered_width = min(width, available)
                            rendered_height = max(1, round(height * rendered_width / width))
                            if image_fmt.width() != rendered_width or image_fmt.height() != rendered_height:
                                edit = self.textCursor()
                                edit.setPosition(fragment.position())
                                edit.setPosition(fragment.position() + fragment.length(), edit.MoveMode.KeepAnchor)
                                image_fmt.setWidth(rendered_width)
                                image_fmt.setHeight(rendered_height)
                                edit.setCharFormat(image_fmt)
                    iterator += 1
                block = block.next()
            cursor.setPosition(old_anchor)
            cursor.setPosition(old_position, cursor.MoveMode.KeepAnchor)
            self.setTextCursor(cursor)
            self.verticalScrollBar().setValue(scroll)
        finally:
            self._updating_image_sizes = False

    def _create_movie(self, url: str, data: bytes) -> None:
        buffer = QBuffer(self)
        buffer.setData(QByteArray(data))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        movie = QMovie(buffer, QByteArray(b"gif"), self)
        if not movie.isValid():
            buffer.deleteLater()
            movie.deleteLater()
            return
        movie.frameChanged.connect(lambda _frame, key=url, current=movie: self._show_frame(key, current))
        self._movies[url] = (movie, buffer)

    def _show_frame(self, url: str, movie: QMovie) -> None:
        if self._movies.get(url, (None, None))[0] is not movie:
            return
        frame = movie.currentImage()
        if frame.isNull():
            return
        self.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(url), frame)
        self.document().markContentsDirty(0, self.document().characterCount())
        self.viewport().update()

    def _sync_movies(self) -> None:
        play = self._animations_enabled and self.isVisible()
        for movie, _buffer in self._movies.values():
            if play:
                if movie.state() == QMovie.MovieState.NotRunning:
                    movie.start()
                elif movie.state() == QMovie.MovieState.Paused:
                    movie.setPaused(False)
            elif movie.state() == QMovie.MovieState.Running:
                movie.setPaused(True)

    def _clear_movies(self) -> None:
        for movie, buffer in self._movies.values():
            movie.stop()
            movie.frameChanged.disconnect()
            movie.deleteLater()
            buffer.close()
            buffer.deleteLater()
        self._movies.clear()

    def _close_media_dialogs(self) -> None:
        for dialog in tuple(self._media_dialogs):
            dialog.close()
        self._media_dialogs.clear()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_images()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_movies()
        # A QStackedWidget shows children before all ancestors are visible.
        # Reconcile again after that transition, still honoring pause/hidden.
        QTimer.singleShot(0, self, self._sync_movies)

    def hideEvent(self, event) -> None:
        for movie, _buffer in self._movies.values():
            movie.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._close_media_dialogs()
        self._clear_movies()
        self._resources.clear()
        self._image_sizes.clear()
        super().closeEvent(event)
