# Clickermann AI Guide

This file is an English, AI-friendly rewrite of the local Clickermann documentation. It is intended for an agent that needs to generate or maintain Clickermann scripts.

Primary sources:
- `help.chm` - canonical scripting manual and runtime behavior.
- `data/lang/en/gui.txt` - UI labels and hints.
- `data/lang/en/qinsert_menu.txt` - quick insert menu structure.
- `data/lang/en/templates/*` - template snippets.
- `data/const.txt` and `data/keywords.txt` - constants and editor keyword index.

Conflict rule:
- If a template or keyword list conflicts with the manual, trust `help.chm`.

## What Clickermann Is

Clickermann is a GUI clicker and scripting engine for automating mouse, keyboard, screen analysis, window handling, simple file I/O, and external actions. Scripts run from top to bottom and, unless stopped, start again from the first line after the last executable line.

For AI generation, remember:
- One instruction per line.
- Blank lines and comments are for readability only.
- Quoted strings are not evaluated.
- An uninitialized variable behaves like `0`.
- Arrays are zero-based.
- Screen analysis starts with `getscreen`.

## How an Agent Should Write Code

- Start with the smallest working script and grow from there.
- Always call `getscreen` before `if_pixel_in`, `if_picture_in`, `scanpxl`, `scanpicture`, `pxlcount`, `pxlxor`, `pxlcrc`, or `pxlreplace`.
- In window-bound mode, coordinates become relative to the bound window.
- Use `keystring` for text and `keypress` / `keydown` / `keyup` for explicit key codes.
- Use `hset`, `wndfind`, `wndpos`, `wndsize`, `wndstate`, and `wndbump` for window work.
- Use `call` for synchronous DLL plugins and `execute` for launching external files.
- Remember that the whole script loops automatically; use `halt`, waiting logic, or guard conditions when you want one-shot behavior.
- Prefer `for`, `while`, or `thread` for repeated work.
- Use `sub` when you need a named reusable block with parameters.

## Execution Model

The script runs from top to bottom and then restarts from the first line unless it is stopped. One line contains only one active instruction. Standalone line types are:
- procedure calls;
- assignments;
- comments `//`;
- preprocessor directives;
- blank lines.

Functions are normally used inside expressions, assignments, or procedure arguments rather than as standalone commands.

Naming rules:
- variables start with `$`;
- constants start with `#`;
- text labels end with `:`;
- numbers can be decimal or hexadecimal `0xNN`.

Comparisons and logic:
- comparisons: `>`, `<`, `=`, `==`, `!=`, `!`, `>=`, `<=`;
- logical operators: `and` or `&`, `or` or `|`, `xor` or `^`;
- parentheses have priority;
- math precedence: `*` and `/` before `+` and `-`.

## Data Types

A string is any sequence of printable characters. String literals are written in quotes. Numeric values and results of numeric functions are treated as numbers.

Practical rule:
- quoted values are not evaluated;
- unquoted values are treated as expressions.

## Variables

Variables are named memory cells.
- Names start with `$`.
- Allowed characters are Latin letters, digits, and `_`.
- An uninitialized variable reads as `0`.
- `define` creates a variable, `undefine` removes it, and `inc` increases its value.

## System Variables

| Name | Meaning |
| --- | --- |
| `$_xmouse` | Current mouse X coordinate |
| `$_ymouse` | Current mouse Y coordinate |
| `$_xmax` | Maximum desktop X coordinate |
| `$_ymax` | Maximum desktop Y coordinate |
| `$_xmin` | Minimum desktop X coordinate |
| `$_ymin` | Minimum desktop Y coordinate |
| `$_return1` | First return value used by search functions and some APIs |
| `$_return2` | Second return value |
| `$_cursor` | Current cursor type |
| `$_ms` | Windows system timer in milliseconds since boot |
| `$_time_t` | Unix time |
| `$_time_h` | Current hour |
| `$_time_m` | Current minute |
| `$_time_s` | Current second |
| `$_date_y` | Current year |
| `$_date_m` | Current month |
| `$_date_d` | Current day |
| `$_time_str` | Current time as a string |
| `$_date_str` | Current date as a string |
| `$_hwnd` | Currently bound HWND |
| `$_hwnd_self` | Clickermann's own HWND |
| `$_pdir` | Current project working directory |
| `$_ver_self` | Program version |
| `$_ver_sys` | Windows version |
| `$_arch_sys` | System bitness |
| `$_param_str` | Launch parameters separated by `;` |

