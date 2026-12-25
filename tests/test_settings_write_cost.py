"""Ordinary settings writes stay exact while avoiding repeated whole-tree work."""

import copy
import os

import pytest

from settings_modules.agent_settings import _credential_name
from settings_modules.settings_history_contracts import safe_key
from settings_modules.settings_manager import SettingsManager
from settings_modules.settings_patch import clone_settings_value

KEY = "ide.send_to_ide_enabled"


def _manager(tmp_path):
    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    saves = []
    store = manager._settings_service.store
    original = store.save

    def counted(values):
        saves.append(copy.deepcopy(values))
        return original(values)

    store.save = counted
    return manager, saves


def test_unchanged_value_does_not_rewrite_the_store(tmp_path):
    manager, saves = _manager(tmp_path)
    current = manager.get_setting(KEY, False, expected_type=bool)
    before = os.stat(manager.settings_path).st_mtime_ns

    assert manager.set_setting(KEY, current) is True

    assert saves == []
    assert os.stat(manager.settings_path).st_mtime_ns == before
    assert manager.get_setting(KEY, not current, expected_type=bool) is current


def test_changed_value_is_committed_and_survives_reload(tmp_path):
    manager, saves = _manager(tmp_path)
    current = manager.get_setting(KEY, False, expected_type=bool)

    assert manager.set_setting(KEY, not current) is True

    assert len(saves) == 1
    reloaded = SettingsManager(settings_file=manager.settings_path)
    assert reloaded.get_setting(KEY, current, expected_type=bool) is (not current)


def test_same_value_still_commits_after_another_writer_replaced_the_file(tmp_path):
    manager, saves = _manager(tmp_path)
    current = manager.get_setting(KEY, False, expected_type=bool)
    stamp = os.stat(manager.settings_path)
    # Another process published a revision this manager has not observed.
    os.utime(manager.settings_path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 5_000_000_000))

    assert manager.set_setting(KEY, current) is True

    assert len(saves) == 1


def test_same_value_still_commits_pending_session_edits(tmp_path):
    manager, saves = _manager(tmp_path)
    current = manager.get_setting(KEY, False, expected_type=bool)
    page = int(manager.get_setting("ui.last_settings_page", 0, expected_type=int))
    manager.settings.setdefault("ui", {})["last_settings_page"] = page + 1
    assert manager.is_dirty()

    assert manager.set_setting(KEY, current) is True

    assert len(saves) == 1


def test_settings_clone_is_independent_and_keeps_non_json_values():
    marker = (1, [2, 3])
    source = {"a": {"b": [1, {"c": "text"}], "flag": True, "none": None}, "t": marker}

    clone = clone_settings_value(source)

    assert clone == source
    assert clone["a"] is not source["a"]
    assert clone["a"]["b"] is not source["a"]["b"]
    assert clone["a"]["b"][1] is not source["a"]["b"][1]
    assert type(clone["a"]["flag"]) is bool
    assert clone["t"] == marker and clone["t"][1] is not marker[1]


def test_cached_key_classification_keeps_its_verdicts():
    for _ in range(2):  # the second round answers from the cache
        assert _credential_name("API-Key")
        assert _credential_name("client_secret")
        assert _credential_name("Authorization")
        assert not _credential_name("tokenizer")
        assert not _credential_name(7)
        assert safe_key("cv.panel.last_mode")
        assert not safe_key("llm.providers.openai.api_key")
        assert not safe_key("codex_agent.permission_mode")
        assert not safe_key("ui.last_settings_page")
        assert not safe_key("")
        assert not safe_key(None)
        assert not safe_key("k" * 257)


OTHER_KEY = "ai_agent.competencies.cv.enabled"
PAGE_KEY = "ui.last_settings_page"
LAST_MODE = {"ui_mode": "single_method", "single_method": "Edges"}


def _history_changes(manager):
    from settings_modules.change_history import get_settings_history

    return get_settings_history(manager).list_changes()


def _recorded(group):
    return sorted((item["key"], item["before"], item["after"]) for item in group["changes"])


