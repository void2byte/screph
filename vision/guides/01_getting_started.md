# Guide: Getting Started with Screph

This guide shows the main window of Screph and the path from a screenshot to a saved
project.

## 1. Interface Overview

Annotation is done in the workspace window. To open it, choose `Open Screph` in the menu
of the tray icon. The window consists of several areas:

*   **Canvas**: The central area with the current screenshot or image. You create and edit
    objects here: rectangles, ellipses, polygons, freehand and magnetic contours.
*   **Tools Panel**: Contains the canvas tools, the "Create" list and the buttons for
    screenshots, voice annotation, the magnifier, zoom, the project and settings.
*   **Information Panel**: The "Elements" tab shows the graph and the tree of elements and
    the properties of the selected object or relation. The "Diagnostics" and "Image" tabs
    are next to it.
*   **Screen Capture Panel**: The lower panel with the "Image workspace" title. The
    "Capture" tab holds the image source and the timeline, the "Computer vision" tab holds
    image processing.
*   **Main Menu**: `File` creates, opens and saves projects, lists the recent ones, shows the
    folder of the open project and opens its result and the settings. `Edit` undoes and
    redoes, copies, pastes, selects and deletes. `View` shows and hides the panels and the
    magnifier.
*   **Voice Annotation Widget**: Records and recognizes a spoken description of an object.
    It appears when voice annotation starts.

## 2. Basic Steps

1.  **Capturing the Screen or Opening an Image**:
    *   To take a screenshot, press `F5` or click "Screenshot (F5)" on the Tools Panel. From
        any application, press `Ctrl+Alt+S` or choose
        `Screenshot: region, window, or screen` in the tray menu. Screen capture works on
        Windows and in an X11 session on Linux.
    *   To open an image from a file, go to the "Capture" tab, choose "Files / folders" in
        the "Source:" list and click "Select files and folders".

2.  **Creating and Editing Objects**:
    *   The universal tool is on by default. Drag over an empty area to create an object.
        Click an object to select it, drag it to move it, drag its edge or vertex to
        resize it.
    *   Choose what to create in the "Create" list: an element, a container area, a feature
        and so on. Choose the shape on the Tools Panel: rectangle, ellipse (`E`), polygon
        (`P`) or lasso (`L`). The rectangle and the magnetic lasso have no default hotkey.
        Finish a polygon with a double-click or `Enter`; `Esc` cancels the shape.
    *   To create an object on top of an existing one, hold `C` and drag.
    *   Separate tools are available for single actions: "Select" (`S`), "Move" (`M`) and
        "Contour / size" (`R`).
    *   With the universal tool or "Select", `Ctrl`+click adds an object to the selection or
        removes it, and `Shift`+click adds an object. To select with a frame, drag over an
        empty area with "Select", or hold `Shift` and drag with either tool. The frame
        selects the objects that are entirely inside it.

3.  **Relations and Hierarchy**:
    *   Turn on the "Relations" tool (`H`) and drag a line from the source to the target. The
        arrow on the tool button selects the relation type: "Hierarchy" makes the source the
        parent of the target, "Association" links objects without a parent.
    *   You can also choose `Create relation...` in the context menu of an element or
        feature.

4.  **Voice Annotation**:
    *   Select an object and click "Voice annotation of the selected object" on the Tools
        Panel (the microphone icon). See [Voice annotation](03_voice_annotation.md).
    *   By default, voice annotation also starts after you create an element or a feature. To
        turn this off, clear "Show voice annotation automatically after canvas actions" in
        `Annotation settings -> Selection`.

5.  **Saving Your Work**:
    *   Choose `File -> Save Project` or press `Ctrl+S`. On the first save, Screph asks for
        the project name and creates a project folder with a JSON file. By default, later
        saves go to the same project. See
        [Saving and loading projects](04_saving_loading_projects.md).

## 3. Settings

The "Settings" button on the Tools Panel and the `Settings` item in the tray menu open the
"Screph — Settings and tools" window. The sections are listed on the left:

*   "Annotation settings": selection, the magnifier, the interface, files and formats.
*   "Speech Recognition": speech recognition for voice annotation.
*   "Keyboard shortcuts": see the next section.

## 4. Hotkeys

The "Keyboard shortcuts" section of the settings window lists the commands with their
hotkeys and lets you change them. The hotkeys in this guide are the default ones. The
single-letter tool keys work on the canvas.

---

The other guides in this folder describe [selecting and editing
elements](02_element_selection.md) and [image series](05_image_series.md).
