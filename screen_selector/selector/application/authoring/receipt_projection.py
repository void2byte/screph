"""Prepared receipt data. Consumers never perform Learning I/O while drawing."""

from copy import deepcopy


class FrameReceiptProjection:
    def __init__(self):
        self._entries = {}

    def clear(self):
        self._entries.clear()

    def get(self, subject):
        entry = self._entries.get(subject)
        return entry[1] if entry else None

    def refresh(self, items, project) -> bool:
        """Rebuild the entries; True when any receipt entry changed."""
        retained = {}
        for subject, item in items:
            properties = item.properties or {}
            if not properties.get("learning_dataset_receipt"):
                continue
            geometry = getattr(item, "geometry_v1", None)
            payload = geometry.to_payload() if geometry is not None else None
            # Only receipt inputs, never an unrelated object's arbitrary payload.
            key = (properties.get("learning_dataset_receipt"), payload)
            previous = self._entries.get(subject)
            if previous is not None and previous[0] == key:
                retained[subject] = previous
            else:
                retained[subject] = (
                    deepcopy(key),
                    project(properties, geometry=payload),
                )
        changed = retained.keys() != self._entries.keys() or any(
            entry is not self._entries.get(subject) for subject, entry in retained.items()
        )
        self._entries = retained
        return changed