## Constants

| Constant | Value | Meaning |
| --- | --- | --- |
| `#TRUE` | `1` | True |
| `#FALSE` | `0` | False |
| `#NULL` | `-1` | Pseudo-null |
| `#NIL` | `-1` | Alias of `#NULL` |

Useful key constants:
- `#SPACE 32`
- `#TAB 9`
- `#BACKSPACE 8`
- `#CTRL 17`
- `#ALT 18`
- `#SHIFT 16`
- `#ENTER 13`
- `#PAUSE 19`
- `#ESC 27`
- `#CAPSLOCK 20`
- `#PAGEUP 33`
- `#PAGEDOWN 34`
- `#HOME 36`
- `#END 35`
- `#INSERT 45`
- `#DELETE 46`
- `#LEFT 37`
- `#RIGHT 39`
- `#UP 38`
- `#DOWN 40`
- `#WIN` / `#LWIN 91`
- `#RWIN 92`
- `#F1` ... `#F12`

## Control Structures

### `if / else`

```text
if (expression)
  ...
else
  ...
end_if
```

`if` executes its block when the expression is not `0`. `else` can be used with `if`, `if_pixel_in`, and `if_picture_in`.

### `switch`

```text
switch(value)
case(1)
  ...
case(2)
  ...
default
  ...
end_switch
```

`switch` is a cleaner alternative to long `if` chains. `default` is optional.

### `for`

```text
for($i = 0, $i < 3, 1)
  ...
end_cyc
```

The manual also uses a shortened form like `for($i, $i < 3)`. If `step` is omitted, it defaults to `1`. If the loop variable already exists, its current value is reused; if it is new and no initial value is supplied, it starts at `0`.

### `while`

```text
while(expression)
  ...
end_cyc
```

This is the simplified loop form without an explicit step. Make sure the condition eventually becomes false.

### `sub`

```text
sub(name, $par1, $par2)
  ...
end_sub

name(1, 2)
```

The subprogram must be defined before its first call. Parameters are available inside the subprogram as local variables. In the current manual, the canonical call style is by subprogram name.

### `thread`

```text
thread(t1, 1)
  ...
end_thread

setthread(t1, 0)
```

Threads run in parallel with the main script. They share variables and the screen buffer, but each thread has its own timer.

Important thread rule:
- if a thread needs a subprogram, define and call that `sub` inside the same thread body; thread-local subprogram definitions are not meant to be shared with the outer script body.

`thread(name, 1)` starts immediately, `thread(name, 0)` starts paused. `setthread` accepts these states:
- `0` - pause the thread;
- `1` - resume from the point where it was paused;
- `2` - pause the thread so that resuming restarts it from the beginning.

## Script Control Procedures

- `wait(delay)` - pause in seconds. Fractional values are allowed; practical error is about 5 ms.
- `waitms(delay)` - pause in milliseconds. There are 1000 ms in a second.
- `goto(label)` - jump to a text label at the same nesting level.
- `call("plugin.dll", ...)` - synchronous DLL plugin call; the result goes into `$_return1`.
- `execute(file, [param])` - launch an external file or command via system associations, without waiting for completion, similar to `Win+R`.
- `inputbox(message, default, [delay])` - string input dialog with timeout; default timeout is 5 seconds, `Esc` returns an empty string, `Enter` confirms.
- `dialogbox(message, buttons, [icon])` - button dialog; blocks the script until the user responds.
- `radiobox(message, option1, ...)` - radio-button dialog; returns the selected item number or `0` on cancel.
- `halt([close])` - stop the script; `close=1` closes the application.
- `readmem(pid, addr, [size])` - read an integer value from process memory.
- `writemem(pid, addr, value, [size])` - write an integer value to process memory.
- `getfilelist($arr, [dir])` - put files matching a mask into an array.
- `getdirlist($arr, [dir])` - put directories matching a mask into an array.

Additional notes:
- `addr` can be decimal or hexadecimal.
- `size` accepts `1`, `2`, `4`, or `8`; if omitted, it defaults to `4`.
- For `getfilelist` and `getdirlist`, the path must include a mask; if no mask is supplied explicitly, the manual defaults to `*`.

