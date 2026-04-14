class ProjectActions:
    def __init__(self, main_window, canvas_controller):
        self.mw = main_window
        self.canvas = canvas_controller

    def mark_dirty(self):
        if not self.mw.unsaved_changes:
            self.mw.unsaved_changes = True
            self.mw.setWindowTitle(self.mw.windowTitle() + " *")

    def mark_clean(self):
        if self.mw.unsaved_changes:
            self.mw.unsaved_changes = False
            title = self.mw.windowTitle()
            if title.endswith(" *"):
                self.mw.setWindowTitle(title[:-2])

    def handle_save_project(self):
        if self.canvas.save_project():
            self.mark_clean()
            self.mw.update_status_bar("Проект успешно сохранен.")
        else:
            self.mw.update_status_bar("Сохранение проекта отменено или не удалось.")

    def on_project_loaded(self):
        self.mark_clean()
        self.mw.update_status_bar("Проект успешно загружен.")
