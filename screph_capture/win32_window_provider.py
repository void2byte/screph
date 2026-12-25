"""Inert Win32 adapter for the common contained window process owner."""
from .window_worker_protocol import WIN32_PROTOCOL
from .window_process_provider import WindowProcessProvider


class Win32WindowProvider(WindowProcessProvider):
    error_codes = WIN32_PROTOCOL.provider_error_codes

    def __init__(self, *, transport_factory=None, command_factory=None, output_format="bgra8"):
        super().__init__(WIN32_PROTOCOL, transport_factory=transport_factory,
                         command_factory=command_factory, output_format=output_format)
