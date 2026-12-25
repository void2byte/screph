"""Pure injected workflow tests. These are not evidence of a live Windows run."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import ntpath

import pytest

from automation_runtime.windows_ui import UiTreeNode, UiTreeResult, UiWindowInfo
from experiments.intro_film import explorer_paths
from experiments.intro_film.explorer_automation.core import (
    DiscoveryOptions, ExplorerBlocked, ExplorerDiscovery, OwnedWindow,
    clipboard_path, normalize_extension, normalize_folder, validated_hashes,
)


FOLDER = r"C:\film\parts"


def node(index, parent, path, kind, name, aid="", bounds=(50, 50, 500, 350), **state):
    return UiTreeNode(index, parent, path, kind, aid, name, state.pop("class_name", ""),
                      bounds, True, False, state.pop("selected", None), state.pop("truncated", False))


class Fixture:
    def __init__(self, filenames=("parts01.png", "parts02.png", "parts03.png"), *, page_size=2, step=1):
        self.filenames, self.page_size, self.step = filenames, page_size, step
        self.offset = 0
        self.focus = True
        self.selected = None
        self.menu = False
        self.clipboard = "stale"
        self.sequence = 1
        self.events = []
        self.now = 0
        self.owned = OwnedWindow(42, 10, 100)
        self.hide_extensions = False
        self.fail_status = None
        self.fail_point = False
        self.extra_item = None

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def assert_owned(self, owned, *, foreground):
        assert owned == self.owned
        if foreground and not self.focus:
            raise ExplorerBlocked("foreground_changed")

    def assert_point(self, owned, point):
        self.assert_owned(owned, foreground=True)
        if self.fail_point:
            raise ExplorerBlocked("target_point_occluded_or_foreign")

    def clipboard_sequence(self):
        return self.sequence

    def read_clipboard_text(self):
        return self.clipboard

    def observe(self):
        if self.fail_status:
            return UiTreeResult(self.fail_status)
        nodes = [node(0, None, (), "ControlType.Window", "parts"),
                 node(1, 0, (0,), "ControlType.ToolBar", "Address: " + FOLDER),
                 node(2, 0, (1,), "ControlType.List", "Items View", "ItemsView")]
        maximum = max(0, len(self.filenames) - self.page_size)
        nodes[2] = replace(nodes[2], vertically_scrollable=bool(maximum),
                           horizontally_scrollable=False,
                           vertical_scroll_percent=100 * self.offset / maximum if maximum else -1)
        for offset, filename in enumerate(self.filenames[self.offset:self.offset + self.page_size]):
            index = self.offset + offset
            name = ntpath.splitext(filename)[0] if self.hide_extensions else filename
            nodes.append(node(len(nodes), 2, (1, offset), "ControlType.ListItem", name, f"file-{index}",
                              (80, 90 + offset * 70, 200, 50), selected=self.selected == index))
        if self.extra_item:
            index = len(nodes)
            nodes.append(replace(nodes[-1], index=index, path=(1, index), **self.extra_item))
        if self.menu:
            parent = len(nodes)
            nodes.append(node(parent, 0, (2,), "ControlType.Menu", "Context menu"))
            nodes.append(node(len(nodes), parent, (2, 0), "ControlType.MenuItem", "Copy as path", "copy-path", (400, 110, 120, 30)))
        return UiTreeResult("complete", UiWindowInfo(10, 42), tuple(nodes))

    def move_to(self, x, y):
        self.events.append(("move", (x, y)))

    def click_in_area(self, area, *, button, **kwargs):
        x, y = area[:2]
        self.events.append(("click", button, (x, y)))
        if self.menu and x >= 400:
            self.menu = False
            self.clipboard = '"' + ntpath.join(FOLDER, self.filenames[self.selected]) + '"'
            self.sequence += 1
        else:
            offset = (y - 90) // 70
            self.selected = self.offset + offset
            self.menu = button == "right"

    def scroll(self, amount, *, direction, **kwargs):
        assert amount == 1
        self.events.append(("scroll", direction))
        self.offset = max(0, min(max(0, len(self.filenames) - self.page_size),
                                 self.offset + (self.step if direction == "down" else -self.step)))

    def workflow(self, **options):
        return ExplorerDiscovery(DiscoveryOptions(FOLDER, ".png", **options), self.owned,
                                 observe=self.observe, desktop=self, actuator=self,
                                 clock=self.clock, sleep=self.sleep)


def test_virtualized_visible_pages_are_scrolled_and_paths_are_discovered_from_clipboard():
    fixture = Fixture(("parts03.png", "notes.txt", "parts01.png", "parts02.PNG"))
    workflow = fixture.workflow(expected_count=3)
    assert workflow.discover() == [ntpath.join(FOLDER, name) for name in ("parts01.png", "parts02.PNG", "parts03.png")]
    assert len(workflow.discovered) == 4
    assert [event for event in fixture.events if event[0] == "scroll"] == [("scroll", "down")] * 2
    assert workflow.scroll_end_evidence["top"]["owner"]["vertical_scroll_percent"] == 0
    assert workflow.scroll_end_evidence["bottom"]["owner"]["vertical_scroll_percent"] == 100
    assert all(event["dispatched"] and event["observation_sequence"] > 0 for event in workflow.actions)
    assert all(observation["tree_status"] == "complete" and len(observation["tree_sha256"]) == 64
               for observation in workflow.observations)


def test_hidden_extensions_filter_only_after_physical_copy_path():
    fixture = Fixture(("parts01.png", "other.txt"))
    fixture.hide_extensions = True
    workflow = fixture.workflow(expected_count=1)
    assert workflow.discover() == [ntpath.join(FOLDER, "parts01.png")]
    assert len(workflow.discovered) == 2


def test_initial_scroll_position_is_returned_to_top_before_discovery():
    fixture = Fixture()
    fixture.offset = 1
    workflow = fixture.workflow()
    assert len(workflow.discover()) == 3
    assert fixture.events[0] == ("scroll", "up")


def test_virtualized_pages_without_overlap_fail_instead_of_claiming_full_list():
    fixture = Fixture(("a.png", "b.png", "c.png", "d.png"), step=2)
    with pytest.raises(ExplorerBlocked, match="virtualized_pages_have_no_overlap"):
        fixture.workflow().discover()


@pytest.mark.parametrize("status", ["ambiguous", "incomplete", "unavailable", "timeout"])
def test_unproved_tree_denies_all_input(status):
    fixture = Fixture()
    fixture.fail_status = status
    with pytest.raises(ExplorerBlocked, match="tree_not_complete"):
        fixture.workflow().discover()
    assert fixture.events == []


@pytest.mark.parametrize("failure", ["focus", "point"])
def test_changed_focus_or_occluded_native_hit_test_denies_input(failure):
    fixture = Fixture()
    if failure == "focus":
        fixture.focus = False
    else:
        fixture.fail_point = True
    with pytest.raises(ExplorerBlocked, match="foreground_changed|target_point_occluded_or_foreign"):
        fixture.workflow().discover()
    assert fixture.events == []


def test_focus_change_after_dispatch_stops_before_next_input():
    fixture = Fixture()
    original_scroll = fixture.scroll

    def scroll(*args, **kwargs):
        original_scroll(*args, **kwargs)
        fixture.focus = False

    fixture.scroll = scroll
    with pytest.raises(ExplorerBlocked, match="foreground_changed"):
        fixture.workflow().discover()
    assert len(fixture.events) > 0 and fixture.events[-1] == ("scroll", "down")


def test_duplicate_metadata_and_offscreen_pane_never_pick_first_target():
    fixture = Fixture()
    fixture.extra_item = {"bounds": (80, 240, 200, 50)}
    with pytest.raises(ExplorerBlocked, match="file_item_metadata_ambiguous"):
        fixture.workflow().discover()
    assert fixture.events == []
    fixture = Fixture()
    workflow = fixture.workflow()
    original = fixture.observe

    def observe():
        tree = original()
        nodes = list(tree.nodes)
        nodes[2] = replace(nodes[2], is_offscreen=True)
        return replace(tree, nodes=tuple(nodes))

    workflow.observe = observe
    with pytest.raises(ExplorerBlocked, match="target_metadata_not_ready"):
        workflow.discover()
    assert fixture.events == []


def test_fresh_geometry_is_resolved_before_input():
    fixture = Fixture()
    workflow = fixture.workflow()
    key = ("ControlType.ListItem", "file-0", "parts01.png", "")
    original = fixture.observe

    def observe():
        tree = original()
        nodes = list(tree.nodes)
        nodes[3] = replace(nodes[3], bounds=(180, 190, 200, 50))
        return replace(tree, nodes=tuple(nodes))

    workflow.observe = observe
    workflow.input("move", key)
    assert fixture.events == [("move", (280, 215))]


def test_window_binding_and_folder_metadata_are_checked_again():
    fixture = Fixture()
    workflow = fixture.workflow()
    original = fixture.observe
    workflow.observe = lambda: replace(original(), window=UiWindowInfo(11, 42))
    with pytest.raises(ExplorerBlocked, match="tree_window_identity_changed"):
        workflow.discover()
    workflow.observe = lambda: replace(original(), nodes=tuple(
        replace(n, name="Address: C:\\other") if n.index == 1 else n for n in original().nodes))
    with pytest.raises(ExplorerBlocked, match="current_folder_not_confirmed"):
        workflow.discover()
    assert not fixture.events


def test_scroll_budget_and_expected_count_fail_without_success_receipt():
    fixture = Fixture(("a.png", "b.png", "c.png", "d.png"))
    with pytest.raises(ExplorerBlocked, match="scroll_limit"):
        fixture.workflow(max_scrolls=1).discover()
    fixture = Fixture()
    with pytest.raises(ExplorerBlocked, match="expected_count_mismatch"):
        fixture.workflow(expected_count=4).discover()


def test_selection_change_before_context_click_is_denied():
    fixture = Fixture()
    fixture.selected = 1
    workflow = fixture.workflow()
    key = ("ControlType.ListItem", "file-0", "parts01.png", "")
    with pytest.raises(ExplorerBlocked, match="selection_changed_before_context_action"):
        workflow.input("click", key, selection_key=key, button="right")
    assert fixture.events == []


def test_detached_context_menu_blocks_without_menu_coordinate_guessing():
    fixture = Fixture()
    workflow = fixture.workflow()
    original = fixture.observe
    workflow.observe = lambda: replace(original(), nodes=tuple(
        n for n in original().nodes if n.control_type not in {"ControlType.Menu", "ControlType.MenuItem"}))
    with pytest.raises(ExplorerBlocked, match="copy_path_menu_not_in_owned_tree"):
        workflow.discover()
    assert fixture.events[-1][0:2] == ("click", "right")


def test_changed_settings_guard_blocks_before_any_input():
    fixture = Fixture()
    workflow = fixture.workflow()

    def changed():
        raise ExplorerBlocked("input_settings_changed_during_run")

    workflow.settings_guard = changed
    with pytest.raises(ExplorerBlocked, match="input_settings_changed_during_run"):
        workflow.discover()
    assert fixture.events == []


def test_repeated_clipboard_path_is_rejected_instead_of_deduplicated_silently():
    fixture = Fixture(("same.png", "same.png"))
    with pytest.raises(ExplorerBlocked, match="duplicate_discovered_path"):
        fixture.workflow().discover()


def test_ignored_wheel_is_not_claimed_as_the_end_of_a_virtualized_list():
    fixture = Fixture()
    fixture.scroll = lambda *a, **kw: fixture.events.append(("scroll", kw["direction"]))
    workflow = fixture.workflow()
    with pytest.raises(ExplorerBlocked, match="wheel_did_not_reach_confirmed_scroll_boundary"):
        workflow.discover()
    assert "bottom" not in workflow.scroll_end_evidence


def test_unknown_scroll_provider_blocks_before_all_input():
    fixture = Fixture()
    workflow = fixture.workflow()
    original = fixture.observe
    workflow.observe = lambda: replace(original(), nodes=tuple(
        replace(n, vertically_scrollable=None, vertical_scroll_percent=None) if n.index == 2 else n
        for n in original().nodes))
    with pytest.raises(ExplorerBlocked, match="vertical_scroll_metadata_unavailable"):
        workflow.discover()
    assert not fixture.events


def test_horizontal_paging_is_explicitly_out_of_scope_and_denies_input():
    fixture = Fixture()
    workflow = fixture.workflow()
    original = fixture.observe
    workflow.observe = lambda: replace(original(), nodes=tuple(
        replace(n, horizontally_scrollable=True) if n.index == 2 else n for n in original().nodes))
    with pytest.raises(ExplorerBlocked, match="horizontal_scroll_uncovered"):
        workflow.discover()
    assert not fixture.events


def test_unvisited_materialized_offscreen_items_at_bottom_block_completeness():
    fixture = Fixture()
    workflow = fixture.workflow()
    original = fixture.observe

    def observe():
        tree = original()
        other = replace(node(len(tree.nodes), 2, (1, 50), "ControlType.ListItem", "unvisited.png", "missing"),
                        is_offscreen=True)
        return replace(tree, nodes=(*tree.nodes, other))

    workflow.observe = observe
    with pytest.raises(ExplorerBlocked, match="unvisited_materialized_items_at_scroll_end"):
        workflow.discover()


@pytest.mark.parametrize("value", [
    '"C:\\other\\a.png"', '"C:\\film\\parts\\sub\\a.png"',
    '"C:\\film\\parts\\a.png"\n"C:\\film\\parts\\b.png"',
    "relative.png", '"C:\\film\\parts\\a.png', "C:\\film\\parts\\..\\a.png",
])
def test_clipboard_paths_require_one_absolute_direct_child(value):
    with pytest.raises(ExplorerBlocked):
        clipboard_path(value, FOLDER)


def test_clipboard_path_must_match_selected_label():
    assert clipboard_path('"C:\\film\\parts\\a.png"', FOLDER, label="a") == FOLDER + "\\a.png"
    with pytest.raises(ExplorerBlocked, match="does_not_match_selected_item"):
        clipboard_path(FOLDER + "\\b.png", FOLDER, label="a.png")


@pytest.mark.parametrize("folder", ["relative", "C:parts", "C:\\a\nwrong", "C:\\a\x00wrong", "\\\\?\\C:\\parts"])
def test_invalid_folder_input(folder):
    with pytest.raises(ValueError):
        normalize_folder(folder)


@pytest.mark.parametrize("extension", ["", "*png", ".tar.gz", "../png", " png", "png\x00"])
def test_invalid_extension_input(extension):
    with pytest.raises(ValueError):
        normalize_extension(extension)


def test_hash_validation_reads_only_exact_discovered_files(tmp_path):
    if not ntpath.splitdrive(str(tmp_path))[0]:
        pytest.skip("Absolute Windows fixture path")
    first, second = tmp_path / "parts01.png", tmp_path / "parts02.png"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    options = DiscoveryOptions(str(tmp_path), "png", expected_count=2)
    paths = [str(first), str(second)]
    assert validated_hashes(paths, options) == [hashlib.sha256(b"first").hexdigest(), hashlib.sha256(b"second").hexdigest()]
    with pytest.raises(ExplorerBlocked, match="order_invalid"):
        validated_hashes(list(reversed(paths)), options)
    with pytest.raises(ExplorerBlocked, match="duplicate_path"):
        validated_hashes([str(first)] * 2, options)


def test_cli_dry_run_never_launches_or_acts(monkeypatch, capsys):
    monkeypatch.setattr(explorer_paths, "input_preflight", lambda: ({"ready": False, "backend": None}, None))
    monkeypatch.setattr(explorer_paths, "run", lambda *args: pytest.fail("Dry-run cannot launch Explorer"))
    assert explorer_paths.main(["--folder", FOLDER, "--extension", "png", "--dry-run"]) == 2
    assert '"live_input_dispatched": false' in capsys.readouterr().out


def test_cli_run_requires_explicit_authorization_before_any_preflight(monkeypatch):
    monkeypatch.setattr(explorer_paths, "input_preflight", lambda: pytest.fail("Authorization gate must run first"))
    with pytest.raises(SystemExit) as result:
        explorer_paths.main(["--folder", FOLDER, "--extension", "png", "--run"])
    assert result.value.code == 2
