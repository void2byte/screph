"""The lesson project: 40 photographs of five species, every flower outlined and linked to a sample.

The photographs come from the bundled ``flowers_mini`` set (CC BY 2.0, authors in its LICENSE).
Preparation uses the owners' commands: a finite Capture folder import and Canvas elements with
relations. One sunflower stays without an outline and a link; the lesson finds and completes it.
"""
from __future__ import annotations

from dataclasses import dataclass
from shutil import copyfile
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from utils.app_paths import get_resource_file

from ..journeys.base import PrerequisiteUnavailable
from ..program_overview.capture_scope import ProjectCaptureScope


@dataclass(frozen=True)
class Shot:
    """One photograph and the flower's outline in shares of its width and height."""
    number: int
    left: float
    top: float
    right: float
    bottom: float

    def bounds(self, width, height):
        return (round(self.left * width), round(self.top * height),
                round(self.right * width), round(self.bottom * height))


@dataclass(frozen=True)
class Species:
    key: str      # class prefix of the bundled file names
    folder: str   # the clip name on the timeline and on the map
    flower: str
    shots: tuple  # the first one is the sample of the species


def _shots(*rows):
    return tuple(Shot(*row) for row in rows)


SPECIES = (
    Species("daisy", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Ромашки"),
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Ромашка"),
            _shots((40, .17, .18, .82, .87), (16, .04, .06, .95, .97), (18, .12, .17, .52, .80),
                   (19, .28, .18, .56, .67), (20, .31, .16, .62, .51), (14, .27, .13, .96, .97),
                   (53, .11, .36, .62, .93), (58, .15, .06, .79, .90))),
    Species("tulips", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Тюльпаны"),
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Тюльпан"),
            _shots((45, .18, .05, .75, .89), (9, .17, .13, .55, .69), (10, .20, .20, .45, .66),
                   (17, .38, .28, .65, .68), (28, .42, .20, .75, .66), (36, .37, .57, .74, .90),
                   (54, .32, .09, .95, .90), (37, .03, .18, .32, .66))),
    Species("sunflowers", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Подсолнухи"),
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Подсолнух"),
            # The map keeps frames without markup only next to the open one: two steps at most.
            _shots((9, .05, .06, .79, .99), (18, .27, .08, .76, .88), (20, .37, .14, .87, .92),
                   (32, .27, .0, .78, .62), (45, .23, .09, .87, .93), (57, .04, .04, .89, .66),
                   (54, .28, .14, .62, .74), (13, .21, .23, .50, .58))),
    Species("roses", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Розы"),
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Роза"),
            _shots((26, .27, .0, .98, .97), (3, .21, .13, .79, .78), (4, .11, .05, .79, .95),
                   (5, .12, .05, .58, .81), (17, .22, .22, .79, .90), (27, .17, .18, .73, .84),
                   (44, .03, .12, .96, .92), (56, .10, .19, .89, .87))),
    Species("dandelion", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Одуванчики"),
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Одуванчик"),
            _shots((29, .17, .14, .95, .87), (9, .22, .04, .85, .94), (14, .11, .13, .90, .86),
                   (24, .02, .11, .66, .93), (34, .34, .12, .61, .51), (47, .30, .18, .73, .46),
                   (57, .34, .22, .79, .81), (58, .08, .07, .92, .90))),
)
LESSON = "sunflowers"  # the species the lesson works with
MISSED = 20            # the photograph of that species left without an outline
IMAGES = ("learning_workspace", "demo_assets", "flowers_mini", "images")


def text(value):
    return QCoreApplication.translate("ApplicationTestLabCatalog", value)


class FolderCaptureScope(ProjectCaptureScope):
    """Finite image folders with exact Capture ownership; folders import in the background."""

    def import_folders(self, folders, count):
        if self.closed or self._owned_binding is not None:
            raise RuntimeError("The lesson Capture scope was already used")
        self._require_idle()
        self._require_empty()
        for folder in folders:
            folder.resolve(strict=True).relative_to(self.ex.output.resolve())
        if not self.source.replace_media_sources([str(folder) for folder in folders]):
            raise AssertionError("Capture did not accept the lesson folders")

        def imported():
            return self.widget.get_frame_count() == count and not (
                self.widget.has_pending_media_import() or self.source.is_media_update_pending
                or self.source.has_active_media_import())
        try:
            yield self.ex.wait(imported, "Папки с фотографиями импортированы в Capture", 60)
        finally:
            self._owned_binding = self._binding()
            self._owned_settings = self._settings_binding()


