"""Qt-free process ownership shared by Screph and its standalone libraries.

Platform detection (``platform_support``), bounded pipe transports to helper
processes (``pipe_transport*``), Windows job objects and process trees
(``windows_*``) and Linux session/scope ownership (``linux_*``). The package
depends on the standard library only; ``ctypes`` bindings load lazily.
"""
