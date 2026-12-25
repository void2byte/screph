"""Bounded restoration after widget-owned catalogue and preview receipts."""
from PySide6.QtCore import QObject, QTimer, Slot
from shiboken6 import isValid


class BrowserPresentationRestoration(QObject):
    """A child of the page that deletes itself once the presentation is restored.

    It must not keep a Python reference to the page. Such a reference can be the
    last one: deleting this object would then release the page, the page would
    delete its children, and this object would be destroyed twice, which aborts
    the process.
    """

    def __init__(self, page, selected_path, scrolls, splitters):
        super().__init__(page)
        self.selected_path = selected_path
        self.scrolls, self.splitters = scrolls, splitters
        self.catalog_observed = False
        self.closed = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.close)
        page.browser.catalog_changed.connect(self.catalog_ready)
        page.browser.preview_changed.connect(self.preview_ready)
        self.timer.start(45000)
        self.finish_timer = QTimer(self)
        self.finish_timer.setSingleShot(True)
        self.finish_timer.timeout.connect(self.finish)

    @property
    def page(self):
        return self.parent()

    def current_selection(self):
        return (isValid(self.page) and isValid(self.page.browser)
                and (not self.selected_path or self.page.browser._selected_path == self.selected_path))

    @Slot()
    def catalog_ready(self):
        if self.closed:
            return
        # A subsequent user/context selection owns its own presentation.
        if not self.current_selection():
            self.close()
            return
        self.catalog_observed = True
        self.restore_positions()
        if not self.page.browser._preview_loading:
            self.finish_timer.start(0)

    @Slot()
    def preview_ready(self):
        if self.closed or not self.catalog_observed:
            return
        if not self.current_selection():
            self.close()
            return
        # The owner has already applied both text and status. One owned queued
        # callback lets Qt settle their layout before restoring scroll positions.
        self.finish_timer.start(0)

    def restore_positions(self):
        for splitter, sizes in self.splitters.items():
            if isValid(splitter):
                splitter.setSizes(sizes)
        for area, (x, y) in self.scrolls.items():
            if isValid(area):
                area.horizontalScrollBar().setValue(x)
                area.verticalScrollBar().setValue(y)

    @Slot()
    def finish(self):
        if self.closed:
            return
        if self.current_selection():
            self.restore_positions()
        self.close()

    @Slot()
    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.finish_timer.stop()
        if isValid(self.page) and isValid(self.page.browser):
            self.page.browser.catalog_changed.disconnect(self.catalog_ready)
            self.page.browser.preview_changed.disconnect(self.preview_ready)
        self.deleteLater()
