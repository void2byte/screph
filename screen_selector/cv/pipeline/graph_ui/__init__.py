"""Compatibility shim for the old graph_ui package path.

The actual advanced CV-method pipeline UI now lives under
`screen_selector.cv.pipeline.method_graph_ui` to avoid confusion with the
higher-level selector canvas/element graph.
"""

from ..method_graph_ui import *  # noqa: F401,F403