def test_one_write_reads_the_store_once_and_records_the_exact_change(tmp_path):
    manager, saves = _manager(tmp_path)
    loads = []
    json_store = manager._settings_service.store.store
    original = json_store.load
    json_store.load = lambda: (loads.append(1), original())[1]
    current = manager.get_setting(KEY, False, expected_type=bool)
    recorded = len(_history_changes(manager))

    assert manager.set_setting(KEY, not current) is True

    assert len(loads) == 1 and len(saves) == 1
    changes = _history_changes(manager)
    assert len(changes) == recorded + 1
    assert _recorded(changes[0]) == [(KEY, current, not current)]
    assert changes[0]["persisted"] is True


def _flat_changes(before, after):
    """The changes ``SettingsHistory.track_write`` derives from two projections."""
    from settings_modules.settings_history_contracts import exact_json

    changes = {}
    for key in set(before) | set(after):
        if (key in before) == (key in after) and exact_json(before.get(key)) == exact_json(after.get(key)):
            continue
        changes[key] = (key in before, before.get(key), key in after, after.get(key))
    return changes


def _assert_limited_projection_is_exact(before, after, registry):
    from settings_modules.settings_history_contracts import changed_settings_values, safe_settings_values

    full_before, full_after = safe_settings_values(before, registry), safe_settings_values(after, registry)
    limited_before, limited_after = changed_settings_values(before, after, registry)
    assert all(key in full_before and full_before[key] == value for key, value in limited_before.items())
    assert all(key in full_after and full_after[key] == value for key, value in limited_after.items())
    expected = _flat_changes(full_before, full_after)
    assert _flat_changes(limited_before, limited_after) == expected
    return expected


def test_limited_history_projection_reports_the_same_changes_as_the_full_one(tmp_path):
    import random

    from settings_core.stores import MISSING, get_nested, set_nested

    manager, _saves = _manager(tmp_path)
    registry = manager._settings_registry
    base = manager.get_all_settings()
    keys = sorted(spec.key for spec in registry.specs())
    rng = random.Random(20261117)

    def remove(tree, key):
        parts = key.split(".")
        node = tree
        for part in parts[:-1]:
            node = node.get(part) if isinstance(node, dict) else None
            if node is None:
                return
        if isinstance(node, dict):
            node.pop(parts[-1], None)

    def mutate(tree):
        for _ in range(rng.randint(1, 4)):
            key = rng.choice(keys)
            if rng.random() < 0.25 and "." in key:
                key = key.rsplit(".", 1)[0]  # a parent of a registered setting
            value = get_nested(tree, key, MISSING)
            kind = rng.randrange(9)
            if kind == 0:
                remove(tree, key)
            elif kind == 1:
                set_nested(tree, key, None)
            elif kind == 2 and isinstance(value, dict):
                set_nested(tree, key, {**value, "extra": rng.randrange(5)})
            elif kind == 3 and isinstance(value, dict):
                set_nested(tree, key, {**value, "api_key": "secret"})  # must leave the history
            elif kind == 4 and isinstance(value, list):
                set_nested(tree, key, [*value, "added"])
            elif kind == 5 and type(value) is bool:
                set_nested(tree, key, int(value))  # equal number, different JSON
            elif kind == 6 and type(value) is int:
                set_nested(tree, key, float(value))
            elif kind == 7 and type(value) in (int, float):
                set_nested(tree, key, -0.0 if value == 0 else value + 1)
            elif type(value) is bool:
                set_nested(tree, key, not value)
            elif type(value) is str:
                set_nested(tree, key, value + "x")
            else:
                set_nested(tree, key, "replaced")

    changed_runs = 0
    for _ in range(120):
        before = clone_settings_value(base)
        if rng.random() < 0.5:
            mutate(before)
        after = clone_settings_value(before)
        mutate(after)
        changed_runs += bool(_assert_limited_projection_is_exact(before, after, registry))
    assert changed_runs > 40  # the comparison is not vacuous


def test_limited_history_projection_sees_json_only_differences(tmp_path):
    manager, _saves = _manager(tmp_path)
    registry = manager._settings_registry
    base = manager.get_all_settings()

    flag = clone_settings_value(base)
    flag["ide"]["send_to_ide_enabled"] = True
    number = clone_settings_value(flag)
    number["ide"]["send_to_ide_enabled"] = 1  # True == 1 in Python, not in JSON
    assert KEY in _assert_limited_projection_is_exact(flag, number, registry)

    assert _assert_limited_projection_is_exact(base, clone_settings_value(base), registry) == {}