### Plugins

A plugin is a DLL module exporting:

```cpp
int execute(int* _arr, int _size)
```

Meaning:
- `_arr` is the integer parameter array passed from `call`.
- `_size` is the number of elements in the array.
- `call` invokes the plugin synchronously and waits for `execute` to finish.
- The plugin return value is stored in `$_return1`.
- If the DLL is missing, `call` exits without action.

Location note:
- the local docs are inconsistent about DLL lookup: one page says `%Clickermann%/plugins`, while the plugin article says the project folder next to the script or its subfolders.
- for AI-generated code, do not assume a single lookup path unless the project layout is known.

For AI:
- do not invent asynchronous behavior where the manual says the call is synchronous;
- do not rely on plugin internals;
- treat plugins as black boxes.

### `dialogbox` at a Glance

Button sets:

| Code | Set |
| --- | --- |
| `0` | `OK` |
| `1` | `OK / CANCEL` |
| `2` | `ABORT / RETRY / IGNORE` |
| `3` | `YES / NO / CANCEL` |
| `4` | `YES / NO` |
| `5` | `RETRY / CANCEL` |

Icon codes:

| Code | Icon |
| --- | --- |
| `0` | No icon |
| `1` | Error |
| `2` | Question |
| `3` | Warning |
| `4` | Information |

Return codes:

| Code | Value |
| --- | --- |
| `1` | `OK` |
| `2` | `CANCEL` |
| `3` | `ABORT` |
| `4` | `RETRY` |
| `5` | `IGNORE` |
| `6` | `YES` |
| `7` | `NO` |

## Output And Notifications

- `logwrite(str, ...)` - write to the log. `print` is an alias; with `#logfile`, output is duplicated to a file.
- `logclear()` - clear the log.
- `logshow(show, [x, y])` - show or hide the log, optionally positioning it.
- `sound(file)` - play a WAV file.
- `beep(freq, [time])` - system speaker beep.
- `hintpopup(message, [title])` - tray popup message.

Practical use:
- use `logwrite` for textual output;
- use `hintpopup` for a short visible status;
- use `beep` or `sound` for an audible signal.

## Mouse

- `lclick(x, y)` - left click.
- `ldown(x, y)` - hold the left button.
- `lup(x, y)` - release the left button.
- `rclick(x, y)` - right click.
- `rdown(x, y)` - hold the right button.
- `rup(x, y)` - release the right button.
- `mclick(x, y)` - middle click.
- `mdown(x, y)` - hold the middle button.
- `mup(x, y)` - release the middle button.
- `dblclick(x, y)` - double left click.
- `move(x, y)` - move the cursor to a point.
- `mover(rx, ry)` - move the cursor relative to the current position.
- `wheeldown([mult])` - scroll down.
- `wheelup([mult])` - scroll up.

Important constraints:
- `mover` does not work in window-bound mode.
- `mover` is faster than the equivalent absolute `move`, but its accuracy is worse and often needs empirical tuning.
- `wheelup` and `wheeldown` use the Windows system wheel setting; `mult` defaults to `1`.

## Keyboard

- `keypress(keycode)` - press and release a key.
- `keydown(keycode)` - press and hold a key.
- `keyup(keycode)` - release a key.
- `keystring(text, [delay])` - type a string as characters.
- `iskeydown(keycode)` - check whether a key is currently held.
- `getkblayout(hwnd)` - get the keyboard layout for a window.
- `setkblayout(hwnd, lang)` - set the keyboard layout for a window.
- `getkeysdown($arr)` - put the currently held keys into an array.

What matters:
- `keystring` cannot press non-character keys.
- in `v4.13.014`, history notes say `keystring` automatically presses `Shift` when needed.
- Behavior depends on the current keyboard layout.
- `iskeydown` and `getkeysdown` also work for mouse buttons.
- `getkeysdown` clears the target array before writing results.

## Screen And Graphics

### Basics

- `getscreen([x1, y1, x2, y2])` - capture the screen into the analysis buffer; with coordinates, only that region is refreshed.
- `pxl(x, y)` - get a pixel color from the buffer.
- `pxlcount(x, y, x2, y2, color)` - count pixels of a given color.
- `pxlxor(x, y, x2, y2)` - fast XOR hash of an area.
- `pxlcrc(x, y, x2, y2)` - more stable CRC32 hash of an area.
- `pxlreplace(x, y, x2, y2, color, newcolor)` - replace colors in the buffer.

