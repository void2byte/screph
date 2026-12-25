"""Create frames through the tools palette, including remembered dataset class."""

from math import floor

from PySide6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QAction, QMouseEvent
from PySide6.QtWidgets import QAbstractButton, QComboBox, QApplication
from shiboken6 import isValid

from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.application.creation_tools import CreationIntent
from screen_selector.selector.domain.features import FeatureKind
from screen_selector.selector.ui.tools.panel_components.palette import CanvasToolPalette

from .geometry import same_bounds
from .selection import require


def choose_combo(combo, value):
    index = combo.findData(value)
    require(index >= 0 and combo.isEnabled(), f"Choice is unavailable: {value}")
    QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
    view = combo.view()
    require(view.isVisible(), f"Choice popup did not open: {value}")
    target = combo.model().index(index, combo.modelColumn(), combo.rootModelIndex())
    require(bool(target.flags() & Qt.ItemFlag.ItemIsEnabled),
            f"Choice row is disabled: {value}")
    # Disabled group headers count as model rows but arrow navigation skips
    # them. Navigate from the actual popup selection in either direction.
    for _ in range(combo.count()):
        if view.currentIndex() == target:
            break
        QTest.keyClick(view, Qt.Key.Key_Up if view.currentIndex().row() > index
                       else Qt.Key.Key_Down)
    require(view.currentIndex() == target, f"Keyboard could not reach choice: {value}")
    QTest.keyClick(view, Qt.Key.Key_Return)
    require(combo.currentData() == value, f"Combo did not select {value}")
    if combo.view().isVisible():
        QTest.keyClick(combo.view(), Qt.Key.Key_Escape)
    require(not combo.view().isVisible(), "Choice popup remained open")
    require(combo.currentData() == value, f"Choice changed while closing popup: {value}")


def _use_intent_menu(palette, interact):
    """Exercise the native menu while QToolButton's popup loop is active."""
    visited = []
    errors = []

    def use_menu():
        try:
            menu = palette.intent_menu
            require(menu.isVisible() and QApplication.activePopupWidget() is menu,
                    "Creation intent list did not open on the first click")
            visited.append(True)
            interact(menu)
        except Exception as error:
            errors.append(error)
        finally:
            palette.intent_menu.close()

    timer = QTimer(palette)
    timer.setSingleShot(True)
    timer.timeout.connect(use_menu)
    timer.start(0)
    QTest.mouseClick(palette.intent_button, Qt.MouseButton.LeftButton)
    timer.stop()
    timer.deleteLater()
    require(visited, "Creation intent list did not open on the first click")
    if errors:
        raise errors[0]


def _available_palette(scene, palette):
    if not isValid(palette) or not palette.isVisible():
        scene.key(Qt.Key.Key_Q)
        menus = tuple(getattr(scene.view, "_active_context_menus", ()))
        require(len(menus) == 1 and isinstance(menus[0], CanvasToolPalette),
                "Canvas palette did not reopen after choosing an intent")
        palette = menus[0]
    require(palette.isVisible() and QApplication.activePopupWidget() is palette,
            "Canvas palette is unavailable for the next intent")
    return palette