def test_one_commit_publishes_several_keys_once_and_keeps_them_readable_inside(tmp_path):
    manager, saves = _manager(tmp_path)
    first = manager.get_setting(KEY, False, expected_type=bool)
    second = manager.get_setting(OTHER_KEY, True, expected_type=bool)
    recorded = len(_history_changes(manager))

    with manager.one_commit():
        assert manager.set_setting(KEY, not first) is True
        assert manager.set_setting(OTHER_KEY, not second) is True
        assert manager.set_setting("cv_panel.last_mode", dict(LAST_MODE)) is True
        assert saves == []  # nothing is published before the action ends
        assert manager.get_setting(KEY, first, expected_type=bool) is (not first)  # already active

    assert len(saves) == 1
    reloaded = SettingsManager(settings_file=manager.settings_path)
    assert reloaded.get_setting(KEY, first, expected_type=bool) is (not first)
    assert reloaded.get_setting(OTHER_KEY, second, expected_type=bool) is (not second)
    assert reloaded.get_setting("cv_panel.last_mode", None) == LAST_MODE
    changes = _history_changes(manager)
    assert len(changes) == recorded + 1  # one history operation for the action
    assert _recorded(changes[0]) == sorted([(KEY, first, not first), (OTHER_KEY, second, not second)])
    assert not manager.is_dirty()


def test_one_commit_scopes_nest_skip_unchanged_values_and_survive_an_error(tmp_path):
    import pytest

    manager, saves = _manager(tmp_path)
    current = manager.get_setting(KEY, False, expected_type=bool)

    with manager.one_commit():
        assert manager.set_setting(KEY, current) is True
    assert saves == []

    with pytest.raises(RuntimeError):
        with manager.one_commit():
            with manager.one_commit():
                assert manager.set_setting(KEY, not current) is True
            assert saves == []  # an inner scope does not publish
            raise RuntimeError("the action failed after the write")
    assert len(saves) == 1
    reloaded = SettingsManager(settings_file=manager.settings_path)
    assert reloaded.get_setting(KEY, current, expected_type=bool) is (not current)

    assert manager.set_setting(OTHER_KEY, not manager.get_setting(OTHER_KEY, True, expected_type=bool)) is True
    assert len(saves) == 2  # outside a scope a write commits at once again


def test_one_commit_keeps_concurrent_edits_and_wins_its_own_key(tmp_path):
    manager, _saves = _manager(tmp_path)
    another_process = SettingsManager(settings_file=manager.settings_path)
    page = int(manager.get_setting(PAGE_KEY, 0, expected_type=int))
    flag = another_process.get_setting(KEY, False, expected_type=bool)

    with manager.one_commit():
        assert manager.set_setting(PAGE_KEY, page + 1) is True
        assert another_process.set_setting(KEY, not flag) is True  # an unrelated key
        assert another_process.set_setting(PAGE_KEY, page + 2) is True  # the same key

    reloaded = SettingsManager(settings_file=manager.settings_path)
    assert reloaded.get_setting(KEY, flag, expected_type=bool) is (not flag)
    assert reloaded.get_setting(PAGE_KEY, 0, expected_type=int) == page + 1


def test_writes_of_another_thread_or_attribution_are_not_deferred(tmp_path):
    import threading

    from settings_modules.change_history import settings_change

    manager, saves = _manager(tmp_path)
    current = manager.get_setting(KEY, False, expected_type=bool)
    other = manager.get_setting(OTHER_KEY, True, expected_type=bool)
    page = int(manager.get_setting(PAGE_KEY, 0, expected_type=int))

    with manager.one_commit():
        assert manager.set_setting(KEY, not current) is True
        worker = threading.Thread(target=lambda: manager.set_setting(PAGE_KEY, page + 1))
        worker.start()
        worker.join()
        # Not deferred: the scope's pending key is published first, under the
        # scope's own authorship, then the foreign write as its own commit.
        assert len(saves) == 2
        with settings_change(actor="agent", label="agent edit"):
            assert manager.set_setting(OTHER_KEY, not other) is True
        assert len(saves) == 3
    assert len(saves) == 3  # nothing was left to publish

    reloaded = SettingsManager(settings_file=manager.settings_path)
    assert reloaded.get_setting(KEY, current, expected_type=bool) is (not current)
    assert reloaded.get_setting(PAGE_KEY, 0, expected_type=int) == page + 1
    latest = _history_changes(manager)[0]
    assert latest["actor"] == "agent" and _recorded(latest) == [(OTHER_KEY, other, not other)]


