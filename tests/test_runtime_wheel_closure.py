"""Synthetic metadata graphs; no wheels, packages or interpreters are executed."""
from dataclasses import replace

from packaging.tags import parse_tag
from packaging.version import Version
import pytest

from runtime.dependencies.pack_wheels import WheelCompatibilityError, WheelInspection
from runtime.dependencies.wheel_closure import (
    WheelDependencyClosureError, inspect_wheel_dependency_closure, validate_wheel_dependency_closure,
)
from runtime.pack_target import InterpreterObservation, NativePackTarget, PackTargetError


TARGET = NativePackTarget("linux", "x86_64", "cpython", (3, 12), "cp312", "cpu", None, (2, 17))
OBSERVATION = InterpreterObservation(tuple({
    "implementation_name": "cpython", "implementation_version": "3.12.10", "os_name": "posix",
    "platform_machine": "x86_64", "platform_python_implementation": "CPython",
    "platform_release": "fixture", "platform_system": "Linux", "platform_version": "fixture",
    "python_full_version": "3.12.10", "python_version": "3.12", "sys_platform": "linux",
}.items()), 64, False, False, "", "cpython-312-x86_64-linux-gnu", "cpython-312", "glibc", (2, 17))


def wheel(name, *, version="1.0", requires=(), requires_python=None, tag="py3-none-any"):
    return WheelInspection(name, Version(version), parse_tag(tag), requires_python, tuple(requires),
                           None, "synthetic", "", ())


def closure(wheels, roots):
    return validate_wheel_dependency_closure(wheels, target=TARGET, observation=OBSERVATION,
                                             root_requirements=roots)


def test_selected_worker_and_seed_share_one_complete_sorted_closure():
    worker = wheel("screph-ml-workers", requires=("seed>=1", "psutil>=7.2,<8"))
    inventory = [wheel("psutil", version="7.2.2"), worker,
                 wheel("unselected", requires=("missing",), requires_python=">=3.13"), wheel("seed")]
    admitted = closure(inventory, ("seed==1.0", "screph-ml-workers==1.0"))
    assert isinstance(admitted, tuple)
    assert [item.name for item in admitted] == ["psutil", "screph-ml-workers", "seed"]
    assert admitted[1] is worker


def test_candidate_metadata_graph_does_not_grant_native_tag_admission():
    inventory = (wheel("seed", tag="cp312-cp312-linux_x86_64", requires=("dependency>=1",)),
                 wheel("dependency"))
    candidate = inspect_wheel_dependency_closure(inventory, observation=OBSERVATION, root_requirements=("seed",))
    assert [item.name for item in candidate] == ["dependency", "seed"]
    with pytest.raises(WheelCompatibilityError, match="wheel_target_incompatible"):
        closure(inventory, ("seed",))
    with pytest.raises(WheelDependencyClosureError, match="wheel_dependency_missing"):
        inspect_wheel_dependency_closure(inventory[:1], observation=OBSERVATION, root_requirements=("seed",))


def test_worker_dependency_cannot_be_omitted_from_selected_payload():
    with pytest.raises(WheelDependencyClosureError) as error:
        closure((wheel("screph-ml-workers", requires=("psutil>=7.2",)),), ("screph-ml-workers",))
    assert error.value.code == "wheel_dependency_missing"


def test_actual_interpreter_markers_control_roots_and_dependencies(monkeypatch):
    monkeypatch.setattr("packaging.markers.default_environment", lambda: {
        **dict(OBSERVATION.marker_environment), "sys_platform": "win32", "python_version": "3.13",
    })
    admitted = closure((wheel("seed", requires=(
        'linux-only; sys_platform == "linux" and python_version == "3.12"',
        'missing; sys_platform == "win32"',
    )), wheel("linux-only")), ('seed; sys_platform == "linux"', 'absent; sys_platform == "win32"'))
    assert [item.name for item in admitted] == ["linux-only", "seed"]


@pytest.mark.parametrize("roots", ((), ('seed; sys_platform == "win32"',)))
def test_empty_active_root_selection_never_selects_whole_inventory(roots):
    with pytest.raises(WheelDependencyClosureError) as error:
        closure((wheel("seed"),), roots)
    assert error.value.code == "wheel_dependency_selection_empty"


def test_late_normalized_extras_revisit_existing_project_and_cycles_terminate():
    inventory = (
        wheel("seed", requires=("shared", "bridge")),
        wheel("shared", requires=('late; extra == "feature-name"', "seed")),
        wheel("bridge", requires=("shared[FeAtUrE_Name]",)),
        wheel("late"),
    )
    assert [item.name for item in closure(inventory, ("seed",))] == ["bridge", "late", "seed", "shared"]