### Search

- `if_pixel_in(x, y, x2, y2, color1, ...)` - find the first pixel of one of the given colors.
- `if_picture_in(x, y, x2, y2, file, [bgcolor], [currency])` - find a BMP image.
- `scanpxl($arr, x, y, x2, y2, color)` - collect all matching pixel coordinates into an array.
- `scanpicture($arr, x, y, x2, y2, file, [bgcolor], [currency])` - collect all matching image coordinates into an array.

### Screenshots

- `screenshot([pref])` - save the buffer to the `screens` folder with auto-incremented names.
- `screenshotex(x1, y1, x2, y2, [pref], [format])` - save a region, where `0 = bmp` and `1 = jpeg`.
- `screenshotfix(x1, y1, x2, y2, path, [format])` - save a region to a fixed path, overwriting the file.

Notes:
- `screenshot` and `screenshotex` save under the current project directory.
- in window-bound mode, screenshots are taken from the bound working area.

### Color Correction

- `colormode(mode, [x1, y1, x2, y2])` - apply a filter to the current screenshot.
- `colorgen(red, green, blue)` - build a color from channels.
- `colorr(color)` / `colorg(color)` / `colorb(color)` - extract individual channels.

Important:
- call `getscreen` again if the screen changed;
- screen search functions work on the buffer, not on the live screen;
- `if_pixel_in` and `if_picture_in` return coordinates in `$_return1` and `$_return2`;
- `scanpxl` and `scanpicture` return coordinate pairs in an array;
- `if_picture_in` returns the top-left corner of the matched image;
- `if_picture_in` expects 24-bit BMP files;
- `bgcolor = -1` means no background color is ignored;
- smaller `currency` means more tolerance and slower search;
- every additional color in `if_pixel_in` increases search time.
- `pxlreplace(..., -1, newcolor)` replaces pixels of any color.

### `colormode` Modes

| mode | Max colors |
| --- | --- |
| `0` | `16 777 216` |
| `1` | `12 097 152` |
| `2` | `262 144` |
| `3` | `32 768` |
| `4` | `4 096` |
| `5` | `512` |
| `6` | `64` |
| `7` | `8` |
| `8` | `2` |

Practical rule:
- `colormode(0)` is not useful;
- you can only strengthen the mode until you take a new `getscreen`;
- to return to a clean image, call `getscreen` again.

## Strings, Files, Clipboard, And HTTP

- `iniread(filename, parname, [section])` - read an INI parameter.
- `iniwrite(filename, parname, value, [section])` - write an INI parameter.
- `strlen(str)` - string length.
- `strcut(str, begin, size)` - substring by length.
- `strcut2(str, begin, end)` - substring by boundaries.
- `strfilter(str, set, mode)` - filter characters; `0` removes characters from the mask, `1` keeps only characters from the mask.
- `strpos(str, substr, [offset])` - substring position; `offset` starts at `1`.
- `strconcat(str1, str2, ...)` - concatenate strings.
- `strreplace(str, find, replace)` - replace a substring.
- `strreadln(file, str_n)` - read a line from a text file.
- `strwriteln(file, str, [rewrite])` - write a line to a file.
- `strmd5(str)` - MD5 hash of a string.
- `strseparate(str, substr, $arr)` - split a string into an array.
- `fromclip()` - read text from the clipboard.
- `toclip(str)` - write text to the clipboard.
- `httpget(url, [headers, ...])` - HTTP GET request.
- `tfread(file, str_n)` - read a line from a text file.
- `tfreadarr(file, $arr)` - read the whole file into an array.
- `tfwrite(file, str, [str_n])` - write a line to a text file with possible insertion.
- `tfwritearr(file, $arr)` - write an array line by line to a file.
- `tfdelete(file, str_n)` - delete a line.
- `tfclear(file, [delete])` - clear a file or delete it.
- `tfcount(file)` - count lines.
- `char(code)` - get a character by Unicode code point.

Useful details:
- `httpget` waits for the server response and can be used with query strings.
- `strwriteln` creates the file if it does not exist.
- `rewrite = 1` clears the file before writing.
- `tfwrite` shifts following lines down if it inserts in the middle.
- `tfclear(..., 1)` physically deletes the file.
- `char` uses Unicode code points, not ASCII.