def test_processing_panel_action_commits_its_settings_once(tmp_path):
    from types import SimpleNamespace

    from screen_selector.cv.panel.settings_access import (
        cv_panel_settings_action,
        load_cv_panel_method_params_for_panel,
        save_cv_panel_last_mode_for_panel,
        save_cv_panel_method_params_for_panel,
    )

    manager, saves = _manager(tmp_path)
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=manager))
    with cv_panel_settings_action(panel):
        assert save_cv_panel_last_mode_for_panel(panel, dict(LAST_MODE)) is True
        assert save_cv_panel_method_params_for_panel(panel, "general:Edges", {"low": 10}) is True
        assert save_cv_panel_method_params_for_panel(panel, "general:Color", {"k": 3}) is True
        assert saves == []
        # A later write of the same action reads what an earlier one has set.
        assert load_cv_panel_method_params_for_panel(panel, "general:Edges") == {"low": 10}
    assert len(saves) == 1
    reloaded = SimpleNamespace(mw=SimpleNamespace(
        settings_manager=SettingsManager(settings_file=manager.settings_path)))
    assert load_cv_panel_method_params_for_panel(reloaded, "general:Edges") == {"low": 10}
    assert load_cv_panel_method_params_for_panel(reloaded, "general:Color") == {"k": 3}

    class PlainStore:
        """A settings-compatible store without the owner's scope."""

        def __init__(self):
            self.values = {}

        def get_setting(self, key, default=None, expected_type=None):
            return self.values.get(key, default)

        def set_setting(self, key, value):
            self.values[key] = value
            return True

    plain = SimpleNamespace(mw=SimpleNamespace(settings_manager=PlainStore()))
    with cv_panel_settings_action(plain):
        assert save_cv_panel_last_mode_for_panel(plain, dict(LAST_MODE)) is True
    assert plain.mw.settings_manager.values["cv_panel.last_mode"] == LAST_MODE


def test_one_commit_tells_whether_the_publication_was_saved(tmp_path, monkeypatch):
    from settings_core import one_commit

    manager, _saves = _manager(tmp_path)
    current = manager.get_setting(KEY, False, expected_type=bool)

    with manager.one_commit() as commit:
        assert commit.saved is None
        assert manager.set_setting(KEY, not current) is True
    assert commit.saved is True

    def failing(_values):
        raise OSError("disk is full")

    manager._settings_service.store.save = failing
    reported = []
    monkeypatch.setattr(
        "settings_modules.settings_manager.report_settings_persistence_failure",
        lambda **details: reported.append(details["key"]),
    )
    with one_commit(manager) as commit:  # the neutral helper opens the same scope
        assert manager.set_setting(KEY, current) is True
    assert commit.saved is False
    assert reported == [f"settings.save.{KEY}"]
    assert manager.get_setting(KEY, not current, expected_type=bool) is current  # active for the session

    class PlainStore:
        def set_setting(self, key, value):
            return True

    with one_commit(PlainStore()) as commit:
        pass
    assert commit.saved is None  # a store without the scope has no grouped outcome


def test_settings_pages_commit_their_changed_keys_once(tmp_path):
    from dataclasses import replace

    from gui.cv_settings_view_model import CVSettingsViewModel
    from gui.yolo_settings_view_model import YoloSettingsViewModel

    manager, saves = _manager(tmp_path)
    page = CVSettingsViewModel.load(manager)
    edited = replace(page, ocr_language="eng+rus", save_ocr_images=not page.save_ocr_images)
    edited.persist(manager)
    assert len(saves) == 1

    edited.persist(manager)  # nothing changed: nothing is written
    assert len(saves) == 1

    yolo = YoloSettingsViewModel.load(manager)
    replace(yolo, use_gpu=not yolo.use_gpu, autoload=not yolo.autoload).persist(manager)
    assert len(saves) == 2

    # Read back by another manager last: its start publishes its own baseline.
    reloaded = SettingsManager(settings_file=manager.settings_path)
    page_after = CVSettingsViewModel.load(reloaded)
    assert (page_after.ocr_language, page_after.save_ocr_images) == ("eng+rus", not page.save_ocr_images)
    assert YoloSettingsViewModel.load(reloaded).use_gpu is (not yolo.use_gpu)

    class Declining:
        def get_setting(self, key, default=None, expected_type=None):
            return default

        def set_setting(self, key, value):
            return False

    import pytest

    with pytest.raises(RuntimeError):
        edited.persist(Declining())


