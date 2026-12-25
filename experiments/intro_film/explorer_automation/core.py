"""Bounded Explorer workflow. No directory enumeration or native actuation."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
import ntpath
from pathlib import Path
import time

from automation_runtime.windows_ui import UiTreeNode, UiTreeResult


class ExplorerBlocked(RuntimeError):
    """The workflow cannot prove its next action or complete its receipt."""


COPY_PATH_LABELS = ("Copy as path", "Копировать как путь", "复制为路径", "复制文件地址")
ADDRESS_PREFIXES = ("Address: ", "Адрес: ", "地址: ", "地址：")


def normalize_folder(value: str) -> str:
    if not isinstance(value, str) or not value or any(ord(ch) < 32 or ch in '<>"|*?' for ch in value):
        raise ValueError("Folder must be an absolute Windows path")
    normalized = ntpath.normpath(value)
    drive, tail = ntpath.splitdrive(normalized)
    if (not drive or not (tail.startswith("\\") or drive.startswith("\\\\") and not tail)
            or normalized.startswith("\\\\?\\") or ":" in tail):
        raise ValueError("Folder must be a drive or UNC path, without a device prefix")
    return normalized


def normalize_extension(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Extension must be a string")
    value = value if value.startswith(".") else "." + value
    if len(value) < 2 or any(ord(ch) < 32 or ch in '\\/:*?"<>| ' for ch in value) or value.count(".") != 1:
        raise ValueError("Use one file extension, for example .png")
    return value.casefold()


def clipboard_path(text: str, folder: str, *, label: str = "") -> str:
    """Validate a single Copy-as-path response without inspecting a directory."""
    if not isinstance(text, str):
        raise ExplorerBlocked("clipboard_not_text")
    rows = text.strip().splitlines()
    if len(rows) != 1:
        raise ExplorerBlocked("clipboard_requires_one_path")
    value = rows[0]
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    try:
        path = normalize_folder(value)
    except ValueError as exc:
        raise ExplorerBlocked("clipboard_invalid_path") from exc
    if ntpath.normcase(ntpath.dirname(path)) != ntpath.normcase(folder):
        raise ExplorerBlocked("clipboard_path_outside_current_folder")
    if label:
        basename = ntpath.basename(path)
        if label.casefold() not in (basename.casefold(), ntpath.splitext(basename)[0].casefold()):
            raise ExplorerBlocked("clipboard_path_does_not_match_selected_item")
    return path


def node_key(node: UiTreeNode) -> tuple[str, str, str, str]:
    return (node.control_type, node.automation_id, node.name, node.class_name)


def descendant(node: UiTreeNode, parent: UiTreeNode) -> bool:
    return len(node.path) > len(parent.path) and node.path[:len(parent.path)] == parent.path


def center(node: UiTreeNode) -> tuple[int, int]:
    if (node.labels_truncated or not node.is_enabled or node.is_offscreen or node.bounds is None):
        raise ExplorerBlocked("target_metadata_not_ready")
    x, y, width, height = node.bounds
    point = math.floor(x + width / 2), math.floor(y + height / 2)
    if not (x <= point[0] < x + width and y <= point[1] < y + height):
        raise ExplorerBlocked("target_has_no_physical_pixel_center")
    return point


@dataclass(frozen=True)
class OwnedWindow:
    hwnd: int
    process_id: int
    thread_id: int


@dataclass(frozen=True)
class DiscoveryOptions:
    folder: str
    extension: str
    max_scrolls: int = 200
    timeout: float = 300.0
    settle_timeout: float = 20.0
    expected_count: int | None = None
    copy_path_labels: tuple[str, ...] = COPY_PATH_LABELS
    metadata_timeout: float = 8.0

    def __post_init__(self):
        object.__setattr__(self, "folder", normalize_folder(self.folder))
        object.__setattr__(self, "extension", normalize_extension(self.extension))
        if type(self.max_scrolls) is not int or not 1 <= self.max_scrolls <= 2000:
            raise ValueError("max_scrolls must be in [1, 2000]")
        if (type(self.timeout) not in (int, float) or not math.isfinite(self.timeout) or not 0 < self.timeout <= 3600
                or type(self.settle_timeout) not in (int, float) or not math.isfinite(self.settle_timeout)
                or not 0 < self.settle_timeout <= 60
                or type(self.metadata_timeout) not in (int, float) or not math.isfinite(self.metadata_timeout)
                or not 0 < self.metadata_timeout <= 30
                or self.settle_timeout < 2 * self.metadata_timeout + .1):
            raise ValueError("Invalid timeout")
        if self.expected_count is not None and (type(self.expected_count) is not int or self.expected_count < 0):
            raise ValueError("Invalid expected_count")
        if not self.copy_path_labels or any(not isinstance(label, str) or not label.strip() for label in self.copy_path_labels):
            raise ValueError("An exact Copy-as-path menu label is required")


class ExplorerDiscovery:
    """Ports: observe()->tree, desktop guard/clipboard, backend-neutral actuator.

    Every physical operation resolves a fresh tree and checks the same owned
    HWND/PID plus current foreground and native hit testing. Tests inject ports;
    only the CLI connects these ports to Windows and the selected Screph input.
    """

    def __init__(self, options, owned, *, observe, desktop, actuator, settings_guard=lambda: None,
                 clock=time.monotonic, sleep=time.sleep):
        self.options, self.owned = options, owned
        self.observe, self.desktop, self.actuator = observe, desktop, actuator
        self.settings_guard, self.clock, self.sleep = settings_guard, clock, sleep
        self.deadline = clock() + options.timeout
        self.actions, self.observations, self.discovered = [], [], []
        self.scrolls = 0
        self.scroll_end_evidence = {}

    def checkpoint(self):
        if self.clock() >= self.deadline:
            raise ExplorerBlocked("workflow_timeout")
        self.desktop.assert_owned(self.owned, foreground=True)
        self.settings_guard()

    def tree(self) -> UiTreeResult:
        self.checkpoint()
        tree = self.observe()
        self.checkpoint()
        if not isinstance(tree, UiTreeResult) or not tree.complete:
            raise ExplorerBlocked(f"tree_not_complete:{getattr(tree, 'status', 'invalid')}")
        if tree.window is None or (tree.window.native_window_handle, tree.window.process_id) != (self.owned.hwnd, self.owned.process_id):
            raise ExplorerBlocked("tree_window_identity_changed")
        # Address metadata, never ValuePattern/TextPattern, proves the current
        # folder. A localized or provider-specific unreadable address blocks.
        addresses = []
        for node in tree.nodes:
            if node.control_type not in {"ControlType.ToolBar", "ControlType.ComboBox", "ControlType.Edit"} or node.labels_truncated:
                continue
            for prefix in ADDRESS_PREFIXES:
                if node.name.startswith(prefix):
                    try:
                        addresses.append(normalize_folder(node.name[len(prefix):]))
                    except ValueError:
                        pass
        if not addresses or any(ntpath.normcase(address) != ntpath.normcase(self.options.folder) for address in addresses):
            raise ExplorerBlocked("current_folder_not_confirmed_by_address_metadata")
        if len(self.observations) >= 10000:
            raise ExplorerBlocked("receipt_observation_limit")
        metadata = json.dumps([asdict(node) for node in tree.nodes], sort_keys=True, ensure_ascii=False).encode("utf-8")
        self.observations.append({"sequence": len(self.observations) + 1, "monotonic": self.clock(),
                                  "window": asdict(tree.window), "tree_status": tree.status,
                                  "node_count": len(tree.nodes), "tree_sha256": hashlib.sha256(metadata).hexdigest(),
                                  "address_metadata": addresses})
        return tree

    def page(self, tree=None):
        tree = tree or self.tree()
        panes = [node for node in tree.nodes if node.control_type == "ControlType.List"
                 and (node.automation_id == "ItemsView" or node.class_name in {"UIItemsView", "SysListView32"})]
        if len(panes) != 1:
            raise ExplorerBlocked("file_pane_missing_or_ambiguous")
        pane = panes[0]
        center(pane)
        items = [node for node in tree.nodes if node.control_type == "ControlType.ListItem" and descendant(node, pane)]
        keys = [node_key(node) for node in items]
        if len(keys) != len(set(keys)):
            raise ExplorerBlocked("file_item_metadata_ambiguous")
        visible = []
        px, py, pw, ph = pane.bounds
        for node in items:
            if node.is_offscreen or node.bounds is None:
                continue
            x, y = center(node)
            if px <= x < px + pw and py <= y < py + ph:
                if not node.name:
                    raise ExplorerBlocked("file_item_name_unavailable")
                visible.append(node)
        if items and not visible:
            raise ExplorerBlocked("file_items_not_visible")
        return pane, tuple(sorted(visible, key=lambda node: (node.bounds[1], node.bounds[0], node.name)))

    @staticmethod
    def signature(items):
        return tuple((node_key(node), node.bounds) for node in items)

    def _resolve(self, key, *, menu=False, selection_key=None):
        tree = self.tree()
        if selection_key is not None:
            pane, items = self.page(tree)
            selected = [node for node in tree.nodes if node.control_type == "ControlType.ListItem"
                        and descendant(node, pane) and node.is_selected is True]
            if len(selected) != 1 or node_key(selected[0]) != selection_key:
                raise ExplorerBlocked("selection_changed_before_context_action")
        if menu:
            candidates = [node for node in tree.nodes if node_key(node) == key and node.control_type == "ControlType.MenuItem"]
        else:
            pane, items = self.page(tree)
            candidates = [node for node in (pane, *items) if node_key(node) == key]
        if len(candidates) != 1:
            raise ExplorerBlocked("fresh_target_missing_or_ambiguous")
        return candidates[0]

    def input(self, action, key, *, menu=False, selection_key=None, **kwargs):
        node = self._resolve(key, menu=menu, selection_key=selection_key)
        point = center(node)
        self.checkpoint()
        self.desktop.assert_point(self.owned, point)
        if len(self.actions) >= 5000:
            raise ExplorerBlocked("receipt_action_limit")
        event = {"sequence": len(self.actions) + 1, "observation_sequence": len(self.observations),
                 "action": action, "target": asdict(node), "point": point, "arguments": kwargs}
        self.actions.append(event)
        if action == "click":
            self.actuator.click_in_area((*point, 1, 1), pause_before=0, pause_after=0, **kwargs)
        elif action == "move":
            self.actuator.move_to(*point)
        elif action == "scroll":
            self.actuator.scroll(1, x=point[0], y=point[1], pause_after=0, **kwargs)
        else:
            raise ValueError("Unsupported input action")
        event["dispatched"] = True
        self.checkpoint()

    def stable_page(self):
        deadline = min(self.deadline, self.clock() + self.options.settle_timeout)
        last = None
        while self.clock() < deadline:
            pane, items = self.page()
            signature = self.signature(items)
            if signature == last:
                return pane, items
            last = signature
            self.sleep(.1)
        raise ExplorerBlocked("viewport_did_not_settle")

    def scroll(self, direction):
        self.scrolls += 1
        if self.scrolls > self.options.max_scrolls:
            raise ExplorerBlocked("scroll_limit")
        pane, _ = self.page()
        self.input("scroll", node_key(pane), direction=direction)
        return self.stable_page()

    def boundary(self, direction, *, tree=None):
        tree = tree or self.tree()
        pane, _ = self.page(tree)
        owners = [node for node in tree.nodes if node.index == pane.index or
                  node.control_type == "ControlType.Pane" and descendant(pane, node)]
        owners.sort(key=lambda node: len(node.path), reverse=True)
        owner = next((node for node in owners if node.vertically_scrollable is not None), None)
        if owner is None or owner.vertical_scroll_percent is None:
            raise ExplorerBlocked("file_pane_vertical_scroll_metadata_unavailable")
        if owner.horizontally_scrollable is not False:
            raise ExplorerBlocked("horizontal_scroll_uncovered_or_metadata_unavailable")
        percent = owner.vertical_scroll_percent
        at_end = owner.vertically_scrollable is False or percent == (0 if direction == "up" else 100)
        if at_end:
            self.scroll_end_evidence["top" if direction == "up" else "bottom"] = {
                "observation_sequence": len(self.observations), "owner": asdict(owner)}
        return at_end, percent

    def _wait(self, callback, reason):
        deadline = min(self.deadline, self.clock() + self.options.settle_timeout)
        while self.clock() < deadline:
            self.checkpoint()
            result = callback()
            if result is not None:
                return result
            self.sleep(.1)
        raise ExplorerBlocked(reason)

    def copy_item(self, key):
        self.input("move", key)
        self.input("click", key, button="left")

        def selected():
            tree = self.tree()
            pane, items = self.page(tree)
            all_selected = [node for node in tree.nodes if node.control_type == "ControlType.ListItem"
                            and descendant(node, pane) and node.is_selected is True]
            visible = [node for node in items if node_key(node) == key and node.is_selected is True]
            return visible[0] if len(visible) == len(all_selected) == 1 else None

        item = self._wait(selected, "single_selection_not_confirmed")
        self.input("click", key, selection_key=key, button="right")

        def copy_menu():
            tree = self.tree()
            candidates = [node for node in tree.nodes if node.control_type == "ControlType.MenuItem"
                          and node.name.replace("&", "").split("\t")[0].strip() in self.options.copy_path_labels
                          and not node.is_offscreen]
            if len(candidates) > 1:
                raise ExplorerBlocked("copy_path_menu_ambiguous")
            return candidates[0] if candidates else None

        menu = self._wait(copy_menu, "copy_path_menu_not_in_owned_tree")
        sequence = self.desktop.clipboard_sequence()
        self.input("click", node_key(menu), menu=True, selection_key=key, button="left")

        def copied():
            if self.desktop.clipboard_sequence() == sequence:
                return None
            return clipboard_path(self.desktop.read_clipboard_text(), self.options.folder, label=item.name)

        path = self._wait(copied, "clipboard_did_not_change")
        if len(self.discovered) >= 500:
            raise ExplorerBlocked("discovered_item_limit")
        self.discovered.append({"item_key": key, "path": path, "action_sequence": len(self.actions),
                                "clipboard_sequence_before": sequence,
                                "clipboard_sequence_after": self.desktop.clipboard_sequence()})
        return path

    def discover(self) -> list[str]:
        pane, items = self.stable_page()
        stalled = 0
        while True:
            at_top, previous_percent = self.boundary("up")
            if at_top:
                break
            pane, items = self.scroll("up")
            at_top, percent = self.boundary("up")
            if percent > previous_percent:
                raise ExplorerBlocked("vertical_scroll_moved_wrong_direction")
            stalled = stalled + 1 if percent == previous_percent and not at_top else 0
            if stalled >= 2:
                raise ExplorerBlocked("wheel_did_not_reach_confirmed_scroll_boundary")
        visited, paths, stalled = set(), [], 0
        while True:
            before = self.signature(items)
            for item in items:
                key = node_key(item)
                if key in visited:
                    continue
                path = self.copy_item(key)
                if ntpath.normcase(path) in {ntpath.normcase(row["path"]) for row in self.discovered[:-1]}:
                    raise ExplorerBlocked("duplicate_discovered_path")
                visited.add(key)
                if ntpath.splitext(path)[1].casefold() == self.options.extension:
                    paths.append(path)
            at_bottom, previous_percent = self.boundary("down")
            if at_bottom:
                final_tree = self.tree()
                if not self.boundary("down", tree=final_tree)[0]:
                    raise ExplorerBlocked("scroll_endpoint_changed_during_final_check")
                final_pane, _ = self.page(final_tree)
                remaining = [node for node in final_tree.nodes if node.control_type == "ControlType.ListItem"
                             and descendant(node, final_pane) and node_key(node) not in visited]
                if remaining:
                    raise ExplorerBlocked("unvisited_materialized_items_at_scroll_end")
                break
            pane, new_items = self.scroll("down")
            after = self.signature(new_items)
            if after != before and items and new_items and not ({node_key(node) for node in items} & {node_key(node) for node in new_items}):
                raise ExplorerBlocked("virtualized_pages_have_no_overlap")
            at_bottom, percent = self.boundary("down")
            if percent < previous_percent:
                raise ExplorerBlocked("vertical_scroll_moved_wrong_direction")
            stalled = stalled + 1 if percent == previous_percent and not at_bottom else 0
            if stalled >= 2:
                raise ExplorerBlocked("wheel_did_not_reach_confirmed_scroll_boundary")
            items = new_items
        if self.options.expected_count is not None and len(paths) != self.options.expected_count:
            raise ExplorerBlocked(f"expected_count_mismatch:{len(paths)}")
        return sorted(paths, key=lambda path: (ntpath.basename(path).casefold(), ntpath.basename(path)))


def validated_hashes(paths: list[str], options: DiscoveryOptions) -> list[str]:
    """After UI discovery only: validate each named regular file and hash it."""
    if paths != sorted(paths, key=lambda path: (ntpath.basename(path).casefold(), ntpath.basename(path))):
        raise ExplorerBlocked("receipt_order_invalid")
    if len({ntpath.normcase(path) for path in paths}) != len(paths):
        raise ExplorerBlocked("receipt_duplicate_path")
    if options.expected_count is not None and len(paths) != options.expected_count:
        raise ExplorerBlocked("receipt_count_invalid")
    folder = Path(options.folder).resolve(strict=True)
    digests = []
    for value in paths:
        path = clipboard_path(value, options.folder)
        if ntpath.splitext(path)[1].casefold() != options.extension:
            raise ExplorerBlocked("receipt_extension_invalid")
        resolved = Path(path).resolve(strict=True)
        if resolved.parent != folder or not resolved.is_file():
            raise ExplorerBlocked("receipt_file_not_direct_regular_child")
        digest = hashlib.sha256()
        with resolved.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        digests.append(digest.hexdigest())
    return digests
