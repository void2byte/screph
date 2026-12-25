# Guide: Selecting and Editing Elements

This guide describes how to select, create and modify elements on the Screph canvas. The
hotkeys in this guide are the default ones. You can change them in the "Keyboard
shortcuts" section of the settings window.

## 1. Working with Elements on the Canvas

The universal tool is on by default. It selects, creates, moves and resizes objects. The
Tools Panel also has separate tools for single actions.

*   **Selecting elements**:
    *   Click an element on the canvas or in the element tree to select it. If objects
        overlap, click the same place again to select the next one.
    *   With the universal tool or "Select" (`S`), `Ctrl`+click adds an object to the
        selection or removes it, and `Shift`+click adds an object.
    *   To select several objects with a frame, drag over an empty area with "Select". The
        frame selects the objects that are entirely inside it and replaces the previous
        selection.
    *   With either tool, `Shift`+drag adds the objects in the frame to the selection.
        `Alt`+drag from an empty area removes them from it.
    *   `Ctrl+A` on the canvas, or the same command in the `Edit` menu, selects every visible
        object of the image.

*   **Creating geometry**:
    *   Choose what to create in the "Create" list: an element, a container area, a feature
        and so on.
    *   Choose the shape on the Tools Panel: rectangle, ellipse (`E`), polygon (`P`) or
        lasso (`L`). The arrow on the lasso button switches between the regular and the
        magnetic lasso. The rectangle and the magnetic lasso have no default hotkey.
    *   Drag over an empty area to draw a rectangle, an ellipse or a regular lasso contour.
        For a polygon or a magnetic lasso, click to place points and finish with a
        double-click or `Enter`. `Esc` cancels the shape.
    *   To create an object on top of an existing one, hold `C` while you start drawing.

*   **Moving and resizing**:
    *   With the universal tool or "Select", drag an object to move it. If the object is
        part of a selection, the whole selection moves.
    *   The "Move" tool (`M`) moves the selected objects even where other objects overlap
        them.
    *   To resize an object, drag its edge or vertex with the universal tool or "Contour /
        size" (`R`).
    *   To edit the vertices of a polygon or a lasso contour, select it and turn on "Contour
        / size". Double-click the outline to add a vertex, double-click a vertex to delete
        it.

*   **Hierarchy and relations**:
    *   Turn on the "Relations" tool (`H`) and drag a line from the source to the target. The
        arrow on the tool button selects the relation type: "Hierarchy" makes the source the
        parent of the target, "Association" links objects without a parent.
    *   With the universal tool, select an object and drag the `↗` button next to it to the
        target.
    *   You can also choose `Create relation...` in the context menu of an element or
        feature.
    *   An element created entirely inside a container area automatically becomes its child.
        A new container area also becomes the parent of the elements entirely inside it,
        except those whose parent was set manually. Placing one regular element inside
        another does not create a hierarchy.

## 2. Other Actions with Elements

*   **Deleting elements**:
    *   Select one or more objects and click "Delete (Del)" on the Tools Panel, or press
        `Delete` while the canvas has the focus. Screph asks for confirmation unless
        "Simplified mode" is on in the settings.
    *   With "Contour / size", the `Delete` key removes the active vertex of a polygon or a
        lasso contour. To delete the whole object, switch to another tool or use the button.

*   **Information Panel**:
    *   The "Elements" tab contains the "Graph", "Tree" and "Datasets" tabs. "Tree" shows the
        names, IDs and hierarchy of the elements and their features.
    *   When an element is selected, "Element details" shows its markup type, main
        annotation, features and image series. You can edit the markup type and the main
        annotation there.
    *   To see or set the exact position and size, choose `Area actions -> Geometry…` in the
        context menu of the element, or press `Alt+Enter` on the canvas.
    *   The eye icon to the right of a name in the tree hides or shows the element together
        with its descendants, their features and relations. This is convenient when a large
        area covers small elements.
    *   A hidden element stays in the project. You cannot select it by clicking the canvas or
        draw a relation to it. A hidden container area still becomes the parent of elements
        created inside it.
    *   In the tree, `Ctrl`+click selects several objects and `Shift`+click selects a range.

*   **Element context menu**:
    *   Right-click an element in the tree or on the canvas to open actions for this element
        or the selected group.
    *   The menu selects the element (`Choose`), hides or shows it with its descendants
        (`Hide tree`, `Show tree`), locks or unlocks it, turns it into a container area
        (`Make area`), deletes it or its relations, expands or collapses its branch in the
        tree and refreshes the list.
    *   `Message Claude Code…` opens the message window with the element or the whole selected
        group already attached. The command names the connected agent. A feature, a relation, an
        empty place of the image, a timeline frame, a processing step and its result have the
        same command.
    *   If an element has several relations, `Delete relations` opens a list of these
        relations and the `Delete all relations` action.

## 3. Tips

*   **Magnifier**: To see small details, turn on the magnifier with the "Magnifier" button on
    the Tools Panel, `View -> Magnifier` or `Ctrl+M`. It enlarges the area around the mouse
    cursor.
*   **Undo/Redo**: Use the `Edit` menu or the hotkeys: `Ctrl+Z` to undo, `Ctrl+Y` or
    `Ctrl+Shift+Z` to redo. The same menu copies, pastes, selects all and deletes: these
    commands act on the objects of the image, or on the text while the cursor is in a text
    field. "Duplicate areas…" always works with the selected areas.
*   **Tool palette**: Right-click an empty part of the image to open the tool palette at the
    cursor. `Q` and `Shift`+right-click open it anywhere on the canvas.

---

See also: [Getting started](01_getting_started.md),
[Voice annotation](03_voice_annotation.md) and [Image series](05_image_series.md).
