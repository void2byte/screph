# Guide: Voice Annotation

Voice annotation lets you dictate a text description of an element or a feature. Screph
records your voice, recognizes the speech and saves the text as the annotation of the
object.

By default, speech is recognized by Vosk. It works offline and needs a downloaded model. To
download a model or choose another recognizer, open the settings window and go to
`Speech Recognition -> Settings`.

## 1. Activating Voice Annotation

1.  **Select an object**: Click one element or feature on the canvas or in the element tree.
    An annotation is saved for one object, even if several are selected.
2.  **Start voice annotation** in one of these ways:
    *   Click "Voice annotation of the selected object" on the Tools Panel (the microphone
        icon).
    *   For an element, click the microphone icon in the "Main annotation:" field on the
        Information Panel.

The **Voice Annotation Widget** appears next to the mouse cursor and starts recording. You
can speak as soon as the record button changes to the stop icon.

By default, voice annotation also starts after you create an element or a feature. To turn
this off, clear "Show voice annotation automatically after canvas actions" in
`Annotation settings -> Selection`. In "Simplified mode" it does not start automatically.

Voice annotation has no menu item or hotkey. The `A` key on the canvas and the
"Voice → AI (A)" button start a different function: dictating a task for the AI agent. The
second press ends the recording, and the text appears in the message field of the agent:
check it and send it yourself.

## 2. Using the Voice Annotation Widget

The buttons have icons only. Hover over a button to see its name.

*   **"Start Recording" / "Stop Recording"**: Stops the recording. The recognized text stays
    in the widget and is not saved yet. Click the button again to continue: the new text is
    added to the end. By default, recording stops by itself after five minutes.
*   **"Pause recording" / "Resume recording"**: Pauses the recording without ending it.
*   **Recognition mode**: Switches between "Live" and "Batch". In "Live" mode the text
    appears while you speak, in "Batch" mode it appears after you stop recording. The button
    is unavailable if the selected recognizer supports only one mode or the other mode is not
    ready.
*   **Sound indicator**: Shows the microphone signal during recording. If it does not move
    while you speak, check the microphone.
*   **"Open recognition settings"**: Opens the "Speech Recognition" window. If a recording is
    in progress, it is cancelled and its text is not saved. After closing the settings, start
    voice annotation again as described in section 1.
*   **"Finish annotation (Ctrl+Enter)"**: Saves the text and closes the widget. You can click
    it during recording: Screph finishes recognition first. If there is no text, the
    annotation does not change.
*   **"Close the annotation widget without saving recognized text"**: Cancels the annotation.
    `Esc` does the same.
*   **Text field**: Appears together with the recognized text. To correct the text, stop the
    recording first. In this field `Enter` starts a new line and `Ctrl+Enter` saves the
    annotation.

If the object already has an annotation, the new text is added to the end of it.

If you click outside the widget during recording, or select another object or tool while the
widget is open, Screph finishes the annotation and saves it for the original object.

If recognition fails, Screph shows the "Speech recognition error" message and closes the
widget. The annotation does not change. The "Open settings" button in the message opens the
recognition settings.

## 3. Viewing and Editing Annotations

*   **Element**: Select the element. Its annotation is in the "Main annotation:" field under
    "Element details" on the Information Panel. You can edit it there.
*   **Feature**: Select the feature. Its annotation is in the "Generation description" field
    under "Feature details".
*   **Image series**: Each image in the series of an element has its own annotation. Select
    the element, right-click the image card on the Information Panel and choose
    `Edit annotation`. The microphone icon in the window that opens starts dictation. Click
    "OK" to save the text.

Annotations are part of the project. Save the project to keep them.

## 4. Tips for Better Recognition

*   **Microphone**: Screph records from the default input device of the operating system.
    Choose the microphone and set its level in the system sound settings.
*   **Language**: Make sure that the language or the model in the recognizer settings matches
    the language you speak.
*   **Speech**: Speak clearly, at a normal volume and in a quiet place.
*   **Long descriptions**: Dictate them in parts. Stop the recording, check the text and
    continue.

---

See also: [Getting started](01_getting_started.md),
[Selecting and editing elements](02_element_selection.md) and
[Image series](05_image_series.md).