def test_already_visited_project_still_checks_late_version_constraints():
    inventory = (wheel("seed", requires=("shared>=1", "bridge")),
                 wheel("shared"), wheel("bridge", requires=("shared>=2",)))
    with pytest.raises(WheelDependencyClosureError) as error:
        closure(inventory, ("seed",))
    assert error.value.code == "wheel_dependency_version_mismatch"


@pytest.mark.parametrize("version", ("1.0", "2.0"))
def test_duplicate_inventory_names_are_ambiguous_even_when_unselected(version):
    with pytest.raises(WheelCompatibilityError) as error:
        closure((wheel("seed"), wheel("optional"), wheel("optional", version=version)), ("seed",))
    assert error.value.code == "wheel_project_ambiguous"


@pytest.mark.parametrize("root", ("seed>=2", "seed~=2.0"))
def test_root_constraints_match_artifact_version(root):
    with pytest.raises(WheelDependencyClosureError) as error:
        closure((wheel("seed"),), (root,))
    assert error.value.code == "wheel_dependency_version_mismatch"


def test_root_project_names_and_extra_names_use_normalized_identities():
    inventory = (wheel("demo-pkg", requires=('dependency; extra == "feature-name"',)), wheel("dependency"))
    assert [item.name for item in closure(inventory, ("DeMo_PkG[FEATURE_NAME]==1",))] == ["demo-pkg", "dependency"]


@pytest.mark.parametrize("selected,code", (
    (wheel("seed", requires_python=">=3.13"), "wheel_python_incompatible"),
    (wheel("seed", tag="cp312-cp312-win_amd64"), "wheel_target_incompatible"),
))
def test_selected_closure_requires_actual_python_and_target_compatibility(selected, code):
    with pytest.raises(WheelCompatibilityError) as error:
        closure((selected,), ("seed",))
    assert error.value.code == code


@pytest.mark.parametrize("roots,requires", (
    (("seed @ https://example.invalid/seed.whl",), ()),
    (("seed",), ("dependency @ https://example.invalid/dependency.whl",)),
))
def test_direct_url_roots_and_dependencies_do_not_resolve_external_sources(roots, requires):
    with pytest.raises(WheelDependencyClosureError) as error:
        closure((wheel("seed", requires=requires), wheel("dependency")), roots)
    assert error.value.code == "wheel_dependency_url_unsupported"


def test_invalid_root_requirement_is_an_explicit_contract_error():
    with pytest.raises(WheelDependencyClosureError) as error:
        closure((wheel("seed"),), ("seed>=invalid",))
    assert error.value.code == "wheel_dependency_invalid"


@pytest.mark.parametrize("roots,requires", (
    (('seed; sys_platform ~= "linux"',), ()),
    (("seed",), ('dependency; sys_platform ~= "linux"',)),
))
def test_undefined_marker_comparison_is_an_explicit_contract_error(roots, requires):
    with pytest.raises(WheelDependencyClosureError) as error:
        closure((wheel("seed", requires=requires), wheel("dependency")), roots)
    assert error.value.code == "wheel_dependency_invalid"


@pytest.mark.parametrize("kind", ("roots", "metadata", "queue", "extras"))
def test_graph_budgets_reject_unbounded_inputs(kind, monkeypatch):
    monkeypatch.setattr("runtime.dependencies.wheel_closure.MAX_ROOT_REQUIREMENTS", 3)
    monkeypatch.setattr("runtime.dependencies.wheel_closure.MAX_CLOSURE_REQUIREMENTS", 3)
    monkeypatch.setattr("runtime.dependencies.wheel_closure.MAX_REQUIREMENTS", 3)
    monkeypatch.setattr("runtime.dependencies.wheel_closure.MAX_PROJECT_EXTRAS", 3)
    inventory, roots = (wheel("seed"),), ("seed",)
    if kind == "roots":
        roots *= 4
    elif kind == "metadata":
        inventory = (wheel("seed", requires=("seed",) * 4),)
    elif kind == "queue":
        inventory = (wheel("seed", requires=("leaf",) * 3), wheel("leaf"))
    else:
        roots = ("seed[first,second,third,fourth]",)
    with pytest.raises(WheelDependencyClosureError) as error:
        closure(inventory, roots)
    assert error.value.code == "wheel_dependency_budget_exceeded"


def test_observation_cannot_be_substituted_by_a_different_pack_target():
    target = replace(TARGET, platform="windows", glibc_minimum=None)
    with pytest.raises(PackTargetError) as error:
        validate_wheel_dependency_closure((wheel("seed"),), target=target, observation=OBSERVATION,
                                          root_requirements=("seed",))
    assert error.value.code == "interpreter_target_mismatch"
