# Guide: Working with Image Series

An image series is a set of images saved for one element. Use it to show how the same area
looks in different states of the interface, or to compare several processing results for it.

## 1. What Is an Image Series?

Every regular element has its own series. Container areas, features and relations do not have
one. An entry of the series contains:

*   An image of the element area, cut out of the image on the canvas, or the results of
    processing this area: for example, a mask, a cutout or recognized text.
*   An annotation: a number or your text.
*   For a processing result, an optional note.

An entry does not store other elements, their hierarchy or their annotations. The element has
the same position and size for the whole series.

When you create an element, Screph usually adds the first image of its area with the
annotation "0".

## 2. Image Series Widget

Select an element. The series is under "Element image series:" in "Element details" on the
"Elements" tab of the Information Panel. Each entry is shown as a card with its annotation and
images. Clicking a card does not change the canvas.

*   **"Add current view to series"**: Cuts the area of the selected element out of the image on
    the canvas and adds it to the series. If processing is selected on the "Computer vision"
    tab, Screph runs it and saves the result. With "No processing", it saves the cut-out
    image.
*   **"!" mark**: The annotation is empty or was created automatically. The mark disappears
    after you enter your own text.
*   **Image in a card**: Double-click it to open the file in the default image viewer. The
    context menu of the image contains:
    *   `Open file`: Does the same as a double-click.
    *   `Make primary`: Selects the main image if the entry has several results.
    *   `Remove output`: Removes one processing result from the entry.
*   **Card**: Right-click the card outside its images to open the menu of the entry:
    *   `Edit annotation`: Opens a window where you can type or dictate the text.
    *   `Edit CV run note`: Edits the note on a processing result.
    *   `Message Claude Code…`: Opens the message window with this entry already attached. The
        command names the connected agent. Without one it is `Message Screph agent…` or
        `Message an agent…`.
    *   `Delete entry`: Deletes the entry after confirmation. `Ctrl+Z` restores it.

You cannot reorder entries by hand. After you edit an annotation, Screph sorts the series:
text annotations come first, in alphabetical order, then numbers in ascending order.

## 3. Collecting a Series Step by Step

1.  **Prepare the element**: Take a screenshot or open an image and create an element around
    the area you need.

2.  **Show elements on all images**: By default, the canvas shows only the elements created on
    the current image. `F6` switches between the elements of the current image, of the images
    selected on the timeline and of all images. Press it until the elements of all images are
    shown.

3.  **Open the next image**: Select another frame on the timeline or take a new screenshot. To
    make the screenshot a separate frame, first click the ruler with frame numbers between two
    frames. If a frame is selected on the timeline, the screenshot may be attached to that
    frame.

4.  **Select the same element on the canvas**: If you select it in the element tree, Screph
    returns to the image where the element was created.

5.  **Add the image**: Select the processing or "No processing" on the "Computer vision" tab and
    click "Add current view to series". Wait for the new card. When processing runs in the background,
    the result stays with the element you chose. Changing the selection does not redirect
    it. Deleting the element or changing its geometry, source or processing can prevent
    the result from being saved.
    *   The first click replaces the automatic image "0". To keep that image, change its
        annotation first.
    *   Each subsequent image gets the first unused number starting at "1".
        A number becomes available again if you remove its card or replace the number with text.

6.  **Describe the image**: Right-click the card outside its images, choose `Edit annotation`
    and describe the state it shows.

7.  **Repeat steps 3–6** for the other states, then save the project. The series is saved with
    it.

The "Run and save" button on the "Computer vision" tab also saves the processing result of the
selected element to its series. It replaces the previous result saved with this button. To keep
the previous result, change its annotation.

## 4. Capturing Timeline Frames

To collect images from a recording, a video or a set of files, use the timeline. Images are
saved without processing. Show the elements of all images as described in section 3, then
right-click the element on the canvas:

*   `Capture current frame`: Adds the element area from the current frame.
*   `Record series from frame`: Starts recording. "Frame" here means the outline of the element.
    Screph adds an image each time another timeline frame becomes current: when you select it
    or during playback. The frame that is current at the start is not added, so capture it
    before you start recording.
*   `Stop series recording`: Ends the recording. By default, moving or resizing the element also
    stops it.
*   `Show captured frames on timeline`: Marks the captured frames on the "Bound captures" track.

The annotation of such an image is the letter "f" with the frame number, for example "f12". Each
frame is captured once for an element. The element must be unlocked and lie entirely inside the
frame. If an image is not added, the reason appears in the status bar.

---

See also: [Getting started](01_getting_started.md),
[Selecting and editing elements](02_element_selection.md),
[Voice annotation](03_voice_annotation.md) and
[Saving and loading projects](04_saving_loading_projects.md).
