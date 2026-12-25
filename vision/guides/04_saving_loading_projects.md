# Guide: Saving and Loading Projects

Screph saves a project as a folder on disk. A project includes the image and the timeline,
the elements and features with their properties, relations and annotations, and the
computer vision results.

## 1. Saving a Project

*   **Save Project**:
    *   **Access**: `File -> Save Project`, `Ctrl+S` or the "Save" button on the Tools Panel.
        A badge on the button marks unsaved changes.
    *   **State**: The line under the project name on the Tools Panel tells whether the project
        is saved, has changes or could not be written. The window title also starts with the
        project name: `●` before it means unsaved work, `!` means a failed save or a missing
        file. Frames that you record, import or clear are changes too.
    *   **Python environment**: A line under the state tells when saving also checks the Python
        environment of the project code and prepares it if needed. The first preparation takes
        a few minutes and may download missing components. Click the line to open the save
        settings.
    *   **First save**: Screph asks for the project name and creates a folder with this name.
        The name can be in any language and contain spaces and brackets. The characters
        `< > : " / \ | ? *`, a dot at the end and names reserved by Windows, such as `CON`, are
        refused: Screph gives the reason and keeps what you typed so that you can correct it.
        The suggested name, such as `project_1`, is not in use yet.
    *   **Name already in use**: If you enter the name of another project from the same folder,
        Screph asks what to do. "Replace" saves your work over that project, and its image and
        annotations are lost. "Choose another name" returns you to the name. "Cancel" saves
        nothing.
    *   **Later saves**: By default, Screph writes to the same project and asks nothing.
    *   You can save an image without annotations. An empty project cannot be saved.
    *   If the save settings open Code after saving, use "Save only" in the arrow menu of the
        "Save" button to save without opening Code.

*   **Save a Copy Under Another Name**:
    *   The `File` menu has no "Save as" command. Press `Ctrl+O` to open the "Project manager"
        window, go to the "Details" tab, click "Save as new" and enter a name.
    *   Screph creates the new project in the folder shown in the "Projects folder:" field.
        The original project stays as it was, and you continue working in the new one. A name
        that is already in use is refused here.

*   **Save Settings**:
    *   **Access**: `File -> Save settings...`.
    *   The "How to save the project" list on the "Project and features" tab has three
        options. The first one, the default, saves to the current project. The second one asks
        for a name on every save and creates a subproject inside the current project folder.
        The third one also asks for a name every time and lets you choose between a separate
        project and a subproject. With any option, Screph asks before it replaces another
        project.

**Project Files**: The project folder contains `<name>.json`, which is the file to open, and
the `SCREPH_SOURCE_PROJECT` folder with the full project data. The JSON file refers to that
folder, so keep them together. Screph also puts the files for the coding agent in the project
folder.

**Project Location**: By default, new projects are created in the `projects` folder inside the
Screph data folder. To use another folder, set "Initial folder for manual saving:" in
`Annotation settings -> Files and formats`. Existing projects stay where they are.

## 2. Loading a Project

*   **Load Project**:
    *   **Access**: `File -> Load Project`, `Ctrl+O` or the "Open project" button on the Tools
        Panel. The "Project manager" window opens.
    *   Select a project on the "Projects" tab and click "Open", or double-click the project.
    *   The window starts with the default projects folder. If your projects are in another
        folder, click "Select..." next to the "Projects folder:" field.
    *   To open a project file directly, click "Select file..." on the "Details" tab and choose
        `<name>.json` in the project folder.
    *   The arrow next to the "Open project" button opens a menu with recent projects,
        workspace folders and the choice of a project file. Recent projects and the choice of a
        file are also in the `File` menu. The recent list holds the projects you opened and
        saved.
    *   The `File` menu can also show the folder of the current project in the file manager.

*   **Unsaved Changes**: If the current project has unsaved changes, Screph asks about them
    before it opens another one, wherever you open it from: the "Project manager" window, the
    "Open project" button menu or the recent projects list in the tray menu.
    *   "Save" saves the current project and then opens the other one. If the save is cancelled
        or fails, the current project stays open.
    *   "Don't save" opens the other project, and the unsaved changes are lost.
    *   "Cancel" leaves the current project open.
    *   Screph also asks about work that is not linked to a saved project yet, for example
        after it was restored from the autosave.
    *   The recent projects list in the tray menu is off by default; to turn it on, select
        "Show recent projects" in `Tray settings`.

*   **Restrictions**: You cannot open a project while a recording or a media import is running.

## 3. New Project

*   **Access**: `File -> New project` or the "New project" button on the Tools Panel.
*   **Action**: Clears the image, the timeline and all annotations. Projects saved on disk are
    not changed.
*   **Confirmation**: If the current project contains any data, even already saved, Screph asks
    what to do: "Save project", "Continue without saving" or cancel.

## 4. Autosave

Screph writes an autosave after changes to the project and when you close the workspace
window. Closing the window therefore does not ask you to save. The next time the window opens,
Screph restores the autosave.

*   **Autosave does not replace saving.** Screph keeps one autosave, and it always holds the
    latest work. After you create or open another project, the autosave is overwritten.
*   **The restored work is not linked to the saved project.** The Tools Panel and the title say
    that this is restored work instead of a project name. `Ctrl+S` asks for a name and
    creates a separate project. To write the restored work to an existing project, press
    `Ctrl+O`, right-click that project, choose "Save here" and confirm. If you had already saved
    all changes, just open the project and answer "Don't save": Screph cannot tell that the
    restored work is already in that project.
*   **Recovering an autosave manually**: On the "Autosaves" tab of the "Project manager" window,
    right-click the autosave and choose "Restore autosave". Screph creates a separate project
    from it; open that project from the "Projects" tab.
*   **Autosave folder**: Set "Autosave directory:" in `Annotation settings -> Interface`. The
    change takes effect the next time the workspace window opens. Existing files are not moved.

Autosave has no interval setting.

## 5. Tips

*   **Save before you close the window** or start a large change.
*   **Give projects clear names** so that you can find them easily later.
*   **Back up the whole project folder**, not only the JSON file. To make a copy in Screph,
    right-click the project in the "Project manager" window and choose "Duplicate".
