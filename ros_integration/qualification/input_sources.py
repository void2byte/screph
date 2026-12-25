"""Explicit generated-node input qualification. No ROS SDK imports in Screph."""
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess

from ros_integration.bridge.environment import build_child_environment
from ros_integration.node_input import SCHEMA, interface_input, topic_input
from ros_integration.package_export import materialize_ros_package_files
from ros_integration.settings_schema import RosConfig


def qualify(project, output, ros_python, selected_cases=None, output_qos="reliable"):
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
    output = Path(output).absolute(); output.mkdir(parents=True, exist_ok=False)
    delivery = build_cv_project_delivery(project)
    sources = delivery.read_source_files()
    subjects = tuple(row["subject_id"] for row in delivery.index["subjects"]
                     if json.loads(sources[row["manifest_ref"]]).get("draft") is False)
    if len(subjects) != 1:
        raise ValueError("Qualification requires a single exact saved run")
    cases = {"interface": interface_input(), "topic": topic_input("/authored/image", "reliable"),
             "compressed": {**topic_input("/authored/compressed", "reliable"), "message_type": "sensor_msgs/msg/CompressedImage"}}
    for mode in ("image_file", "image_folder", "video_file"):
        value = {"schema": SCHEMA, "mode": mode, "path": str(output / mode / ("images" if mode == "image_folder" else "input.png" if mode == "image_file" else "input.avi")),
                 "interval_ms": 600, "repeat": False}
        if mode == "image_folder": value["order"] = "name"
        cases[mode] = value
    cases["network_stream"] = {"schema": SCHEMA, "mode": "network_stream", "url": "", "url_env": "SCREPH_INPUT_QUALIFICATION_URL", "open_timeout_ms": 3000, "read_timeout_ms": 1000}
    reports = {}
    python = Path(ros_python).absolute()
    env = build_child_environment(python, domain_id=187)
    env.pop("PYTHONPATH", None); env.pop("PYTHONHOME", None)
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    for name, source in cases.items():
        if selected_cases and name not in selected_cases:
            continue
        root = output / name; root.mkdir()
        config = RosConfig(domain_id=187, result_topic="/input_qualification/result", node_input=source, output_qos=output_qos)
        files = materialize_ros_package_files(delivery=delivery, sources=sources, selected_subject_ids=subjects, config=config)
        for ref, data in files.items():
            path = root / ref; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
        with (root / "peer.log").open("w", encoding="utf-8") as log:
            result = subprocess.run([str(python), str(Path(__file__).with_name("input_peer.py")), str(root)],
                                    cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=65, **options)
        reports[name] = {"exit_code": result.returncode, "proof": str(root / "proof.json")}
        if result.returncode:
            (output / "summary.json").write_text(json.dumps(reports, indent=2))
            raise RuntimeError("Generated input qualification failed: " + name + "; see " + str(root / "peer.log"))
    (output / "summary.json").write_text(json.dumps(reports, indent=2))
    return reports


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True); parser.add_argument("--output", required=True); parser.add_argument("--ros-python", required=True)
    parser.add_argument("--case", action="append", dest="cases")
    parser.add_argument("--output-qos", choices=("sensor_data", "reliable"), default="reliable")
    args = parser.parse_args()
    print(json.dumps(qualify(args.project, args.output, args.ros_python, args.cases, args.output_qos), indent=2))
