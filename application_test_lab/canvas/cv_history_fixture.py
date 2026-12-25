"""Keep temporary frame IDs from restoring another scenario's CV recipe."""


class CVHistoryFixture:
    def __init__(self, manager):
        self.manager = manager
        # Retain the original objects outside the live manager. Test jobs may
        # write their own history without cloning large, unchanged image arrays.
        self.states = list(manager._history)
        self.index = manager.current_index
        self.selection = manager._active_selection_element_id
        self.context = manager._active_context
        self.prepared = False

    def prepare(self):
        self.prepared = True
        self.manager.clear()

    def restore(self):
        if not self.prepared:
            return
        self.manager._history = list(self.states)
        self.manager._current_index = self.index
        self.manager._active_selection_element_id = self.selection
        self.manager._active_context = self.context
        self.prepared = False
        self.manager.history_changed.emit()