## Numbers, Arrays, And Dynamic Values

- `define($var, [value])` - declare a variable only if it does not exist yet.
- `undefine($var)` - delete a variable or array.
- `inc($var, [value])` - increment a value.
- `rnd(from, to)` - random integer from a range, inclusive.
- `rndfrom(a, b, ...)` - random pick from the argument list.
- `int(num)` - integer part and numeric coercion.
- `dist(x1, y1, x2, y2)` - distance between points, returns a float.
- `sin(arg)` / `cos(arg)` - trigonometry in degrees.
- `arcsin(arg)` / `arccos(arg)` - inverse trig functions.
- `sqrt(arg)` - square root.
- `pow(arg, power)` - exponentiation.
- `abs(arg)` - absolute value.
- `round(arg, prec)` - rounding.
- `arrpush($arr, value)` - append to the end of an array.
- `arrpop($arr)` - take and remove the last element.
- `arrsize($arr)` - array size.
- `arrsort($arr)` - sort ascending.
- `setvar($name, value)` - assign by variable name.
- `getvar($name)` - read by variable name.

What matters:
- `rnd` includes both boundaries.
- `rndfrom` accepts an unlimited number of arguments.
- `round` uses an unusual scale: positive `prec` rounds to larger places on the left, negative `prec` rounds to fractional places.
- `arrsize` does not give the last index directly; the last index is `arrsize($arr) - 1`.
- `setvar` and `getvar` require the variable to already exist.

## Window Objects And WinAPI

- `hget(x, y)` - get the HWND of an element at coordinates.
- `hset(hwnd, state)` - enable or switch the window-bound mode to a specific element.
- `hgetpid(hwnd)` - get the PID by HWND.
- `hgettext(hwnd)` - get the text of a window control.
- `hsettext(hwnd, text)` - set the text of a control.
- `wndfind(title, [begin])` - find a window by title.
- `wndpos(hwnd, x, y)` - move a window.
- `wndsize(hwnd, w, h)` - change a window size.
- `wndgetinfo(hwnd, $var1, $var2, $var3, $var4)` - get `x`, `y`, `w`, `h`.
- `wndsetinfo(hwnd, $var1, $var2, $var3, $var4)` - apply updated values.
- `wndstate(hwnd, state)` - minimize or restore a window.
- `wndbump(hwnd)` - bring a window to the foreground.
- `sendmessage(hwnd, message, wParam, lParam)` - send a message.
- `postmessage(hwnd, message, wParam, lParam)` - post a message asynchronously.
- `getmessage(wParam, lParam, [isnew])` - receive `WM_USER = 1024`.

Practical rules:
- `wndfind(title, 1)` searches only by title prefix.
- `sendmessage` and `postmessage` use decimal message numbers.
- `getmessage` accepts only messages sent to Clickermann's main window with code `1024`.
- `getmessage` reads only the latest message; if no new message arrived, old parameters remain.
- The message id can be changed in `config.ini` via `msg_hook`.

## Script And UI Notes

### Main Window

- Buttons: `EXECUTE`, `RECORD`, `STOP`, `EDITOR`.
- Default hotkeys: `Alt+A` run / pause, `Alt+S` stop, `Alt+R` record.
- The top bar provides access to script loading, log, window manager, settings, and help.

### Editor

- Main authoring tool.
- Syntax highlighting, formatting, and quick template insertion.
- Templates live in `data/lang/<lang>/templates/`.
- The quick insert menu file lives in `data/lang/<lang>/qinsert_menu.txt`.
- `Alt+Q` helps quickly insert coordinates, color, and `lclick`.
- `Alt+G` creates a 100x100 screenshot of the magnifier area.
- `Ctrl+S`, `Tab`, and `Shift+Tab` work in the editor.

### Log

- The log window can be cleared, saved, set always-on-top, and made transparent.

### Window Manager

- Helps capture HWND, PID, and window parameters, and manage transparency.
- Useful when you need to work with a specific window without controlling the whole desktop.

### Settings

- Hotkeys.
- Interface.
- Interpretation.
- Color reception.
- File associations.
- Mouse-move recording.
- Ignore runtime errors.
- JPEG screenshots.

### PS/2 Mode

