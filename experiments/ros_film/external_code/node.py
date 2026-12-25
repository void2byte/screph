"""DDS consumer / lifecycle supervisor. CV runs ONLY via installed ros2 run."""
import argparse
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from contracts import export_identity, measure_ports, verify_authored_input

FORBIDDEN = {"screen_selector", "vision", "automation_runtime", "PySide6", "application_test_lab", "ros_integration"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=("executor", "consumer"), required=True)
    parser.add_argument("--export-dir", required=True)
    parser.add_argument("--export-sha256", required=True)
    parser.add_argument("--installed-workspace", required=True)
    parser.add_argument("--input-topic", required=True)
    parser.add_argument("--result-topic", required=True)
    parser.add_argument("--lifetime", type=float, default=900)
    args = parser.parse_args()
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    def emit(value):
        protocol.write(json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n")
    identity = export_identity(args.export_dir, args.export_sha256)
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy.utilities import get_rmw_implementation_identifier
    from std_msgs.msg import String
    from std_srvs.srv import Trigger
    rclpy.init(args=[])
    node = rclpy.create_node("screph_film_" + args.role + "_" + str(os.getpid()))
    commands = queue.Queue(maxsize=16)
    input_closed = threading.Event()
    def read_commands():
        try:
            while True:
                line = sys.stdin.readline(8193)
                if not line or len(line) > 8192 or not line.endswith("\n"):
                    break
                commands.put(json.loads(line), timeout=1)
        except (ValueError, queue.Full):
            pass
        finally:
            input_closed.set()
    threading.Thread(target=read_commands, daemon=True).start()
    process = None
    log = None
    clients = {}
    state = {"receipts": 0}
    exit_code = 0
    def invoke(op, timeout=10):
        client = clients[op]
        deadline = time.monotonic() + timeout
        while not client.wait_for_service(timeout_sec=.1):
            if time.monotonic() >= deadline or (process is not None and process.poll() is not None):
                raise TimeoutError("Generated node service unavailable: " + op)
        future = client.call_async(Trigger.Request())
        while not future.done():
            if time.monotonic() >= deadline:
                raise TimeoutError("Generated node service did not respond: " + op)
            rclpy.spin_once(node, timeout_sec=.02)
        response = future.result()
        if not response.success:
            raise RuntimeError(response.message)
        return json.loads(response.message) if op == "status" else response.message
    def receive(message):
        if len(message.data) > 4 * 1024 * 1024:
            raise ValueError("Film DDS result bound exceeded")
        value = json.loads(message.data)
        if (value.get("package_manifest_sha256") != identity["package_manifest_sha256"]
                or value.get("subject_id") != identity["cv_code_subject_id"]):
            raise ValueError("DDS package identity differs")
        geometries = measure_ports(value)
        state["receipts"] += 1
        emit({"event": "receipt", "value": value, "geometries": geometries,
              "consumer_pid": os.getpid(), "transport": "DDS"})
    try:
        actual_pid = os.getpid()
        if args.role == "consumer":
            node.create_subscription(String, args.result_topic, receive,
                QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE))
        else:
            workspace = Path(args.installed_workspace).resolve(strict=True)
            prefix = workspace / "install"
            env = dict(os.environ)
            env.pop("PYTHONHOME", None)
            env["PYTHONPATH"] = str(prefix / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages"))
            env["AMENT_PREFIX_PATH"] = str(prefix) + os.pathsep + env.get("AMENT_PREFIX_PATH", "")
            env["ROS_LOG_DIR"] = str(workspace / "ros-logs")
            ros_cli = Path(sys.executable).parent / ("Library/bin/ros2.exe" if os.name == "nt" else "bin/ros2")
            name = "screph_film_cv_" + str(os.getpid())
            argv = [str(ros_cli), "run", identity["package_name"], "cv_node", "--ros-args",
                    "-r", "__node:=" + name, "-p", "subject_id:=" + identity["cv_code_subject_id"],
                    "-p", "result_topic:=" + args.result_topic, "-p", "output_qos:=reliable"]
            log = (workspace / "generated-node.log").open("w", encoding="utf-8")
            options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
            process = subprocess.Popen(argv, cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, **options)
            clients = {op: node.create_client(Trigger, "/" + name + "/" + op) for op in ("status", "stop", "shutdown")}
            state = invoke("status", 20)
            verify_authored_input(state, identity)
            actual_pid = state["pid"]
        if FORBIDDEN.intersection(name.split(".")[0] for name in sys.modules):
            raise RuntimeError("Application modules leaked into isolated ROS owner")
        emit({"event": "ready", "role": args.role, "pid": actual_pid, "supervisor_pid": os.getpid(),
              "domain_id": os.environ.get("ROS_DOMAIN_ID"), "rmw": get_rmw_implementation_identifier(),
              "identity": identity, "standalone": True, "launcher": "ros2 run" if process else "independent DDS consumer",
              "input_topic": args.input_topic, "result_topic": args.result_topic,
              "authored_input_verified": args.role == "executor",
              "effective_input": verify_authored_input(state, identity) if process else None,
              "source_cli_overrides": False})
        deadline = time.monotonic() + args.lifetime
        while not input_closed.is_set() and time.monotonic() < deadline:
            if process is not None and process.poll() is not None:
                raise RuntimeError("Installed generated node exited before close")
            try:
                command = commands.get_nowait()
            except queue.Empty:
                command = None
            if command is not None:
                op = command["op"]
                if op not in {"stats", "stop", "close"}:
                    raise ValueError("Unknown external command")
                if process is not None:
                    if op in {"stop", "close"}:
                        invoke("stop")
                    state = invoke("status")
                emit({"event": "ack", "id": command["id"], "op": op, "counts": dict(state)})
                if op == "close":
                    break
            rclpy.spin_once(node, timeout_sec=.01)
    except Exception as exc:
        emit({"event": "error", "error": str(exc)[:1000]})
        exit_code = 1
    finally:
        if process is not None:
            try:
                if process.poll() is None:
                    invoke("shutdown", 10)
                process.wait(timeout=10)
                if process.returncode:
                    raise RuntimeError("Generated node shutdown exit " + str(process.returncode))
            except Exception as exc:
                emit({"event": "error", "error": "Generated node cleanup failed: " + str(exc)[:1000]})
                exit_code = 1
                # Retain ownership even when the normal service has failed.
                if process.poll() is None:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                            capture_output=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
                    else:
                        process.terminate()
                    process.wait(timeout=3)
            if log is not None:
                log.close()
        node.destroy_node()
        rclpy.shutdown()
        emit({"event": "closed", "counts": dict(state), "pid": os.getpid()})
        protocol.close()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
