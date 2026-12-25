"""Shared translation context for the finite character action vocabulary."""
from PySide6.QtCore import QCoreApplication
from screph_character.action_catalog import ACTION_BY_NAME


def action_label(name):
    return QCoreApplication.translate("CharacterActionCatalog", ACTION_BY_NAME[name].label)
