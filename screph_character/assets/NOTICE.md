# Screph Character Materials

The current `brand_robot.py`, `robot_actor.py` and the character components are written as
an independent implementation. They do not import the Qt example named below.

The head uses the geometry and weakened animation curves of the Screph logo.
The source URL and SHA-256 are in [provenance.json](provenance.json).
`website-logo-animated.svg` is the source logo; `head-logo-source.svg` is the version of the
monitor without text.

[narration/manifest.json](narration/manifest.json) keeps the provenance,
texts and SHA-256 of three previously prepared Google Vids / Nyla recordings.
They are used by the playground and the demonstration. The transfer did not perform new
synthesis. The open source copy contains the manifest without the recordings.

The PySide6 Drag and Drop Robot example (BSD-3-Clause) served as a reference and is not
part of this repository. Its address, its SHA-256 and the address of its license are in
[provenance.json](provenance.json).

The PySide6 and NumPy dependencies already belong to the project environment; the transfer
does not change their versions or terms of use. This document records the provenance of
materials, not the qualification of a future installer or public delivery.
