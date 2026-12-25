"""Inert X11 adapter for the common contained window process owner."""
from .window_worker_protocol import X11_PROTOCOL
from .window_process_provider import WindowProcessProvider


class X11WindowProvider(WindowProcessProvider):
    error_codes = X11_PROTOCOL.provider_error_codes

    def __init__(self, *, transport_factory=None, command_factory=None, output_format="bgra8"):
        super().__init__(X11_PROTOCOL, transport_factory=transport_factory,
                         command_factory=command_factory, output_format=output_format)
