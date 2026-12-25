# Fast direct walk through an interface

The preferred way when the user asks the agent to perform the actions itself and to
build a script, annotation or another automation from them. Walk the interface once by
hand, quickly. Every step leaves a full frame and exact positions. The annotation and
the code are made afterwards from that set, in one batch.

Input requires the user's assignment for this window and an open `access="input"`
session of the input library. This page adds no permission. Money, credentials,
accepting terms, deletion and sending messages keep their own confirmation rules.

## The loop

1. **Open one session and keep it.** Starting a program, OCR and a window connection for
   every click costs tens of seconds. Within an open session a step takes seconds. Use a
   small driver of the application: it reads steps from a growing file, performs them
   through its usual window adapter and writes one answer per step.
2. **Look at the frame yourself.** Read the whole screenshot, choose the target and take
   its position from it. If the picture was reduced, multiply by its scale. Do not wait
   for annotation, templates or detectors: for a one-time walk the agent is the recognizer.
3. **Send several predictable steps at once**: select the row, press the button, move the
   pointer away. Stop the batch where the next position depends on the result.
4. **Press readable text by its words.** One text recognition of a fresh frame gives the
   positions of all lines. Press only a unique line inside the expected window.
5. **Move the pointer away after a press.** Hover highlights a button and opens tooltips,
   which hide text from recognition and spoil the frame for annotation.
6. **Wait for a visible change, not for a fixed time.** Pauses after a click are short,
   from 0.2 to 1 s. For a long transition observe until the expected words appear.
   Compare only the changing window, not the numbers around it.
7. **Repeat a chain with a loop.** "Next", "Continue" and similar dialogs are pressed by
   one loop until a new instruction appears.
8. **An unknown outcome is read, not repeated.** Take a fresh frame first. If the press had
   no effect, change the target or the view.

## What to keep

For every step: its number, action, coordinates in frame pixels, text and rectangles if
they were read, the full frame after it, the frame size. Note the goal of the step and
its visible result in a line. Frames go to the run folder of the application, not to the
source tree.

Before the walk set the interface to the state in which the script will work: window
mode, scale, transparency, language. Frames of another state are not suitable for
annotation.

## After the walk

- Send the annotation agent one batch: frames in order, elements with positions, states,
  negative examples, the expected result. Ask for a separate clip if the scene is used once.
- Write the script from the recorded steps. The found coordinates are evidence for the
  annotation. The finished program finds elements through saved bindings, not by the
  coordinates of the walk.
- Check the script on the recording, then on a new run of the same interface.

A recording of the user's own actions, if available, supplements this set where the
user performs a step.
