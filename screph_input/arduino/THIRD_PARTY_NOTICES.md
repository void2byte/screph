# Arduino firmware: sources and third-party notices

The firmware for Arduino Leonardo (ATmega32U4) was written by the author of Screph and is
distributed under the license of the repository, `AGPL-3.0-only` (see [LICENSE](../../LICENSE)).
A compiled image also contains parts of the Arduino core and of the AVR C library; they keep
their own licenses, listed below.

## Images and their sources

| Image | Source |
| --- | --- |
| `leonardo_hid_bridge.ino.hex` | `leonardo_hid_bridge/`, profile `compatible` |
| `leonardo_hid_only.ino.hex` | `leonardo_hid_bridge/`, profile `hid-only` |
| `leonardo_input_only.ino.hex` | `leonardo_hid_bridge/`, profile `input-only` |
| `leonardo_input_emulate.ino.hex` | `ArduinoSketch.cpp` (serial protocol) |

The first three images were built with Arduino CLI 1.5.1, the core `arduino:avr` 1.8.6 and
AVR GCC 7.3.0. The tool versions of the serial image were not recorded.

To rebuild an image with your own version of the libraries, install Arduino CLI and the
`arduino:avr` core, change the libraries if needed and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\leonardo_hid_bridge\build_hid_firmware.ps1 -Profile all
```

For the serial image, copy `ArduinoSketch.cpp` to `ArduinoSketch/ArduinoSketch.ino`, install the
`Keyboard` and `Mouse` libraries and compile the sketch for `arduino:avr:leonardo`.

The profiles `hid-only` and `input-only` use the USB identifier `1209:0002`, which pid.codes
reserves for private testing. Do not use it on devices that you sell or give to other people.

## Arduino core and libraries

- [ArduinoCore-avr 1.8.6](https://github.com/arduino/ArduinoCore-avr/tree/1.8.6): the core files
  under LGPL-2.1-or-later. Copyright (c) 2005-2014 Arduino Team, Arduino LLC, David A. Mellis,
  Hernando Barragan, Nicholas Zambetti, Adrian McEwen, Martino Facchin.
- [Keyboard](https://github.com/arduino-libraries/Keyboard) and
  [Mouse](https://github.com/arduino-libraries/Mouse), only in the serial image: LGPL-2.1-or-later.
  Copyright (c) 2015 Arduino LLC; portions Copyright (c) 2011 Peter Barrett.

The text of the license is in [LICENSE.LGPL-2.1.txt](LICENSE.LGPL-2.1.txt).

The USB part of the core (`USBCore.cpp`, `CDC.cpp`, `HID.cpp`) has its own terms.
Copyright (c) 2010-2011 Peter Barrett, sleep and wakeup support by Michael Dreher;
Copyright (c) 2015 Arduino LLC:

```text
Permission to use, copy, modify, and/or distribute this software for
any purpose with or without fee is hereby granted, provided that the
above copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL
WARRANTIES WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR
BE LIABLE FOR ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES
OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,
ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS
SOFTWARE.
```

## AVR C library

Parts of [avr-libc](https://github.com/avrdudes/avr-libc). Copyright (c) 2002-2013
Marek Michalkiewicz, Joerg Wunsch, Eric B. Weddington, Dean Camera, Atmel Corporation and other
contributors; portions Copyright (c) 1990-1994 The Regents of the University of California.

```text
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright
notice, this list of conditions and the following disclaimer.

* Redistributions in binary form must reproduce the above copyright
notice, this list of conditions and the following disclaimer in
the documentation and/or other materials provided with the
distribution.

* Neither the name of the copyright holders nor the names of
contributors may be used to endorse or promote products derived
from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
```

Support routines of the compiler (`libgcc`) are used under the GCC Runtime Library Exception.