def _quick_palette(scene):
    scene.key(Qt.Key.Key_Q)
    menus = tuple(getattr(scene.view, "_active_context_menus", ()))
    require(len(menus) == 1 and isinstance(menus[0], CanvasToolPalette),
            "Q did not open the Canvas tool palette")
    palette = menus[0]
    require(palette.isVisible() and QApplication.activePopupWidget() is palette
            and palette.hasFocus(), "Canvas palette did not receive popup focus")
    yield "Quick palette opened from Canvas with focus"

    _use_intent_menu(palette, lambda menu: QTest.keyClick(menu, Qt.Key.Key_Escape))
    yield "Creation intent list opened on first click"

    yield "Escape closed the creation intent list"
    intent_menu = palette.intent_menu if isValid(palette) else None
    require(intent_menu is None or
            (not intent_menu.isVisible()
             and QApplication.activePopupWidget() is not intent_menu),
            "Escape did not close the creation intent list")
    palette = _available_palette(scene, palette)
    focus = QApplication.focusWidget()
    keyboard_in_palette = focus is palette or (
        focus is not None and palette.isAncestorOf(focus)
    )
    require(palette.isVisible() and QApplication.activePopupWidget() is palette
            and keyboard_in_palette,
            "Creation intent list did not return keyboard control to the available palette: "
            f"palette_visible={palette.isVisible()}, "
            f"popup={type(QApplication.activePopupWidget()).__name__ if QApplication.activePopupWidget() else None}, "
            f"focus={type(focus).__name__ if focus else None}")
    QTest.keyClick(focus, Qt.Key.Key_Escape)
    require(not palette.isVisible() and QApplication.activePopupWidget() is not palette,
            "Escape from the palette keyboard target did not close the palette")
    palette = _available_palette(scene, palette)

    action = scene.selector.tools_panel.creation_intent_actions[CreationIntent.SELECTION_AREA]
    _use_intent_menu(
        palette,
        lambda menu: QTest.mouseClick(menu, Qt.MouseButton.LeftButton,
                                      pos=menu.actionGeometry(action).center()),
    )
    yield "Selection Area chosen in the quick palette"
    require(scene.selector.tools_panel.current_creation_spec().intent is CreationIntent.SELECTION_AREA,
            "Selection Area choice did not update the creation intent")
    palette = _available_palette(scene, palette)

    action = scene.selector.tools_panel.creation_intent_actions[CreationIntent.ELEMENT]
    _use_intent_menu(
        palette,
        lambda menu: QTest.mouseClick(menu, Qt.MouseButton.LeftButton,
                                      pos=menu.actionGeometry(action).center()),
    )
    yield "Element creation intent restored"
    require(scene.selector.tools_panel.current_creation_spec().intent is CreationIntent.ELEMENT,
            "Element creation intent was not restored")
    palette = _available_palette(scene, palette)

    def click_outside(menu):
        corners = (QPoint(5, 5), QPoint(scene.view.width() - 5, 5),
                   QPoint(5, scene.view.height() - 5),
                   QPoint(scene.view.width() - 5, scene.view.height() - 5))
        outside = next((point for point in corners
                        if not palette.geometry().contains(scene.view.mapToGlobal(point))
                        and not menu.geometry().contains(scene.view.mapToGlobal(point))), None)
        require(outside is not None, "No Canvas point outside the open palette")
        global_point = scene.view.mapToGlobal(outside)
        event = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(menu.mapFromGlobal(global_point)), QPointF(global_point),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(menu, event)
        require(not menu.isVisible(), "Canvas click did not close the creation intent list")

    _use_intent_menu(palette, click_outside)
    require(not getattr(scene.view, "_active_context_menus", ()),
            "One Canvas click did not close the palette and intent list")
    yield "One Canvas click dismissed both popups"

    scene.key(Qt.Key.Key_Q)
    menus = tuple(getattr(scene.view, "_active_context_menus", ()))
    require(len(menus) == 1 and isinstance(menus[0], CanvasToolPalette),
            "Canvas palette did not reopen")
    QTest.keyClick(menus[0], Qt.Key.Key_Escape)
    yield "Canvas palette reopened and closed by Escape"
    focus = QApplication.focusWidget()
    popup = QApplication.activePopupWidget()
    require(scene.view.hasFocus(),
            "Canvas focus did not return after palette dismissal: "
            f"focus={type(focus).__name__ if focus else None}/"
            f"{focus.objectName() if focus else None}, "
            f"popup={type(popup).__name__ if popup else None}/"
            f"{popup.objectName() if popup else None}")


def _pixel_creation(scene, combo, x, y):
    canvas = scene.canvas
    scene.tool("universal")
    choose_combo(combo, CreationIntent.FEATURE_PIXEL.value)
    require(canvas.mode.value == "pick_pixel", "Pixel intent did not activate its tool")
    yield "Pixel intent activated from Universal"

    before = set(canvas.features_map)
    history_index = scene.history.stack.index()
    position = scene.view.map_widget_to_canvas(QPointF(scene.point(x, y)))
    point = (floor(position.x()), floor(position.y()))
    expected_rgb = list(canvas.image_source.image.pixelColor(*point).getRgb()[:3])
    scene.click(x, y)
    added = set(canvas.features_map).difference(before)
    require(len(added) == 1, "Click inside a frame did not create one pixel feature")
    feature_id = next(iter(added))
    feature = canvas.features_map[feature_id]
    require(feature.kind is FeatureKind.PIXEL and feature.point.as_tuple() == point
            and feature.color["rgb"] == expected_rgb, "Created pixel does not match the source")
    require(canvas.selection_subject == scene.subject("feature", feature_id),
            "The created pixel feature was not selected")
    require(scene.history.stack.index() == history_index + 1, "Pixel creation did not record one history command")
    yield f"Pixel {point} with RGB {expected_rgb} created inside a frame"

    scene.action("selectorUndoAction")
    require(feature_id not in canvas.features_map, "Undo did not remove the pixel feature")
    scene.action("selectorRedoAction")
    restored = canvas.features_map.get(feature_id)
    require(restored is not None and restored.point == feature.point and restored.color == feature.color,
            "Redo did not restore the pixel feature")
    yield "Pixel creation undone and restored"
    scene.action("selectorUndoAction")


