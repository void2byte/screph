"""Drivers of catalogued Canvas actions, one module per surface.

A driver is a generator ``driver(h)`` that performs one action through real
widgets with ``h`` (``ActionHarness``), yields wait conditions and asserts what
the user would see. Importing this package registers every driver.
"""

from .registry import DRIVERS, driver  # noqa: F401
from . import tools, keyboard, gestures, menus, map, header, image_edit, panel, whole_map  # noqa: F401
