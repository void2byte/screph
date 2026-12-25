"""Wait for the owned editor's document and background shutdown callbacks."""
from shiboken6 import isValid


class OwnedCodeWindowCleanup:
    def __init__(self, *, valid=isValid):
        self.window = None
        self.requested = False
        self.valid = valid

    def bind(self, window):
        if self.requested:
            raise RuntimeError("Cannot open an editor during cleanup")
        if self.window is not None and window is not self.window:
            raise RuntimeError("Screph Code returned another workspace window")
        self.window = window

    def poll(self):
        if self.window is None or not self.valid(self.window):
            return True
        if not self.requested:
            self.requested = True
            # A false result starts the production async close workflow. Its
            # callbacks retry close after documents and workers have settled.
            self.window.close()
        return not self.valid(self.window)