def creation(scene, kinds):
    scene.tool("select")
    yield from _quick_palette(scene)
    for column, kind in enumerate(kinds):
        if kind == "dataset":
            from ..learning_flows import _create_live_classification_dataset
            store = _create_live_classification_dataset(
                scene.context, name="Canvas gesture test", class_id="class:canvas-live", class_name="Live region",
            )
            yield "Classification fixture opened through Learning workspace"
        combo = scene.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
        require(combo is not None, "Creation intent selector is missing")
        choose_combo(combo, {"ordinary": "element", "feature": "feature_region", "dataset": "dataset_area"}[kind])
        yield f"{kind}: creation intent chosen in tools palette"
        shape = scene.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect")
        require(shape is not None and shape.isEnabled(), "Rectangle tool is unavailable")
        QTest.mouseClick(shape, Qt.MouseButton.LeftButton)
        if kind == "dataset":
            bar = scene.selector.learning_workspace.dataset_target_bar
            choose_combo(bar.class_combo, "class:canvas-live")
            yield "Dataset class explicitly selected in target bar"
        else:
            # Leaving the dataset intent hides its target bar and moves the Canvas.
            # The next gesture must be aimed at the settled layout.
            yield f"{kind}: rectangle tool chosen"
        x = 20 + column * 200
        # Parent fixture tests that creating a dataset frame never infers hierarchy.
        parent = scene.add("ordinary", (x, 30, x+160, 200))
        before = set(scene.canvas.features_map if kind == "feature" else scene.canvas.elements_map)
        edges = set(scene.canvas.edges_map)
        scene.press(x+30, 70)
        scene.move(x+110, 150, held=True)
        yield f"{kind}: draw rectangle"
        scene.release(x+110, 150)
        yield f"{kind}: finish rectangle"
        objects = scene.canvas.features_map if kind == "feature" else scene.canvas.elements_map
        added = set(objects).difference(before)
        require(len(added) == 1, f"{kind}: gesture created {len(added)} frames")
        subject = scene.subject(kind, next(iter(added)))
        require(same_bounds(scene.bounds(subject), (x+30, 70, x+110, 150)), "Created geometry does not match gesture")
        if kind == "dataset":
            require(is_dataset_area(objects[subject.id]), "Dataset intent produced an ordinary frame")
            require(set(scene.canvas.edges_map) == edges, "Dataset creation inferred a hierarchy link")
            samples = store.list_samples(limit=10)
            require(len(samples) == 1 and samples[0].state.label_id == "class:canvas-live", "Dataset import lost selected class")
            require(scene.selector.learning_workspace.dataset_target_bar.class_combo.currentData() == "class:canvas-live", "Last class was not retained")
            yield "Dataset sample and remembered class verified"
        else:
            action = scene.selector.findChild(QAction, "selectorUndoAction")
            focus = QApplication.focusWidget()
            route = action.toolTip() if action is not None else "missing"
            before_undo = (scene.history.stack.index(), scene.history.undo_text,
                           type(focus).__name__, focus.objectName() if focus else "")
            scene.action("selectorUndoAction")
            yield f"{kind}: Undo creation; route={route}; before={before_undo}; after={scene.history.stack.index()}"
            # Project Undo restores the canonical collections atomically. A
            # dictionary captured before Undo is no longer the live document.
            restored = scene.canvas.features_map if kind == "feature" else scene.canvas.elements_map
            require(subject.id not in restored, "Undo did not remove created frame")
        if kind == "feature":
            yield from _pixel_creation(scene, combo, x + 70, 110)
        scene.hide(parent)
