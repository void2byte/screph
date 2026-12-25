# FakerInput 0.1.1

FakerInput is a Windows driver that creates a virtual HID keyboard and mouse
through the UMDF/HID stack built into Windows. Screph uses it as the
`faker_input` input backend.

The Screph build for Windows contains the official x64 installer in this
directory. The open source repository does not contain it: download the x64 MSI
from the release page below and save it here as
`FakerInput_Setup_0.1.1_x64.msi`.

- Upstream: [Ryochan7/FakerInput](https://github.com/Ryochan7/FakerInput)
- Release: [v0.1.1](https://github.com/Ryochan7/FakerInput/releases/tag/v0.1.1)
- License: MIT (see `LICENSE`)
- Publisher: Ryodigi Solutions LLC
- SHA-256: `4C0AEFB7340051A91D606776243298B5CD1143EF5508BBAE6800C474F9ED0840`

To install the driver, open the `Input Emulation` page in Screph and set
`Communication mode` to `Standard HID-keyboard and mouse (FakerInput)`.
A program that uses the `screph_input` library without the Screph window calls
`input_emulator.prepare_connection_mode("faker_input")` from
`screph_input.input_devices.wrapper`. If the driver already works, nothing is
installed.

Before starting the MSI, Screph checks its SHA-256 against the value above, and
checks that its Authenticode signature is valid and belongs to the publisher.
The MSI is then installed by `msiexec` without its own windows, after one
standard UAC prompt. The driver does not need Visual Studio, WDK, Python
packages, or a separate runtime on the target machine.

After installation, and each time it opens the device, Screph requires a
keyboard served by `kbdhid` and a mouse served by `mouhid`, both belonging to the
same FakerInput instance. The control collection through which Screph sends
commands is not enough by itself. Windows may need a restart before the keyboard
and mouse appear. In that case the settings page shows an error and returns to
the previous mode, and the library raises `InputEmulationError`. Restart Windows
and select the FakerInput mode again.

FakerInput is still a software-created device. Its control collection and
virtual parent remain observable in detailed device-stack diagnostics; this
package must not be documented as indistinguishable from physical USB hardware.
