"""Hardware commands of this computer's recognition server.

``python -m automation_runtime.recognition_hardware <command>``

* ``detect``    - what the computer offers: processor, memory, OpenCV, OpenCL devices.
* ``collect``   - build the test set from a published markup project (templates with
  their own frames) and store it beside the server's data.
* ``benchmark`` - run the test set on the processor and on every device and print the
  measurements with a recommendation. Changes nothing.
* ``tune``      - the same run, stored as this computer's benchmark: under the ``auto``
  policy the server compares verified devices per request from its next start.
* ``select``    - the operator's policy: ``auto``, ``cpu`` or ``opencl:<device name>``.
* ``status``    - the stored policy and benchmark and what they mean on the current setup.

``benchmark`` and ``tune`` take the stored set; without one they collect it from the
first published project, and without a project they use a generated set. Standard
output is one JSON document; the table for a person goes to standard error. The
profile and the set live in the server's data directory (``recognition_server``); no
pixels, paths of published projects or key appear in the output.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys

import numpy as np

SET_DIRECTORY = ("recognition_server", "benchmark_set")
PROFILE_FILE = ("recognition_server", "compute_profile.json")
DEFAULT_TEMPLATES = 8


def profile_path():
    from utils.app_paths import get_runtime_file
    return get_runtime_file(*PROFILE_FILE)


def set_directory():
    from utils.app_paths import get_runtime_file
    return get_runtime_file(*SET_DIRECTORY)


def published_projects() -> dict:
    from screen_selector.cv.methods.text_ocr import settings_access
    from settings_modules.settings_manager import SettingsManager
    from vision import ocr_lan_contracts

    settings = settings_access.ocr_server_settings(SettingsManager.instance())
    return ocr_lan_contracts.parse_projects(settings.projects)


def _plain_template_bindings(payload):
    """Elements whose saved binding is one colour template at scale 1, with the reference of each."""
    from screen_selector.cv.deferred_binding import PROPERTY_KEY, validate_binding

    for element in payload.get("gui_elements", ()):
        properties = element.get("properties") or {}
        raw = properties.get(PROPERTY_KEY)
        if raw is None:
            continue
        try:
            binding = validate_binding(raw)
        except Exception:
            continue
        params = binding["params"]
        if (binding["mode"] != "Template-Match" or binding["ui_mode"] != "single_method"
                or params.get("method", "ccoeff_normed") != "ccoeff_normed" or params.get("use_edges")
                or params.get("scale_min", 1) != 1 or params.get("scale_max", 1) != 1):
            continue
        asset = str(properties.get("geometry_source_frame_ref") or "").split("@")[0]
        if asset and isinstance(params.get("template_path"), str):
            yield str(element.get("name") or element.get("id")), asset, params


def collect_project_cases(project_path, *, templates: int = DEFAULT_TEMPLATES):
    """Templates of a markup project spread over their sizes, each with the frame it was authored on.

    A pair is taken only when the processor finds the template in that frame at the
    binding's own threshold. Returns the cases and the project's content digest.
    """
    import cv2
    from screen_selector.capture.domain.project_timeline_state import (
        ProjectTimelineStateError, read_project_timeline_state,
    )
    from screen_selector.cv.reference_assets import (
        PIXELS_KEY, freeze_references, project_store, with_reference_pixels,
    )
    from screen_selector.selector.persistence.project_location import read_project_document, safe_project_path
    from vision.compute_benchmark import TemplateCase
    from vision.cv_algorithms.template_opencl import template_fits

    path = safe_project_path(project_path)
    payload, digest = read_project_document(path)
    try:
        state = read_project_timeline_state(path)
    except ProjectTimelineStateError:
        state = None
    frame_files = {} if state is None else {source.asset_id: source.path for source in state.sources}
    store = project_store(str(path.parent), str(payload.get("artifact_root") or ""))
    candidates, seen = [], set()
    for name, asset, params in _plain_template_bindings(payload):
        if asset not in frame_files or params["template_path"] in seen:
            continue
        seen.add(params["template_path"])
        try:
            pixels = with_reference_pixels(params, freeze_references(params, store))[PIXELS_KEY][params["template_path"]]
        except (ValueError, OSError, KeyError):
            continue
        template = np.ascontiguousarray(pixels[:, :, :3])
        if template_fits(template.shape):
            candidates.append((template.shape[0] * template.shape[1], name, asset, template, float(params.get("threshold", 0.85))))
    candidates.sort(key=lambda row: (row[0], row[1]))
    frames, cases = {}, []
    wanted = max(1, int(templates))
    # Evenly over the size order; a pair that does not qualify gives its place to the next size.
    start = 0
    for slot in range(wanted):
        stop = max(start + 1, round((slot + 1) * len(candidates) / wanted))
        for _area, name, asset, template, threshold in candidates[start:stop]:
            if asset not in frames:
                try:
                    data = np.fromfile(frame_files[asset], dtype=np.uint8)
                except OSError:
                    data = np.empty(0, dtype=np.uint8)
                frames[asset] = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
            frame = frames[asset]
            if (frame is None or frame.dtype != np.uint8 or frame.shape[0] < template.shape[0]
                    or frame.shape[1] < template.shape[1]):
                continue
            if float(cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED).max()) >= threshold:
                cases.append(TemplateCase(name, frame, template, threshold))
                break
        start = stop
        if start >= len(candidates):
            break
    return cases, digest


def collect(project: str | None = None, *, templates: int = DEFAULT_TEMPLATES) -> dict:
    """Replace the stored test set with one collected from a published project."""
    from vision import compute_benchmark

    projects = published_projects()
    if not projects:
        raise SystemExit("No markup project is published on this computer (cv.ocr.server.projects)")
    name = project or sorted(projects)[0]
    if name not in projects:
        raise SystemExit(f"Project {name!r} is not published; published: {', '.join(sorted(projects))}")
    cases, digest = collect_project_cases(projects[name], templates=templates)
    if not cases:
        raise SystemExit(f"Project {name!r} holds no plain template binding with its own frame")
    directory = set_directory()
    if directory.exists():
        shutil.rmtree(directory)
    source = {"kind": "project", "project": name, "project_sha256": digest[:16], "cases": len(cases)}
    compute_benchmark.save_cases(directory, cases, source)
    return {**source, "templates": [[case.template.shape[1], case.template.shape[0]] for case in cases],
            "frames": len({id(case.frame) for case in cases})}


def _test_set(kind: str):
    from vision import compute_benchmark

    def generated():
        cases = compute_benchmark.builtin_cases()
        return cases, {"kind": "builtin", "cases": len(cases)}

    directory = set_directory()
    if kind == "builtin":
        return generated()
    if kind == "project":
        collect()
    elif not (directory / "set.json").is_file():
        try:
            collect()
        except SystemExit as unavailable:  # auto: a computer without usable own images still gets a measurement
            print(f"{unavailable}; the generated set is used", file=sys.stderr)
            return generated()
    cases, manifest = compute_benchmark.load_cases(directory)
    return cases, manifest["source"]


def benchmark(kind: str = "auto", *, repeats=None, devices=None, progress=None) -> dict:
    from vision import compute_benchmark

    cases, description = _test_set(kind)
    return compute_benchmark.run(cases, devices=devices, progress=progress, set_description=description,
                                 repeats=compute_benchmark.DEFAULT_REPEATS if repeats is None else repeats)


def _stored_profile() -> dict:
    from vision import template_compute

    try:
        return template_compute.read_profile(profile_path())
    except template_compute.TemplateComputeError as error:
        print(f"{error}; it is replaced", file=sys.stderr)
        return template_compute.default_profile()


def tune(kind: str = "auto", *, repeats=None, devices=None, progress=None) -> dict:
    """Benchmark and store the result as this computer's; the policy is not changed."""
    from vision import template_compute

    result = benchmark(kind, repeats=repeats, devices=devices, progress=progress)
    profile = _stored_profile()
    profile["benchmark"] = result
    template_compute.write_profile(profile_path(), profile)
    return {"policy": profile["policy"], "benchmark": result}


