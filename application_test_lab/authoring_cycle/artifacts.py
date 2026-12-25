"""Consume the saved project, deliver the final program and check its outputs."""

import hashlib
import json
from pathlib import Path

import cv2

from .fixture import DESCRIPTION, verify_detections, write_cases


def prepare_agent_task(descriptor, records, cases, *, coding_backend="controller", cursor_backend="disabled"):
    from screen_selector.cv.code_export import capture_project_subjects, generate_bundle, materialize_code_files
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader

    package = ProjectPackageReader().read(str(descriptor))
    if not package.ok:
        raise RuntimeError(f"Saved project cannot be reopened: {package.error_detail}")
    template = next(record for record in records if record["case"] == "template")
    owner = next(element for element in package.payload["gui_elements"]
                 if str(element["id"]) == str(template["element_id"]))
    if owner["description_human"] != DESCRIPTION:
        raise AssertionError("The object's description was lost during project delivery")
    subjects = capture_project_subjects(package.payload, project_dir=package.project_dir)
    by_run = {subject.source_binding["run_id"]: subject for subject in subjects}
    modules = {}
    for record in records:
        subject = by_run[record["run_id"]]
        if subject.source_binding["roi"] != record["roi"]:
            raise AssertionError("Saved CV source binding changed the authored geometry")
        bundle = generate_bundle(subject)
        if not bundle.ready:
            raise RuntimeError(f"Canny delivery is unavailable: {bundle.issues}")
        folder = descriptor.parent / "cv_methods" / bundle.manifest["package_name"]
        for name, content in bundle.files.items():
            if (folder / name).read_bytes() != content:
                raise AssertionError(f"The saved CV package differs from its recipe: {name}")
        modules[record["case"]] = f"cv_methods.{bundle.manifest['package_name']}.pipeline"
    # No ground-truth position enters the final program or its input manifest.
    plan = {"prompt": DESCRIPTION, "reference_image": "images/original.png",
            "template_module": modules["template"], "search_module": modules["search"],
            "inputs": [{"case": case.name, "image": f"images/{case.name}.png"} for case in cases]}
    instructions = Path(__file__).parents[1] / "assets/object_search_contract.md"
    contract = instructions.read_text(encoding="utf-8")
    script_name = "main.py" if coding_backend == "codex" else "find_object.py"
    if coding_backend == "codex":
        contract = contract.replace("find_object.py", script_name).split("Finish the code before publishing")[0]
        contract += "\nThe host will publish the submission receipt and run Run and inspect after the coding turn completes. Do not write the receipt or execute the program yourself.\n"
    description = DESCRIPTION
    if cursor_backend != "disabled":
        description += " Затем наведи курсор на найденный объект в тестовом окне."
        contract = contract.replace("no Screph imports, network,\n  input emulation, package installation or subprocesses are needed.",
                                    "no network, package installation or subprocesses are needed.")
        contract += "\n" + (instructions.parent / "object_search_cursor_contract.md").read_text(encoding="utf-8")
    materialize_code_files({"AGENT_TASK.md": (description + "\n\nSee TEST_CONTRACT.md for the execution and output contract.\n").encode("utf-8"),
                           "TEST_CONTRACT.md": contract.encode("utf-8"),
                           "search-plan.json": (json.dumps(plan, ensure_ascii=False, indent=2)+"\n").encode("utf-8")},
                           workspace_root=descriptor.parent, owner_id="test_lab.synthetic_object_search")
    write_cases(descriptor.parent / "images", cases)
    from .agent_exchange import AgentCodeSubmission
    submission = AgentCodeSubmission(descriptor.parent, script_name=script_name)
    submission.prepare()
    return submission


def check_program_output(project, records, cases):
    report = json.loads((project / "demo-output/summary.json").read_text(encoding="utf-8"))
    authored = next(record for record in records if record["case"] == "template")["roi"]
    adjustment = tuple(a-b for a,b in zip(authored, cases[0].expected_roi))
    checks = verify_detections(report, cases, roi_adjustment=adjustment)
    for record in records:
        filename = "template-edges.png" if record["case"] == "template" else "original-edges.png"
        mask = cv2.imread(str(project / "demo-output" / filename), cv2.IMREAD_GRAYSCALE)
        if mask is None or hashlib.sha256(mask.tobytes()).hexdigest() != record["mask_sha256"]:
            raise AssertionError(f"Delivered {record['case']} Canny differs from the live CV result")
    return checks
