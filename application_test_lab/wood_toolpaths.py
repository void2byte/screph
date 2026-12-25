"""Opt-in verification of the wood film's real coordinate data and frames."""
import os


def definitions():
    if os.environ.get("SCREPH_WOOD_FILM_EXPERIMENTS") != "1":
        return ()
    from PySide6.QtCore import QCoreApplication as T
    from .contracts import ScenarioDefinition
    return (ScenarioDefinition("experimental.wood-toolpaths", "External",
        T.translate("ApplicationTestLabCatalog", "Древесина: данные траекторий и визуализация"),
        T.translate("ApplicationTestLabCatalog", "Проверка исходных координат, трёх привязок по текстуре и кадров поясняющего фильма."),
        180, default_selected=False, mutates_workspace=True, capability="element-selection"),)


def create(context, parameters=None, parent=None):
    from .journeys.base import LiveJourneyExecution
    from .journeys.local_tasks import worker
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
    from experiments.wood_cnc_film.evidence import OUTPUT, prepare
    from experiments.wood_cnc_film.render import preview

    def workflow(ex):
        report = yield from worker(ex, prepare, operation="wood-coordinate-evidence", timeout_seconds=60)
        ex.check("Исходные координаты и перенос CNC Runtime", "passed", report["passed"], matches=report["passed"])
        yield from worker(ex, preview, operation="wood-storyboard-frames", timeout_seconds=45)
        window = QWidget(ex.selector, Qt.Window)
        window.setWindowTitle("Screph · Wood toolpath visualization · verification")
        layout = QVBoxLayout(window)
        label = QLabel(window)
        layout.addWidget(label)
        window.resize(1280, 760)
        ex.defer(window.deleteLater)
        ex.defer(window.close)
        window.show()
        paths = sorted((OUTPUT / "storyboard").glob("*.jpg"))
        ex.check("Кадры сценария", 9, len(paths), matches=len(paths) == 9)
        for path in paths:
            pixmap = QPixmap(str(path))
            assert not pixmap.isNull()
            label.setPixmap(pixmap.scaled(1248, 702, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            yield ex.wait(lambda: window.isVisible() and label.pixmap() is not None, "Кадр показан в живом окне")
            captured = OUTPUT / ("live-"+path.stem+".png")
            assert window.grab().save(str(captured))
            ex.check("Показ кадра "+path.stem, "1920×1080", f"{pixmap.width()}×{pixmap.height()}",
                     matches=pixmap.width() == 1920 and pixmap.height() == 1080)
        ex.final_evidence.update({"verification": str(OUTPUT / "verification.json"),
                                  "storyboard": str(OUTPUT / "storyboard.jpg"),
                                  "physical_machining": False, "source": "shared-chat archive"})

    return LiveJourneyExecution(context, scenario_id="experimental.wood-toolpaths", parameters=parameters or {},
                                journey=workflow, parent=parent, prepare=False, manage_canvas=False)
