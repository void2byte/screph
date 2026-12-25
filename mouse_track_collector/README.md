# Mouse track collector

A fullscreen game that records mouse movements between targets and saves them as an
XML track set. The input library `screph_input` uses such sets to move the pointer.

The collector is a Python/PySide6 port of the recording workflow from an earlier
C++/Qt program, `mvcMouseTrackCollect`. It requires Python 3.12+, PySide6 and
defusedxml. From this repository it imports only `screph_input.mouse_tracks` (track
data and the XML format) and `ui_common` (error messages). It does not use the
Screph application, settings, device, capture or automation services.

## Run and embed

In Screph, click **Collect tracks…** on the **Input Emulation** tab. To run the
collector separately, use these commands in the repository root:

```powershell
.\.venv\Scripts\python.exe -m mouse_track_collector
# Optional initial save directory:
.\.venv\Scripts\python.exe -m mouse_track_collector --directory C:\MouseTracks
```

Without `--directory`, sets are saved to the `MouseTracks` folder in the system
Documents directory. The folder is created when you first save a set.

The source language of the interface is Russian, and standalone mode loads no
translation. This document uses the English labels from the Screph translation.

To open the collector from another Qt program:

```python
from pathlib import Path
from mouse_track_collector.gui import MouseTrackCollectorDialog

dialog = MouseTrackCollectorDialog(
    parent,
    initial_directory=Path("C:/MouseTracks"),
    read_only_paths=(bundled_set,),
)
dialog.set_selected.connect(on_saved_xml_selected)  # one absolute str path
dialog.exec()
dialog.deleteLater()
```

The host owns settings and paths. Files listed in `read_only_paths` can be opened
but not overwritten. `set_selected` reports an existing, validated file; the
collector does not save host settings or initialize an input backend. The host may
install its own Qt translator.

## Collect and review

1. The collector opens fullscreen on its screen in **Cartoons** mode. The field
   fills the entire window. Click **Menu** or press **Esc** to pause and open the
   game menu. There you can start a **New set**, open an XML set with **Open…**, or
   expand **Tracks and statistics**. **Return to game**, Enter (including the keypad
   key) or Esc hides the menu; Enter works from every menu control. The menu does not
   resize the field or change its coordinate system. **Exit collection** closes the
   collector. The Menu button moves to another corner if a target appears under it.
2. Choose the icon for **Targets**, **Cartoons**, **8-bit tanks** or **Hamster billions**.
   Each icon has a tooltip, keyboard focus, an accessible name and a checked badge;
   the selected mode's name is also shown beside the icons. Every mode shows exactly
   one stationary target. The artwork fills the whole square hit area, including the
   corners. Only decorative features animate.
