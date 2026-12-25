"""Inspect the shared Sequence UI after the normal program-mode transaction."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from .program_mode_cv_inspection import reveal, show_capture_tab


COMMON_PROVIDERS = {
    "screph.opencv.motion_mog2.v1", "screph.opencv.tracker_mil.v1",
    "screph.opencv.tracker_csrt.v1", "screph.opencv.tracker_kcf.v1",
    "screph.opencv.motion_mog2_to_norfair.v1",
    "screph.opencv.motion_mog2_to_bytetrack.v1",
    "screph.opencv.motion_mog2_to_botsort.v1",
    "screph.opencv.optical_flow_farneback.v1", "screph.opencv.activity_event.v1",
    "screph.native.scene_difference.v1", "third_party.pyscenedetect.content.v1",
    "ultralytics.yolo_bytetrack.v1", "ultralytics.yolo_botsort.v1",
    "torchvision.raft_small.v1", "torchvision.raft_large.v1", "meta.sam2_worker.v1",
}
CAMERA_PROVIDERS = {
    "uav_sparse_stabilization_opencv", "uav_calibrated_monocular_visual_odometry_opencv",
}
RETAINED_PROVIDER = "uav_sparse_stabilization_opencv"


def _select_provider(workspace, provider_id):
    view = workspace.method_list
    item = next((view.item(i) for i in range(view.count())
                 if view.item(i).data(Qt.ItemDataRole.UserRole) == provider_id), None)
    if item is None:
        raise AssertionError("Sequence provider row absent: " + provider_id)
    reveal(view)
    view.scrollToItem(item)
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton,
                     pos=view.visualItemRect(item).center())


def inspect_sequence_mode(run, mode):
    workspace = run.selector.sequence_workspace
    first_observation = not hasattr(run, "inspection_sequence_provider")
    if first_observation:
        show_capture_tab(run, run.selector.sequence_workspace_tab_page)
        yield run.wait(lambda: workspace.isVisible() and workspace._snapshot is not None,
                       "Initial Sequence tab opened")
    # Inspect before opening the tab: opening or explicit Refresh must not be
    # required to finish subsequent transactions of the global mode switch.
    observed = {workspace.method_list.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(workspace.method_list.count())}
    expected = COMMON_PROVIDERS | (CAMERA_PROVIDERS if mode in {"general", "uav"} else {RETAINED_PROVIDER})
    run.check("Sequence catalog refreshed by mode transaction " + mode,
              sorted(expected), sorted(observed), matches=observed == expected)
    show_capture_tab(run, run.selector.sequence_workspace_tab_page)
    yield run.wait(workspace.isVisible, "Sequence tab visible in " + mode)
    profiles = {workspace.profile_box.itemData(i) for i in range(workspace.profile_box.count())}
    expected_profiles = {"sequences.general", "tracking.general_object_2d"}
    run.check("Sequence profiles remain common " + mode, sorted(expected_profiles), sorted(profiles),
              matches=profiles == expected_profiles)
    if first_observation:
        previous = workspace._snapshot.selected_provider_id
        run.defer(_select_provider, workspace, previous)
        _select_provider(workspace, RETAINED_PROVIDER)
        yield run.wait(lambda: workspace._snapshot.selected_provider_id == RETAINED_PROVIDER,
                       "Camera operation selected through the Sequence list")
        run.inspection_sequence_provider = RETAINED_PROVIDER
    selected = workspace._snapshot.selected_provider_id
    run.check("Sequence selected operation retained " + mode, RETAINED_PROVIDER, selected,
              matches=selected == RETAINED_PROVIDER)
    card = next(item for item in workspace._snapshot.methods if item.provider_id == RETAINED_PROVIDER)
    expected_available = mode in {"general", "uav"}
    run.check("Sequence selected operation mode availability " + mode, expected_available, card.available,
              matches=card.available == expected_available)
    if not expected_available:
        run.check("Sequence retained operation explains unavailability " + mode,
                  "reason and disabled Run", card.unavailable_reason,
                  matches=bool(card.unavailable_reason) and not workspace.run_button.isEnabled())
    reveal(workspace.method_list)
    yield run.settle()
    current_item = workspace.method_list.currentItem()
    visible_selection = current_item.data(Qt.ItemDataRole.UserRole) if current_item is not None else None
    run.check("Sequence visible selection matches its state " + mode, selected, visible_selection,
              matches=visible_selection == selected == workspace._snapshot.selected_provider_id)
    highlighted = [item.data(Qt.ItemDataRole.UserRole) for item in workspace.method_list.selectedItems()]
    run.check("Sequence highlighted row matches its state " + mode, [selected], highlighted,
              matches=highlighted == [selected])
    visit = str(len(run.final_evidence.get("sequence_surface_inspection", [])))
    screenshot = run.screenshot(mode + "-" + visit + "-sequence")
    run.final_evidence.setdefault("sequence_surface_inspection", []).append({
        "mode": mode, "providers": sorted(observed), "profiles": sorted(profiles),
        "selected_provider": selected, "selected_available": card.available,
        "selected_unavailable_reason": card.unavailable_reason,
        "run_enabled": workspace.run_button.isEnabled(), "screenshot": screenshot,
    })