def select(policy: str) -> dict:
    from vision import opencl_runtime, template_compute

    profile = _stored_profile()
    profile["policy"] = template_compute.policy_name(policy)
    if profile["policy"].startswith(opencl_runtime.DEVICE_PREFIX):
        opencl_runtime.device(profile["policy"])  # a name that is not on this computer is refused now
    template_compute.write_profile(profile_path(), profile)
    return status()


def status() -> dict:
    """The stored selection read against the current setup, without starting a device."""
    from vision import compute_calibration, compute_inventory, template_compute

    profile = template_compute.read_profile(profile_path())
    facts = compute_inventory.inventory()
    stored = profile["benchmark"]
    present = {each["key"] for each in facts["opencl_devices"]}
    report = {"policy": profile["policy"], "fingerprint": facts["fingerprint"],
              "devices": sorted(present), "benchmark": None}
    if stored:
        report["benchmark"] = {
            "created": stored.get("created"), "selected": stored.get("selected"), "set": stored.get("set"),
            "current": compute_calibration.current(stored, facts),
            "executors": {key: {name: entry.get(name) for name in ("verified", "faster_cells", "saved_ms", "error")
                                if name in entry}
                          for key, entry in (stored.get("executors") or {}).items()}}
    # ``code`` is the stable name of the case for a surface that words it in its own language.
    if profile["policy"] == template_compute.POLICY_CPU:
        outcome = (template_compute.PROCESSOR, "processor", "the processor is selected")
    elif profile["policy"] != template_compute.POLICY_AUTO:
        outcome = ((profile["policy"], "named", "the device is selected by name") if profile["policy"] in present
                   else (None, "named_absent", "the selected device is not on this computer: the server will not start"))
    elif not stored:
        outcome = (template_compute.PROCESSOR, "no_benchmark", "automatic calibration at server start")
    elif not report["benchmark"]["current"]:
        outcome = (template_compute.PROCESSOR, "stale", "setup changed, automatic calibration at server start")
    elif not stored.get("selected"):
        outcome = (template_compute.PROCESSOR, "none_faster", "no verified device was faster than the processor")
    else:
        outcome = (stored["selected"], "selected", "selected by the hardware benchmark")
    report["uses"], report["code"], report["reason"] = outcome
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m automation_runtime.recognition_hardware",
                                     description="Hardware of this computer's recognition server.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("detect", help="processor, memory, OpenCV and OpenCL devices of this computer")
    collecting = commands.add_parser("collect", help="build the test set from a published markup project")
    collecting.add_argument("--project", help="published project name (default: the first)")
    collecting.add_argument("--templates", type=int, default=DEFAULT_TEMPLATES, help="templates to take (1..32)")
    for name, text in (("benchmark", "measure every executor; changes nothing"),
                       ("tune", "measure and store the result for the auto policy")):
        running = commands.add_parser(name, help=text)
        running.add_argument("--set", choices=("auto", "project", "builtin"), default="auto", dest="kind",
                             help="auto: stored set, else collected from the first published project, else generated")
        running.add_argument("--repeats", type=int, help="timed rounds per measurement (1..50)")
        running.add_argument("--device", action="append", help="measure only this device key (repeatable)")
    selecting = commands.add_parser("select", help="store the operator's policy")
    selecting.add_argument("policy", help="auto, cpu or opencl:<device name>")
    commands.add_parser("status", help="the stored policy and benchmark on the current setup")
    args = parser.parse_args(argv)

    from vision import compute_benchmark, compute_inventory, opencl_runtime, template_compute

    def progress(cell):
        times = "  ".join(f"{key}={value}" for key, value in cell["ms"].items())
        print(f"{'x'.join(map(str, cell['area']))} / {'x'.join(map(str, cell['template']))}: {times}",
              file=sys.stderr, flush=True)

    try:
        if args.command == "detect":
            result = compute_inventory.inventory()
        elif args.command == "collect":
            if not 1 <= args.templates <= 32:
                parser.error("--templates must be within 1..32")
            result = collect(args.project, templates=args.templates)
        elif args.command in ("benchmark", "tune"):
            action = benchmark if args.command == "benchmark" else tune
            result = action(args.kind, repeats=args.repeats, devices=args.device, progress=progress)
            measured = result if args.command == "benchmark" else result["benchmark"]
            print(compute_benchmark.text_report(measured), file=sys.stderr, flush=True)
            if args.command == "tune":
                print(f"stored in {profile_path().name}; policy {result['policy']}: applies at the next server start",
                      file=sys.stderr, flush=True)
        elif args.command == "select":
            result = select(args.policy)
        else:
            result = status()
    except (template_compute.TemplateComputeError, opencl_runtime.OpenCLUnavailable, ValueError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