def test_nested_change_of_authorship_before_the_first_publication_keeps_each_key_with_its_actor(tmp_path):
    """A user action defers its key; an agent write inside it must not take that key over."""
    from settings_modules.change_history import get_settings_history, settings_change

    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    user_key, agent_key = "ide.send_to_ide_enabled", "ai_agent.competencies.cv.enabled"
    user_value = not manager.get_setting(user_key, False, expected_type=bool)
    agent_value = not manager.get_setting(agent_key, True, expected_type=bool)
    with settings_change(actor="user", label="outer user edit"):
        with manager.one_commit() as outcome:
            assert manager.set_setting(user_key, user_value)
            # Deferred, yet already active for readers.
            assert manager.get_setting(user_key, expected_type=bool) is user_value
            with settings_change(actor="agent", label="inner agent edit"):
                assert manager.set_setting(agent_key, agent_value)
            assert manager.get_setting(user_key, expected_type=bool) is user_value
    assert outcome.saved is True
    groups = {row["label"]: row for row in get_settings_history(manager).list_changes()
              if row["label"] in ("outer user edit", "inner agent edit")}
    assert groups["outer user edit"]["actor"] == "user"
    assert [item["key"] for item in groups["outer user edit"]["changes"]] == [user_key]
    assert groups["inner agent edit"]["actor"] == "agent"
    assert [item["key"] for item in groups["inner agent edit"]["changes"]] == [agent_key]
    reread = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    assert reread.get_setting(user_key, expected_type=bool) is user_value
    assert reread.get_setting(agent_key, expected_type=bool) is agent_value


@pytest.mark.parametrize("entry", ["apply_settings_patch", "update_settings", "save_settings"])
def test_foreign_publication_inside_a_scope_does_not_take_over_its_pending_keys(tmp_path, entry):
    """Every durable path that merges the session state publishes the scope's keys first."""
    from settings_core.stores import set_nested
    from settings_modules.change_history import get_settings_history, settings_change

    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    user_key, agent_key = "ide.send_to_ide_enabled", "ai_agent.competencies.cv.enabled"
    user_value = not manager.get_setting(user_key, False, expected_type=bool)
    agent_before = manager.get_setting(agent_key, True, expected_type=bool)
    agent_value = not agent_before
    with settings_change(actor="user", label="outer user edit"):
        with manager.one_commit() as outcome:
            assert manager.set_setting(user_key, user_value)
            with settings_change(actor="agent", label="inner agent edit"):
                if entry == "apply_settings_patch":
                    assert manager.apply_settings_patch({agent_key: agent_value}, {agent_key: agent_before})
                elif entry == "update_settings":
                    patch = {}
                    set_nested(patch, agent_key, agent_value)
                    assert manager.update_settings(patch)
                else:
                    tree = clone_settings_value(manager.settings)
                    set_nested(tree, agent_key, agent_value)
                    assert manager.save_settings(tree)
            # The scope's value stayed active the whole time.
            assert manager.get_setting(user_key, expected_type=bool) is user_value
    assert outcome.saved is True
    groups = {row["label"]: row for row in get_settings_history(manager).list_changes()
              if row["label"] in ("outer user edit", "inner agent edit")}
    assert groups["outer user edit"]["actor"] == "user"
    assert [item["key"] for item in groups["outer user edit"]["changes"]] == [user_key]
    assert groups["inner agent edit"]["actor"] == "agent"
    assert [item["key"] for item in groups["inner agent edit"]["changes"]] == [agent_key]
    assert groups["outer user edit"]["id"] != groups["inner agent edit"]["id"]
    reread = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    assert reread.get_setting(user_key, expected_type=bool) is user_value
    assert reread.get_setting(agent_key, expected_type=bool) is agent_value


