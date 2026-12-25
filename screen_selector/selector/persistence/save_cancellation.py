"""Cooperative cancellation is allowed only before artifact publication."""


class AutosaveSuperseded(Exception):
    """A detached autosave snapshot was replaced by a lifecycle save."""
