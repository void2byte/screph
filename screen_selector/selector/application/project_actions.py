from PySide6.QtCore import QCoreApplication


class ProjectActions:
    def __init__(self, main_window, canvas_controller):
        self.mw = main_window
        self.canvas = canvas_controller

    def mark_dirty(self):
        history = getattr(self.mw, "project_undo_service", None)
        if history is not None:
            history.mark_external_dirty()
        self.mw.unsaved_changes = True

    def mark_clean(self):
        history = getattr(self.mw, "project_undo_service", None)
        if history is not None:
            history.mark_saved()
        self.mw.unsaved_changes = False

    def handle_save_project(self):
        if self.canvas.save_project():
            self.mark_clean()
            self.mw.update_status_bar(
                QCoreApplication.translate(
                    "ProjectActions",
                    "Проект успешно сохранен.",
                )
            )
        else:
            self.mw.update_status_bar(
                QCoreApplication.translate(
                    "ProjectActions",
                    "Сохранение проекта отменено или не удалось.",
                )
            )

    def on_project_loaded(self):
        self.mark_clean()
        self.mw.update_status_bar(
            QCoreApplication.translate(
                "ProjectActions",
                "Проект успешно загружен.",
            )
        )