def test_rejected_draft_inside_a_scope_keeps_the_scope_record_and_activates_nothing(tmp_path):
    from settings_modules.change_history import get_settings_history, settings_change
    from settings_modules.settings_patch import SettingsPatchConflictError

    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    user_key, agent_key = "ide.send_to_ide_enabled", "ai_agent.competencies.cv.enabled"
    user_value = not manager.get_setting(user_key, False, expected_type=bool)
    agent_before = manager.get_setting(agent_key, True, expected_type=bool)
    with settings_change(actor="user", label="outer user edit"):
        with manager.one_commit() as outcome:
            assert manager.set_setting(user_key, user_value)
            with settings_change(actor="agent", label="inner agent edit"):
                # The draft expects a value the setting does not have: a conflict.
                with pytest.raises(SettingsPatchConflictError):
                    manager.apply_settings_patch({agent_key: not agent_before},
                                                 {agent_key: not agent_before})
    assert outcome.saved is True
    assert manager.get_setting(agent_key, expected_type=bool) is agent_before
    labels = [row["label"] for row in get_settings_history(manager).list_changes()]
    assert "inner agent edit" not in labels
    user_rows = [row for row in get_settings_history(manager).list_changes() if row["label"] == "outer user edit"]
    assert [item["key"] for item in user_rows[0]["changes"]] == [user_key]