- Used to bypass some protections.
- Requires PS/2 hardware and admin rights.
- Enabled by `#ps2_keyboard` and `#ps2_mouse`.
- The script structure itself does not change.

### Color Reception

- Use `colormode` to reduce the number of colors for analysis.
- The editor magnifier shows the image exactly as Clickermann sees it.
- Stronger correction makes the image more uniform, but visually less detailed.

### FAQ Constraints Worth Remembering

- Screen functions do not work on minimized windows.
- Layered / transparent / overlay windows can be problematic or invisible to capture.
- The window manager can sometimes help by restoring full opacity.
- Some games use protection systems that interfere with input.
- A common beginner mistake is forgetting `getscreen`.
- Multiple monitors are supported, including negative coordinates on an extended desktop.

## Preprocessor

Directives are processed when the script loads, not during runtime.

| Directive | Purpose |
| --- | --- |
| `#name` | Set the script name shown in the UI |
| `#include` | Include a file from the project folder |
| `#logfile` | Duplicate `print` / `logwrite` output to a file |
| `#autorun` | Start the script immediately after loading |
| `#ps2_keyboard` | Enable PS/2 keyboard mode |
| `#ps2_mouse` | Enable PS/2 mouse mode |
| `#define` | Text replacement `find:replace` |

Useful notes:
- `#include` is good for shared libraries and reusable blocks.
- `#logfile` in the current version can take an arbitrary log file name.
- `#define` is textual substitution, not evaluation.

## Templates From Quick Insert

### Loop

```text
for ($i, $i < 3)
  print("Iteration ", $i)
end_cyc
```

### Condition

```text
if (1 = 1)
  // true
else
  // false
end_if
```

### Pixel Search

```text
getscreen
if_pixel_in(0, 0, 100, 100, 255)
  print("Find X=", $_return1, ", Y=", $_return2)
else
  print("nothing find")
end_if
```

### Subprogram

```text
sub(sub_name)
  print("I'm sub")
end_sub

sub_name()
```

Note:
- Some old quick-insert templates may show `gosub(...)` or similar legacy forms. If they conflict with the manual, follow `help.chm`.

## Version And Compatibility

This guide targets `v4.13.014` and the help revision date `24.04.2018`.

Key changes in this version:
- Unicode / UTF-8 file support;
- 64-bit build;
- improved extended-desktop support;
- basic syntax validation;
- new instructions `HGETPID`, `ARRSORT`, `GETMESSAGE`, `CHAR`;
- new system variables `$_pdir`, `$_hwnd`, `$_hwnd_self`, `$_time_str`, `$_date_str`, `$_ver_self`, `$_ver_sys`, `$_arch_sys`, `$_param_str`;
- improvements to `READMEM`, `WRITEMEM`, `STRPOS`, `DIST`, `KEYSTRING`, `GETFILELIST`, and `GETDIRLIST`.

## What Is In `keywords.txt`

`data/keywords.txt` is the list of words highlighted by the editor. It is useful as an index, but not every word in that file is documented as a runtime instruction in the current manual.

Check carefully for:
- legacy names;
- old aliases;
- words used by the editor only.

Words present in `keywords.txt` but not documented in the current `all_*.htm` language reference:
- `BREAK`
- `GOSUB`
- `HTTPPOST`
- `IF_KEYDOWN`
- `IF_TIME`
- `LOAD`
- `TRAYSAY`

Treat them as legacy, removed, undocumented, or editor-only unless you have an additional primary source for the exact target environment.

For strict code generation, rely on:
1. `help.chm`
2. this guide
3. templates in `data/lang/en/templates`

Template caution:
- `data/lang/en/templates/sub.txt` still shows legacy `gosub(...)` syntax.
- `data/lang/en/qinsert_menu.txt` contains convenience snippets and some stale signatures, so do not treat it as an API contract.

## Minimal Checklist For Script Generation

- Decide whether you need normal mode or window-bound mode.
- If you analyze the screen, call `getscreen` first.
- If you need coordinates of a found object, read `$_return1` and `$_return2`.
- If you need a list of results, use arrays and `scanpicture` / `scanpxl`.
- If you need typed text, use `keystring`.
- If you need repeated logic, check whether `sub` or `thread` is enough.
- If you need external code, use `call` for a DLL plugin or `execute` for a file.
- If the script should start automatically, use `#autorun`.
