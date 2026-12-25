# Code: platforms and repeated search

Before input, record the actual capture size, crop, display/device ID, rotation/mirror,
source→target transform and target generation. The W/H ratio alone is sufficient only when
the full frame is scaled without crop, letterbox or rotation. Verify this condition
first; do not use the ratio to guess a missing mapping.

| Surface | What must be preserved |
| --- | --- |
| Windows | physical virtual desktop bounds, monitor/window identity, client/frame convention; a negative origin is allowed. DPR is applied once when logical pixels are converted to physical ones; Screph coordinates are already physical |
| Linux | the selected capture/input backend and its declared space. Screph window capture and local input require an X11 session; Wayland, including XWayland, is not supported |
| Android/mirror | device/display ID, actual decoded frame, crop/rotation/scale and a confirmed mapping to device input; desktop mirror pixels are not device pixels. Screph has no Android capture or input backend: for it, a mirror is an ordinary desktop window |

[scrcpy video](https://github.com/Genymobile/scrcpy/blob/master/doc/video.md)
separates crop, capture orientation and client orientation; stream sizes may change. Keep
the actual geometry for the given frame, reset the mapping on resize/rotation.
[Airtest Windows 1.3](https://airtest.readthedocs.io/en/v1.3.0/_modules/airtest/core/win/win.html)
has dpifactor and monitor offsets; this is not a universal correction on top of Screph's
already physical coordinates.
[SikuliX OCR 2.0.5](https://github.com/oculix-org/SikuliX1/blob/2.0.5-final/API/src/main/java/org/sikuli/script/OCR.java)
scales by text height/settings: OCR scale is not screen DPR.

[Appium image-element eed26a2](https://github.com/appium/appium/blob/eed26a25fc87cdb8123cdbf9981af019749e6b83/packages/images-plugin/lib/image-element.ts)
can repeat an image search, but with updatePos disabled it keeps the old coordinates
after a shift. Screph requires current localization **and** semantic identity; a
staleness check by itself is no guarantee of a fresh action point. Similar icons after
scroll are not one record; check the full row/container key.

The external [ADB skill](https://github.com/pengdev/claude-adb-skill/blob/7cba3bcfb265cc2e420d9ab4e118b990f1f0fb4d/SKILL.md)
is not imported: its commands, tool installation, cleanup and permissions belong to
another host. Its useful principle also applies here: after zoom, search for the target
again. Do not run adb or input commands from that page; use the selected Screph runtime.

Verification: roundtrip and control points at the corners/inside the target, window move,
rotation/crop, monitor change, stale claim, similar window and the outermost pixel.
Do not clamp erroneous coordinates; take a new snapshot and resolve the mapping again.
Correct coordinates and sent input still require a postcondition.
