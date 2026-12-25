"""Errors shared by input actions and transports; importing them needs no GUI."""


class InputEmulationError(RuntimeError):
    """The selected input implementation could not complete an operation."""


class InputCancelled(InputEmulationError):
    """Input was cancelled; the interrupted operation must not be replayed blindly."""


class InputTargetChanged(InputEmulationError):
    """The application must observe a fresh target before issuing another effect."""


class InputUnavailable(InputEmulationError):
    """The selected implementation cannot perform the requested operation."""