def _fail_commits(manager, monkeypatch, failing_calls):
    """Make the listed durable commits of ``manager`` fail once each (1-based)."""
    original = manager._commit_settings
    calls = []

    def commit(*args, **kwargs):
        calls.append(len(calls) + 1)
        if len(calls) in failing_calls:
            raise OSError("transient settings publication failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(manager, "_commit_settings", commit)
    return calls


def _groups(manager, *labels):
    from settings_modules.change_history import get_settings_history

    return {row["label"]: row for row in get_settings_history(manager).list_changes()
            if row["label"] in labels}


@pytest.mark.parametrize(
    "entry", ["set_setting", "apply_settings_patch", "update_settings", "save_settings"])
def test_a_failed_scope_publication_keeps_its_keys_through_a_successful_foreign_write(
        tmp_path, monkeypatch, entry):
    """Failure, then success: the scope's key is neither lost nor recorded under the agent."""
    from settings_core.stores import set_nested
    from settings_modules.change_history import settings_change

    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    user_key, agent_key = "ide.send_to_ide_enabled", "ai_agent.competencies.cv.enabled"
    user_value = not manager.get_setting(user_key, False, expected_type=bool)
    agent_before = manager.get_setting(agent_key, True, expected_type=bool)
    agent_value = not agent_before
    reported = []
    monkeypatch.setattr(
        "settings_modules.settings_manager.report_settings_persistence_failure",
        lambda **details: reported.append(details["key"]),
    )
    calls = _fail_commits(manager, monkeypatch, failing_calls={1})
    with settings_change(actor="user", label="outer user edit"):
        with manager.one_commit() as outcome:
            assert manager.set_setting(user_key, user_value)
            with settings_change(actor="agent", label="inner agent edit"):
                # The scope's forced publication fails; the agent's own succeeds.
                if entry == "set_setting":
                    assert manager.set_setting(agent_key, agent_value)
                elif entry == "apply_settings_patch":
                    assert manager.apply_settings_patch({agent_key: agent_value}, {agent_key: agent_before})
                elif entry == "update_settings":
                    patch = {}
                    set_nested(patch, agent_key, agent_value)
                    assert manager.update_settings(patch)
                else:
                    tree = clone_settings_value(manager.settings)
                    set_nested(tree, agent_key, agent_value)
                    assert manager.save_settings(tree)
            # Still active and still the scope's own, unsaved change.
            assert manager.get_setting(user_key, expected_type=bool) is user_value
            assert manager.get_setting(agent_key, expected_type=bool) is agent_value
            assert manager.is_dirty()
            saved_now = SettingsManager(settings_file=str(tmp_path / "settings.json"))
            assert saved_now.get_setting(agent_key, expected_type=bool) is agent_value
            assert saved_now.get_setting(user_key, expected_type=bool) is (not user_value)
    # The scope's end retried its key and reports that final publication.
    assert outcome.saved is True
    assert reported == []
    if entry != "apply_settings_patch":  # the draft commits through the store directly
        assert len(calls) == 3
    groups = _groups(manager, "outer user edit", "inner agent edit")
    assert groups["outer user edit"]["actor"] == "user"
    assert [item["key"] for item in groups["outer user edit"]["changes"]] == [user_key]
    assert groups["inner agent edit"]["actor"] == "agent"
    assert [item["key"] for item in groups["inner agent edit"]["changes"]] == [agent_key]
    assert not manager.is_dirty()
    reread = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    assert reread.get_setting(user_key, expected_type=bool) is user_value
    assert reread.get_setting(agent_key, expected_type=bool) is agent_value


def test_a_failed_write_keeps_its_actor_until_a_later_write_publishes_it(tmp_path, monkeypatch):
    """A value whose save failed is retried under its own actor, never inside another record."""
    from settings_modules.change_history import settings_change

    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    user_key, agent_key = "ide.send_to_ide_enabled", "ai_agent.competencies.cv.enabled"
    user_value = not manager.get_setting(user_key, False, expected_type=bool)
    agent_value = not manager.get_setting(agent_key, True, expected_type=bool)
    reported = []
    monkeypatch.setattr(
        "settings_modules.settings_manager.report_settings_persistence_failure",
        lambda **details: reported.append(details["key"]),
    )
    # 1: the agent's save; 2: its retry before the first user save. Both fail.
    calls = _fail_commits(manager, monkeypatch, failing_calls={1, 2})
    with settings_change(actor="agent", label="agent edit"):
        assert manager.set_setting(agent_key, agent_value) is False
    assert reported == [f"settings.save.{agent_key}"]
    assert manager.get_setting(agent_key, expected_type=bool) is agent_value  # session only

    with settings_change(actor="user", label="first user edit"):
        assert manager.set_setting(user_key, user_value) is True
    assert _groups(manager, "agent edit").get("agent edit") is None
    first_user = _groups(manager, "first user edit")["first user edit"]
    assert [item["key"] for item in first_user["changes"]] == [user_key]
    assert manager.get_setting(agent_key, expected_type=bool) is agent_value
    assert manager.is_dirty()

    with settings_change(actor="user", label="second user edit"):
        assert manager.set_setting(user_key, not user_value) is True
    assert len(calls) == 5
    groups = _groups(manager, "agent edit", "second user edit")
    assert groups["agent edit"]["actor"] == "agent"
    assert [item["key"] for item in groups["agent edit"]["changes"]] == [agent_key]
    assert [item["key"] for item in groups["second user edit"]["changes"]] == [user_key]
    assert reported == [f"settings.save.{agent_key}"]  # the retry is not a new failure
    assert not manager.is_dirty()
    reread = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    assert reread.get_setting(agent_key, expected_type=bool) is agent_value
    assert reread.get_setting(user_key, expected_type=bool) is (not user_value)


def test_a_failed_reset_is_retried_as_the_reset_not_as_the_next_author(tmp_path, monkeypatch):
    from settings_modules.change_history import settings_change

    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    user_key, agent_key = "ide.send_to_ide_enabled", "ai_agent.competencies.cv.enabled"
    default_user = manager.get_setting(user_key, False, expected_type=bool)
    agent_value = not manager.get_setting(agent_key, True, expected_type=bool)
    assert manager.set_setting(user_key, not default_user)
    store = manager._settings_service.store
    original_reset = store.reset

    def failing_reset(*args, **kwargs):
        store.reset = original_reset
        raise OSError("transient reset failure")

    store.reset = failing_reset
    monkeypatch.setattr("settings_modules.settings_manager.report_settings_persistence_failure",
                        lambda **details: None)
    assert manager.reset_to_defaults() is False
    assert manager.get_setting(user_key, expected_type=bool) is default_user  # active, unsaved

    with settings_change(actor="agent", label="agent after reset"):
        assert manager.set_setting(agent_key, agent_value)
    groups = _groups(manager, "agent after reset", "Explicit settings reset")
    assert [item["key"] for item in groups["agent after reset"]["changes"]] == [agent_key]
    assert groups["Explicit settings reset"]["actor"] == "user"
    assert user_key in [item["key"] for item in groups["Explicit settings reset"]["changes"]]
    assert agent_key not in [item["key"] for item in groups["Explicit settings reset"]["changes"]]
    reread = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    assert reread.get_setting(user_key, expected_type=bool) is default_user
    assert reread.get_setting(agent_key, expected_type=bool) is agent_value