3. Click the target marked **Start**. This click sets the start point and saves
   nothing. There is no separate Start button. Each later hit saves the movement from
   the previous click as a track if it passes the
   [quality checks](#recording-quality). In cartoon mode the character throws a ball
   that follows the cursor; in tank mode a pixel soldier throws a grenade. Hits
   create confetti, and in tank mode also an explosion. These effects are only
   painted: the system cursor does not change and no mouse events are generated.
4. Expand **Tracks and statistics** and click a column heading to sort by distance,
   duration, speed, point count, path length, straightness or target size. Select
   rows to compare paths. Numbered labels, line patterns, marker shapes and arrows
   distinguish the tracks; hollow markers denote starts and filled markers denote
   finishes. An animated marker follows the recorded timing (short tracks are slowed
   for readability).
5. **Delete selected** removes the selected rows. **Remove last** or Ctrl+Z removes
   the last track of the set. **Save as…** writes the set to an XML file of your
   choice. **Use set** first asks where to save pending changes, then returns the file
   path to the host and closes the collector.

Space pauses recording when the field has focus. Pausing, opening the menu, moving out
of the field, missing a target, resizing, changing modes, and hiding or deactivating
the window discard only the unfinished segment. Recorded tracks remain in the table.
The next target click only sets a new start.

**New set**, **Open…** and closing the collector offer Save, Discard or Cancel if the
set has unsaved changes.

Each shuffled cycle of three new targets requests one short, one medium and one long
movement from the actual click position. Their distances use 15–30%, 40–60% and
97–100% of the range between a safe minimum separation and the farthest reachable
center position. This adapts to screen edges and field size, varies directions and
keeps new targets away from the cursor. Targets can approach to within two pixels of
the field edges. The distances are balanced only during collection: opened or deleted
tracks and interrupted segments can change the distribution in the final set.

A new target is at its final position from the start. For 240 ms an outline with a
trail flies to it from the previous click, and for 850 ms a halo marks it. The hit area
does not move, and these effects are not added to the recorded track.

Animation timers belong to the window and stop when it is hidden or inactive. The only
background worker writes [diagnostics](#performance-and-diagnostics). There are no
desktop hooks, network calls or background recording.

## Game modes

### Hamster billions

The square hamster blinks and puffs its cheeks. A wallet at the starting point throws
a spinning coin that follows the cursor. `sprites.py` draws the characters and cursor
props of all modes from original, simple geometric shapes. No downloaded art, SVG
runtime, asset files or additional dependencies are required.

Hits shower coins and leave tilted reward labels across the backdrop. The coins, popups
and balance card are painted behind the target and consume no input. The initial
starting click awards play money but still does not record a track.

Every rewarded hit draws a random cash prize (five cents or five dollars), one of 27
large numbers, a multiplier (2, 10, 777), or a power of the balance (square, cube,
googol). A miss during a segment or a rejected recording causes a random loss: the
balance becomes negative, is divided, or is reduced by a giant number. Pausing or
opening the menu costs nothing. A hit that ends a rejected recording pays nothing.
The balance survives mode changes; **New set** resets it.

The currency is entirely imaginary. Its constant-size approximate state keeps a
sign, a logarithmic magnitude/coefficient and a symbolic power. Tiny awards may
round away in the displayed total, but their individual popups remain visible.
Named-number tiers are a playful magnitude scale, not a rigorous comparison
engine. Nothing evaluates TREE, Graham, Busy Beaver, or Rayo expressions.
Popups last 5.4 seconds, with a fade during their final 0.7 seconds.
Background stamps are capped at 72, live coins at 120, and popups at 32;
old background cells are replaced once the screen fills. No transaction history
or enormous integers accumulate.

The catalog combines short-scale names (million through centillion), googol,
googolplex, the two historical Skewes bounds, Graham's number, TREE(3),
BB(11111), Rayo's number, and childish phrases such as “a million billions”,
“a trillion thousands”, “a hundred thousand thousands” and “a thousand thousands”.
Trilliard and sextillion both stand for `10^21`; the other large
decimal names follow the short scale. Sources for the mathematical motifs:

- [Scott Aaronson, Who Can Name the Bigger Number?](https://www.scottaaronson.com/writings/bignumbers.html)
- [Agustín Rayo, Big Number Duel](https://web.mit.edu/arayo/www/bignums.html)
- [Harvey Friedman, TREE[3] and enormous bounds](https://fomarchive.ugent.be/2006-March/010279.html)
- [Wolfram MathWorld, Skewes Number](https://mathworld.wolfram.com/SkewesNumber.html)

### Tank report

The tank mode shares the same number catalog and approximate arithmetic. Each rewarded
hit creates a fictional claim for one object category. The report card shows the number
of rewarded hits and a separate running total for each object. The claims also appear as
popups and background stamps, always behind the target. They never become track metadata.

| Object | Share of claims | Huge number within that category | Ordinary count |
| --- | ---: | ---: | --- |
| Servo-skull | 30% | 75% | 5, 10, 50, 100, 500 |
| Battle squig | 17% | 55% | 5, 10, 25, 50 |
| Protoss pylon | 10% | 35% | 2, 5, 10, 20 |
| Siege golem | 13% | 40% | 2, 5, 10, 25 |
| Leman Russ tank | 24% | 25% | 1, 5, 10, 25 |
| Hyperion battlecruiser | 5% | 4% | 1, 2, 3 |
| Death Star | 1% | 0.05% | Usually 1, occasionally 2 |

The total of Death Stars is usually small: a giant Death Star claim has an overall
probability of 0.0005% per rewarded hit. Misses do not reduce tank claims. Mode switching
preserves the report; **New set** resets it. The limits of 72 stamps and 32 popups and the
popup duration are the same as in the hamster mode.

Both modes use random generators separate from target placement, so rewards cannot
change target positions or the balance of distances.

## Recording quality

`quality.py` checks new recordings while they are being made. A track is rejected if:

- it lasts more than 8 seconds;
- more than 1.2 seconds pass between samples, including a pause still in progress;
- the coordinates jump by more than `max(240 px, 15% of the field diagonal)`;
- it has fewer than three points at the finish.

These conservative heuristics flag obvious defects, not human authenticity.

A rejected path breaks into drifting fragments and fades over 1.8 seconds. The reason
appears beside it and in the status line; for duration, pauses and jumps it includes the
measured value and the limit. The path never enters the table or the saved set. The next
target click only sets a new start. Opened sets are checked only against the
[format rules](#data-and-boundaries).

## Performance and diagnostics

Mouse events append samples immediately without requesting their own repaint.
A 33 ms animation timer schedules drawing. A single cached field layer holds the
grid, settled background numbers and counters. It is rebuilt only when its content,
size, DPI, font, palette or language changes. A bounded 16 MiB raster cache holds
labels, reward cards and sprite frames, so text is not shaped again for every frame.
Both caches are released when the field hides. The track table sizes its columns when
the review panel opens, sampling at most 64 rows.

Diagnostics are always enabled. They are written to
`%LOCALAPPDATA%/mouse_track_collector/performance.jsonl` on Windows (Qt's
GenericDataLocation on other platforms). A record is added every five seconds while the
animation runs, and when the field is shown, paused or hidden. Records include
paint/backdrop/click/mouse handler timings, delivered and native mouse timestamp gaps,
extra delivery delay, recorded/rejected counts, timer intervals, active timer/thread
counts, effect counts, field size, DPI and cache sizes. Coordinates and the captured
trajectories are not logged.

Gaps also include real user pauses; compare them with paint/timer delays and native event
timestamps before attributing them to a stall.

One writer thread per process drains a queue capped at 32 records; when the queue is full,
new records are dropped. File I/O never runs in the input or paint handler, so a slow or
unwritable log cannot block collection. The current log rotates at 2 MiB to
`performance.previous.jsonl`.

## Modules

Track data and the XML format are in
[`screph_input/mouse_tracks.py`](../screph_input/mouse_tracks.py): the immutable
`MouseTrack`, the passive `TrackRecorder`, the strict XML reader and the atomic writer.
The module does not use Qt; the input library reads sets with the same code.

Modules of this package without Qt:

- `game.py`: the stationary target, its placement and short-lived particles.
- `quality.py`: checks of new recordings.
- `absurd_numbers.py`: approximate totals and the number catalog.
- `hamster.py`: random play-money state and bounded coin effects.
- `tank_report.py`: weighted fictional object claims and cumulative totals.
- `performance.py`: aggregate timing metrics and bounded asynchronous log output.

Modules with Qt:

- `gui.py`: file workflow and embeddable dialog.
- `canvas.py`: the field: mouse events, painting and cached preview paths.
- `table.py`: track statistics for the table.
- `controls.py`: icon mode buttons.
- `sprites.py`: geometric characters and cursor props.
- `arcade_art.py`: translated coin, balance, report and backdrop painting.
- `rendering.py`: bounded GUI-thread raster cache.

## Data and boundaries

The `Data/Clicks/Click/MouseMoves/MouseMove` XML format is the dataset contract of the
input library. Each sample contains integer Qt coordinates local to the field and a
monotonic timestamp in milliseconds. Each `Click` also stores the click position on the
field (`WindowPosition`) and its time (`ClickTime`). If the target rectangle is known, it is
stored as `ButtonRect` together with the click position inside it (`ClickPosition`). The
game mode and animation are not stored.

A malformed set is rejected as a whole. This includes empty sets, decreasing timestamps,
and tracks with zero duration or the same start and end point. A file is limited to
32 MiB; one track is limited to 20,000 points and 60 seconds. Invalid data is never
replaced with a fallback.

During recording, repeated identical positions are skipped, and at most one position per
millisecond is kept. The set is validated before writing. A temporary file in the same
directory and `os.replace` protect an existing set from partial saves.

## Tests

- `tests/test_mouse_track_collector.py`: data integrity, recording boundaries and quality,
  stationary hit areas, the collector interface, and use of a selected set by the Screph
  settings and input backends.
- `tests/test_mouse_track_arcade.py`: play-money arithmetic, rewards and tank claims.
- `tests/test_mouse_track_performance.py`: diagnostic records and log rotation.