class FlowerProject:
    """Builds the project in the disposable Canvas of the run and names the lesson's objects."""

    def __init__(self, ex):
        self.ex, self.canvas = ex, ex.canvas
        self.capture = ex.selector.screen_capture_widget
        self.capture_scope = None
        self.frame_refs = {}  # (species key, number) -> timeline index
        self.elements = {}    # (species key, number) -> element id

    @property
    def lesson(self):
        return next(item for item in SPECIES if item.key == LESSON)

    @property
    def sample(self):
        return self.lesson.shots[0]

    @property
    def missed(self):
        return next(shot for shot in self.lesson.shots if shot.number == MISSED)

    def index(self, shot):
        return self.frame_refs[LESSON, shot.number]

    def build(self):
        folders = self._copy_photographs()
        self._clear_canvas()
        self.capture_scope = FolderCaptureScope(self.ex)
        yield from self.capture_scope.import_folders(folders, sum(len(item.shots) for item in SPECIES))
        self._outline()
        self._link()

    def _copy_photographs(self):
        """Timeline order is the order of the names, so each folder starts with its sample."""
        source = get_resource_file(*IMAGES)
        root = self.ex.output / "flowers"
        folders, index = [], 0
        for item in SPECIES:
            folder = root / text(item.folder)
            folder.mkdir(parents=True)
            folders.append(folder)
            for place, shot in enumerate(item.shots, 1):
                name = f"{item.key}-{shot.number:03d}.jpg"
                original = source / name
                if not original.is_file():
                    raise PrerequisiteUnavailable("Набор учебных фотографий не установлен: " + str(source))
                copyfile(original, folder / f"{place:02d}-{name}")
                self.frame_refs[item.key, shot.number] = index
                index += 1
        return folders

    def _clear_canvas(self):
        """The lesson owns the whole map; ``CanvasScene`` returns the previous project on close."""
        from screen_selector.selector.application.undo.canvas_project_state import (
            capture_canvas_project_state, restore_canvas_project_state,
        )
        state = capture_canvas_project_state(self.canvas)
        for name in ("elements", "features", "feature_matches", "markup_groups", "edges", "graph_nodes"):
            state[name] = {}
        for name in ("hidden_element_ids", "hidden_feature_ids", "hidden_edge_ids", "locked_canvas_objects"):
            state[name] = set()
        state["graph_edges"] = []
        restore_canvas_project_state(self.canvas, state)

    def _outline(self):
        from PySide6.QtGui import QImage

        from screen_selector.selector.domain.models import ScreenElement

        mapping = self.capture.controller.model.frame_manager.timeline_mapping_service()
        for item in SPECIES:
            for place, shot in enumerate(item.shots, 1):
                index = self.frame_refs[item.key, shot.number]
                ref = mapping.resolve_placement(index).source_frame_ref
                if item.key == LESSON and shot.number == MISSED:
                    continue
                path = self.ex.output / "flowers" / text(item.folder) / f"{place:02d}-{item.key}-{shot.number:03d}.jpg"
                size = QImage(str(path)).size()
                element = ScreenElement(
                    *shot.bounds(size.width(), size.height()), uuid_val=str(uuid4()),
                    name=text(item.flower) if place > 1 else self.sample_name(item),
                    properties={"geometry_source_frame_ref":
                                f"{ref.asset_id}@{ref.asset_revision_id}:{int(ref.source_frame_ordinal)}",
                                "geometry_source_size_px": {"w": size.width(), "h": size.height()}})
                self.canvas.graph_manager.add_element(element)
                self.elements[item.key, shot.number] = str(element.id)

    @staticmethod
    def sample_name(item):
        return text(item.flower) + ": " + text(QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "образец"))

    def _link(self):
        from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType
        from screen_selector.selector.domain.selection_subject import SelectionSubject

        service = self.canvas._relation_service()
        for item in SPECIES:
            sample = SelectionSubject.element(self.elements[item.key, item.shots[0].number])
            for shot in item.shots[1:]:
                identity = self.elements.get((item.key, shot.number))
                if identity is None:
                    continue
                subject = SelectionSubject.element(identity)
                if service.create_edge(EdgeEndpoint(subject.kind, subject.id),
                                       EdgeEndpoint(sample.kind, sample.id),
                                       edge_type=EdgeType.ASSOCIATION) is None:
                    raise AssertionError("The lesson relation was not created")
        self.canvas.update_view()
        self.canvas.elements_changed_signal.emit()
        self.canvas.edges_changed_signal.emit()
