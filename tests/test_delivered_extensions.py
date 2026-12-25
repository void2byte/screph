"""A personal extension from a signed change runs from memory, under the checks of a connected folder."""

import json
import sys

import pytest

from application_plugins import catalog, delivered
from program_change_support import PROGRAM, DeveloperKey, payload
from runtime.program_changes import startup
from runtime.program_changes.documents import new_request
from runtime.program_changes.signatures import open_change

PLUGIN = """from .values import NAME
from application_plugins import PluginContribution, PluginHandle

def plugin():
    return PluginContribution("example", NAME, lambda host: PluginHandle())
"""


def manifest(identity="example", entry="pack.plugin:plugin", host="application", **changes):
    return json.dumps({"format": "screph.plugin.v1", "id": identity, "title": "Example", "api_version": 1,
                       "entry_points": {host: entry}, **changes}).encode()


def files(**changes):
    return {"screph-plugin.json": manifest(), "pack/__init__.py": b"", "pack/plugin.py": PLUGIN.encode(),
            "pack/values.py": b'NAME = "Example"\n', **changes}


@pytest.fixture
def received(monkeypatch):
    """Return a function that starts the process with signed extensions."""
    connections = []
    monkeypatch.setattr(catalog, "list_connections", lambda: connections)
    key = DeveloperKey()

    def forget():
        catalog._snapshot.cache_clear()
        catalog._load.cache_clear()
        catalog._errors.clear()
        for name in list(sys.modules):
            if name.startswith("application_plugins._personal_"):
                sys.modules.pop(name)
        sys.meta_path[:] = [item for item in sys.meta_path
                            if not isinstance(item, (catalog._ConfinedFinder, delivered.MemoryFinder))]

    def start(*extensions):
        forget()
        applied = {}
        for number, (identity, content) in enumerate(extensions, 214):
            request = new_request(installation="a" * 64, kind="change", text="An extension", program=PROGRAM)
            change = open_change(key.sign(payload(request, change_id=f"{number:032x}", number=number,
                                                  extension=(identity, content))), key.trust)
            applied[change.id] = change
        monkeypatch.setattr(startup, "_current", startup.Activation(applied=applied))
        return connections

    yield start
    forget()


def test_a_received_extension_runs_from_memory(received, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    received(("example", files()))
    contribution, = catalog.load_contributions("application")
    assert contribution.title == "Example" and catalog.diagnostics() == {}
    module, = (module for name, module in sys.modules.items() if name.endswith(".pack.values"))
    assert module.__name__.startswith("application_plugins._personal_")
    assert not hasattr(module, "__file__") and getattr(module, "__cached__", None) is None
    assert module.__spec__.origin == "<change 214>/example/pack/values.py"
    assert list(tmp_path.iterdir()) == [] and "pack" not in sys.modules
    assert catalog.load_contributions("workspace") == []  # not an entry point of this extension


def test_a_folder_without_init_is_a_package(received):
    content = files()
    del content["pack/__init__.py"]
    received(("example", content))
    assert len(catalog.load_contributions("application")) == 1


def test_a_module_that_is_not_in_the_signed_list_is_refused(received, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(tmp_path)
    (tmp_path / "hidden.py").write_text("NAME = 'x'\n")
    received(("example", files(**{"pack/plugin.py": b"from . import hidden\n" + PLUGIN.encode()})))
    assert catalog.load_contributions("application") == []
    reason = catalog.diagnostics()["example:application"]
    assert "hidden" in reason and reason.startswith(("ImportError", "ModuleNotFoundError"))


@pytest.mark.parametrize("identity, content, code", [
    ("other", files(), "plugin_identity_mismatch"),
    ("example", files(**{"screph-plugin.json": manifest(entry="pack.absent:plugin")}), "plugin_entry_point_missing"),
    ("example", files(**{"screph-plugin.json": manifest(api_version=2)}), "plugin_manifest_version_unsupported"),
    ("example", files(**{"screph-plugin.json": b"{"}), "JSONDecodeError"),
])
def test_a_wrong_manifest_is_refused_with_a_reason(received, identity, content, code):
    received((identity, content))
    assert catalog.load_contributions("application") == []
    assert code in catalog.diagnostics()[identity]


def test_the_contribution_must_match_the_manifest(received):
    received(("example", files(**{"pack/plugin.py": PLUGIN.replace('"example"', '"another"').encode()})))
    assert catalog.load_contributions("application") == []
    assert "plugin_factory_descriptor_mismatch" in catalog.diagnostics()["example:application"]


def connected_folder(tmp_path, identity):
    root = tmp_path / "folder"
    for name, data in files(**{"screph-plugin.json": manifest(identity),
                               "pack/plugin.py": PLUGIN.replace('"example"', repr(identity)).encode()}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    read = catalog.read_manifest(root)
    return {"path": str(root), "id": identity, "manifest_sha256": read.sha256, "enabled": True}


def test_a_repeated_id_switches_both_off(received, tmp_path):
    connections = received(("example", files()))
    connections.append(connected_folder(tmp_path, "example"))
    assert catalog.load_contributions("application") == []
    assert catalog.diagnostics() == {"example": "plugin_identity_duplicate"}


def test_folders_and_received_extensions_work_together(received, tmp_path):
    connections = received(("example", files()), ("second", files(**{
        "screph-plugin.json": manifest("second"), "pack/values.py": b'NAME = "Second"\n',
        "pack/plugin.py": PLUGIN.replace('"example"', '"second"').encode()})))
    connections.append(connected_folder(tmp_path, "third"))
    loaded = {item.id: item.title for item in catalog.load_contributions("application")}
    assert loaded == {"third": "Example", "example": "Example", "second": "Second"}


def test_unreadable_connections_do_not_cost_a_received_extension(received, monkeypatch):
    received(("example", files()))

    def broken():
        raise OSError("damaged")

    monkeypatch.setattr(catalog, "list_connections", broken)
    assert len(catalog.load_contributions("application")) == 1 and "settings" in catalog.diagnostics()


def test_the_manager_shows_it_without_switches(received, qtbot):
    from application_plugins.manager_widget import PluginManagerDialog

    class Settings:
        def get_setting(self, key, default=None, expected_type=None):
            return default

    received(("example", files()), ("other", files()))
    dialog = PluginManagerDialog(settings_manager=Settings(), contributions=[])
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.list_widget.count() == 2, timeout=10000)
    first = dialog.list_widget.item(0).text()
    assert first.startswith("Example") and "Получено от разработчика" in first
    assert "214" in dialog.details.text()
    for name in ("toggle_button", "disconnect_button", "code_button"):
        assert not getattr(dialog, name).isEnabled()
    dialog.list_widget.setCurrentRow(1)
    assert "plugin_identity_mismatch" in dialog.details.text()
