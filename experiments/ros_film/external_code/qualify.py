"""Bounded DDS integration check without starting the Screph application."""
import argparse
import hashlib
import json
from pathlib import Path
import time

from experiments.ros_film.peer_client import FilmPeerClient
from .client import ExternalCodeSession


def qualify(ros_python, export_dir, output_dir, *, input_paths_file=None, domain_id=178):
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=False)
    digest = hashlib.sha256((Path(export_dir) / "ROS_PACKAGE.json").read_bytes()).hexdigest()
    peer = FilmPeerClient(ros_python, input_paths_file, output / "publisher", domain_id=domain_id)
    session = ExternalCodeSession(ros_python, export_dir, digest, output / "external", domain_id=domain_id)
    report = {"schema": "screph.ros-film.external-code-qualification.v1", "application_started": False,
              "executor_origin": "generated ament_python package; installed ros2 run", "consumer_origin": "demonstration-authored geometry interpretation", "model_calls": 0, "export_manifest_sha256": digest}
    def wait(predicate, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = session.poll()
            publisher = peer.poll()
            if state["error"] or publisher["error"]:
                raise RuntimeError(state["error"] or publisher["error"])
            if predicate(state, publisher):
                return state, publisher
            time.sleep(.025)
        raise TimeoutError("External code DDS qualification timed out")
    def stats():
        commands = session.request_stats()
        peer_command = peer.request_stats()
        state, publisher = wait(lambda state, pub: all(commands[role] in state[role]["acks"] for role in commands)
                                and peer_command in pub["acks"])
        return {"executor": state["executor"]["acks"][commands["executor"]]["counts"],
                "consumer": state["consumer"]["acks"][commands["consumer"]]["counts"],
                "publisher": publisher["acks"][peer_command]["counts"]}
    try:
        peer.start()
        session.start()
        state, _ = wait(lambda state, publisher: state["ready"] and publisher["ready"])
        report["runtime"] = state["executor"]["runtime"]
        frames = json.loads(Path(peer.snapshot["input_manifest"]).read_text(encoding="utf-8"))["frames"]
        receipts = []
        for index in range(3):
            command = peer.select_frame(index)
            _, publisher = wait(lambda _state, publisher: command in publisher["acks"])
            session.expect_frame(publisher["header"], frames[index]["frame_sha256"], index)
            state, _ = wait(lambda state, _pub: state["verified_receipt"] is not None)
            receipt = state["verified_receipt"]
            if index == 0 and len(receipt["geometries"]) != 2:
                raise AssertionError("First photo must yield two measured plates")
            receipts.append(receipt)
        report["receipts"] = receipts
        stop = session.request_stop()
        state, _ = wait(lambda state, _pub: stop in state["executor"]["acks"])
        report["stop_ack"] = state["executor"]["acks"][stop]
        # Drain messages already sent before the acknowledged executor stop.
        end = time.monotonic() + 1
        while time.monotonic() < end:
            session.poll()
            peer.poll()
            time.sleep(.025)
        before = stats()
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            session.poll()
            peer.poll()
            time.sleep(.025)
        after = stats()
        assert after["publisher"]["published"] > before["publisher"]["published"]
        assert after["executor"]["published"] == before["executor"]["published"]
        assert after["executor"]["execution"] == before["executor"]["execution"]
        assert after["consumer"]["receipts"] == before["consumer"]["receipts"]
        report.update(stop_before=before, stop_after=after, passed=True)
    except Exception as exc:
        report.update(passed=False, error=str(exc))
        raise
    finally:
        try:
            report["external_cleanup"] = session.close()
        finally:
            report["publisher_cleanup"] = peer.close()
        report["cleanup_complete"] = report["external_cleanup"]["cleanup_complete"] and report["publisher_cleanup"]["cleanup_complete"]
        (output / "qualification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not report["cleanup_complete"]:
        raise RuntimeError("External qualification cleanup incomplete")
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ros-python", required=True)
    parser.add_argument("--export-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--input-paths-file")
    parser.add_argument("--domain-id", type=int, default=178)
    args = parser.parse_args()
    report = qualify(args.ros_python, args.export_dir, args.output_dir,
                     input_paths_file=args.input_paths_file, domain_id=args.domain_id)
    print(json.dumps({"passed": report["passed"], "counts": [len(row["geometries"]) for row in report["receipts"]],
                      "cleanup_complete": report["cleanup_complete"]}))


if __name__ == "__main__":
    main()
