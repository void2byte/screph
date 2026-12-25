"""The declared public catalog must cover every finite lazy runtime export."""

import automation_runtime


def test_public_all_matches_finite_lazy_exports_without_importing_targets():
    assert len(automation_runtime.__all__) == len(set(automation_runtime.__all__))
    assert set(automation_runtime.__all__) == set(automation_runtime._EXPORTS)


def test_motion_interruption_has_one_public_exception_identity():
    import screph_input
    from screph_input.input_devices.pause import InputMotionInterrupted
    from screph_input.input_devices.errors import InputEmulationError

    assert automation_runtime.InputMotionInterrupted is InputMotionInterrupted
    assert screph_input.InputMotionInterrupted is InputMotionInterrupted
    assert issubclass(InputMotionInterrupted, InputEmulationError)
