"""Catalog policies are local; repeated discovery only identifies eligible live surfaces."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from runtime.host_execution import window_catalog as catalog
from runtime.host_execution.protocol import Refused
from runtime.host_execution.window_actions import CLICK, FOCUS
from runtime.host_execution.window_identity import Surface, read_document


ENDPOINT = dict(node="office", slot="window", pairing="a" * 64)
REQUEST = dict(node="office", slot="window", executable="Example.EXE")


NORMAL = catalog._TokenScope(1, 8192, False, False, frozenset({1, 2}), frozenset({1}))


def enable(journal, **overrides):
    options = dict(ENDPOINT, operations=[CLICK, FOCUS], backend="hid")
    return catalog.enable(journal, **dict(options, **overrides))


def test_owner_updates_one_catalog_and_retains_previous_generation(tmp_path, desktop):
    old = enable(tmp_path)
    other = enable(tmp_path, pairing=None, operations=[], backend=None)
    before = catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT['pairing'])
    options = dict(ENDPOINT, backend='hid', operations=[CLICK, FOCUS, 'library.input'])
    with pytest.raises(Refused, match='window.catalog_conflict'):
        catalog.update(tmp_path, **options, expected='0' * 64)
    assert catalog._policy(tmp_path, **ENDPOINT)['generation'] == read_document(
        catalog.policy_path(tmp_path, **ENDPOINT))['generation']
    new = catalog.update(tmp_path, **options, expected=old)
    assert new != old
    assert read_document(tmp_path / 'window-catalog-history' / (old + '.json'))['operations'] == [CLICK, FOCUS]
    assert enable(tmp_path, pairing=None, operations=[], backend=None) == other
    after = catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT['pairing'])
    assert after[0]['resource']['reference'] != before[0]['resource']['reference']
    assert 'library.input' in after[0]['resource']['operations']


def test_catalog_update_rejects_live_desktop_owner(tmp_path):
    from runtime.host_execution.ledger import _acquire, _files
    from runtime.host_execution.protocol import DESKTOP_RESOURCE
    old = enable(tmp_path)
    lock = _acquire(_files(tmp_path, DESKTOP_RESOURCE)[0])
    try:
        with pytest.raises(Refused, match='execution.resource_busy'):
            catalog.update(tmp_path, **ENDPOINT, backend='hid', operations=[CLICK, FOCUS, 'library.input'], expected=old)
    finally:
        lock.rollback()
        lock.close()
    assert enable(tmp_path) == old


@pytest.fixture
def desktop(monkeypatch):
    surface = Surface(100, 42, 10_000, r"C:\private\example.exe", 1, "test-sid", "one", "Class",
                      40, 50, 640, 480)
    surfaces = {
        100: surface, 101: replace(surface, hwnd=101, title="two"),
        102: replace(surface, hwnd=102, pid=44, user="other-sid"),
        103: replace(surface, hwnd=103, pid=45, session=2),
        104: replace(surface, hwnd=104, pid=46, executable=r"C:\private\other.exe"),
        105: replace(surface, hwnd=105), 106: replace(surface, hwnd=106),
    }

    def processes(pid=None, *, include_image=False):
        proc = surface if pid is None else next(s for s in surfaces.values() if s.pid == pid)
        return dict(image=proc.executable, created_at=proc.created_at, running=True,
                    session_id=proc.session, user_sid=proc.user)

    def windows(*, exclude_process_id):
        return [SimpleNamespace(hwnd=s.hwnd, process_id=s.pid, class_name=s.window_class, minimized=s.hwnd == 105)
                for s in surfaces.values()]

    def inspect(hwnd, pid, *, variable_title):
        assert variable_title and hwnd in (100, 101) and pid == surfaces[hwnd].pid
        return surfaces[hwnd]

    monkeypatch.setattr(catalog, "process_context", processes)
    monkeypatch.setattr(catalog, "enumerate_top_level_windows", windows)
    monkeypatch.setattr(catalog, "is_window_cloaked", lambda hwnd: hwnd == 106)
    monkeypatch.setattr(catalog, "inspect_surface", inspect)
    monkeypatch.setattr(catalog, "_require_desktop", lambda hwnd=None: surfaces[hwnd].pid if hwnd else None)
    monkeypatch.setattr(catalog, "_token_scope", lambda pid: NORMAL)
    monkeypatch.setattr(catalog, "_foreground", lambda: 101)
    return surfaces


def test_discovery_keeps_all_owned_matches_and_reuses_resources(tmp_path, desktop):
    generation = enable(tmp_path)
    assert generation == enable(tmp_path)
    discover = lambda: catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"])
    found = discover()
    assert [r["native_id"] for r in found] == [100, 101]
    assert [r["foreground"] for r in found] == [False, True]
    assert found[0]["resource"]["reference"] != found[1]["resource"]["reference"]
    assert all(set(r) == {"title", "pid", "native_id", "created_at", "window_class", "foreground", "resource"}
               for r in found)
    assert "private" not in repr(found) and "test-sid" not in repr(found)
    assert discover() == found
    desktop[100] = replace(desktop[100], title="changed")
    assert discover()[0] == dict(found[0], title="changed")
    records = list((tmp_path / "window-resources").glob("*.json"))
    assert len(records) == 2 and all(read_document(path)["catalog"] == generation for path in records)


def test_separate_policies_and_revoked_resource(tmp_path, desktop):
    enable(tmp_path)
    with pytest.raises(Refused, match="window.catalog_disabled"):
        catalog.discover(tmp_path, REQUEST, pairing=None)
    local = enable(tmp_path, pairing=None, operations=[], backend=None)
    found = catalog.discover(tmp_path, REQUEST, pairing=None)
    assert all(not row["resource"]["operations"] for row in found)
    row = read_document(next((tmp_path / "window-resources").glob("*.json")))
    assert row["catalog"] == local
    catalog.validate(tmp_path, row)
    with pytest.raises(Refused, match="window.catalog_conflict"):
        enable(tmp_path, pairing=None)
    scope = dict(ENDPOINT, pairing=None)
    catalog.policy_path(tmp_path, **scope).unlink()
    with pytest.raises(Refused, match="window.catalog_disabled"):
        catalog.validate(tmp_path, row)
    assert enable(tmp_path, pairing=None, operations=[], backend=None) != local
    with pytest.raises(Refused, match="window.resource_revoked"):
        catalog.validate(tmp_path, row)
    assert catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"])


@pytest.mark.parametrize("changes", [dict(pairing="different"), dict(node="../office"), dict(slot=""),
                                     dict(operations=["process.start"]), dict(operations=[CLICK, CLICK]),
                                     dict(backend="native"), dict(backend=None), dict(operations=[FOCUS])])
def test_invalid_local_policy(tmp_path, changes):
    with pytest.raises(Refused):
        enable(tmp_path, **changes)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("change", [dict(slot="other"), dict(node="other"), dict(executable="*.exe"),
                                    dict(executable=r"C:\bench\example.exe"), dict(executable="app.exe /x"),
                                    dict(executable="folder/app.exe"), dict(hwnd=100)])
def test_wrong_endpoint_or_query_never_enumerates(tmp_path, change, monkeypatch):
    enable(tmp_path)
    monkeypatch.setattr(catalog, "enumerate_top_level_windows", lambda **_: pytest.fail("unexpected enumeration"))
    with pytest.raises(Refused):
        catalog.discover(tmp_path, dict(REQUEST, **change), pairing=ENDPOINT["pairing"])


def test_no_partial_matches_when_surface_is_replaced(tmp_path, desktop, monkeypatch):
    enable(tmp_path)
    inspect = catalog.inspect_surface
    def changed(hwnd, pid, *, variable_title):
        s = inspect(hwnd, pid, variable_title=variable_title)
        if hwnd == 101:
            desktop[hwnd] = replace(s, left=s.left + 1)
        return s
    monkeypatch.setattr(catalog, "inspect_surface", changed)
    with pytest.raises(Refused, match="window.target_changed"):
        catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"])
    assert not (tmp_path / "window-resources").exists()


def test_inaccessible_process_omitted_but_owner_errors_fail_whole_query(tmp_path, desktop, monkeypatch):
    enable(tmp_path)
    processes = catalog.process_context
    class TokenError(Exception):
        winerror = 5

    def protected(pid=None, *, include_image=False):
        if pid == 44:
            raise TokenError()
        return processes(pid, include_image=include_image)

    monkeypatch.setattr(catalog, "process_context", protected)
    assert len(catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"])) == 2
    TokenError.winerror = 6
    with pytest.raises(TokenError):
        catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"])


def test_inactive_desktop_revokes_discovery_and_existing_resource(tmp_path, desktop, monkeypatch):
    enable(tmp_path)
    catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"])
    row = read_document(next((tmp_path / "window-resources").glob("*.json")))

    def inactive(hwnd=None):
        raise Refused("window.inactive_desktop")

    monkeypatch.setattr(catalog, "_require_desktop", inactive)
    with pytest.raises(Refused, match="window.inactive_desktop"):
        catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"])
    with pytest.raises(Refused, match="window.inactive_desktop"):
        catalog.validate(tmp_path, row)


@pytest.mark.parametrize("difference", [dict(elevated=True), dict(integrity=12288), dict(ui_access=True),
                                        dict(logon=77), dict(privileges=frozenset({1, 2, 3})),
                                        dict(enabled=frozenset({1, 2}))])
def test_stronger_or_separate_token_filtered_and_rechecked_on_use(tmp_path, desktop, monkeypatch, difference):
    enable(tmp_path)
    catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"])
    row = read_document(next((tmp_path / "window-resources").glob("*.json")))
    monkeypatch.setattr(catalog, "_token_scope", lambda pid: replace(NORMAL, **difference) if pid == 42 else NORMAL)
    assert catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"]) == []
    with pytest.raises(Refused, match="window.privilege_denied"):
        catalog.validate(tmp_path, row)


def test_same_logon_with_lower_integrity_and_fewer_privileges_can_be_listed(tmp_path, desktop, monkeypatch):
    enable(tmp_path)
    restricted = replace(NORMAL, integrity=4096, privileges=frozenset({1}), enabled=frozenset())
    monkeypatch.setattr(catalog, "_token_scope", lambda pid: restricted if pid == 42 else NORMAL)
    assert len(catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"])) == 2


def test_unreadable_token_never_grants_resource(tmp_path, desktop, monkeypatch):
    enable(tmp_path)
    def read_token(pid):
        if pid == 42:
            raise PermissionError()
        return NORMAL
    monkeypatch.setattr(catalog, "_token_scope", read_token)
    assert catalog.discover(tmp_path, REQUEST, pairing=ENDPOINT["pairing"]) == []
    assert not (tmp_path / "window-resources").exists()
