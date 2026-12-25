"""Opt-in launcher isolating ROS settings in a child coordinator environment."""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import subprocess
import sys


# Explicit loopback avoids a Windows Cyclone DDS 0.10.5 interface-selection
# failure (UDP write retcode -3). This profile belongs only to local acceptance,
# never to a normal application connection or the parent's ROS installation.
CYCLONE_LOOPBACK = (
    '<CycloneDDS><Domain Id="any"><General><Interfaces>'
    '<NetworkInterface address="127.0.0.1" multicast="false"/>'
    '</Interfaces><AllowMulticast>false</AllowMulticast></General>'
    '<Discovery><ParticipantIndex>auto</ParticipantIndex><Peers>'
    '<Peer Address="127.0.0.1"/></Peers></Discovery></Domain></CycloneDDS>'
)


def main():
    parser = argparse.ArgumentParser(description="Qualify actual ROS DDS, saved CV and cleanup.")
    parser.add_argument("--ros-python", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="New evidence directory; must not exist")
    parser.add_argument("--domain-id", type=int, default=83)
    parser.add_argument("--rmw", choices=("rmw_fastrtps_cpp", "rmw_cyclonedds_cpp"),
                        default="rmw_fastrtps_cpp", help="RMW implementation used only by this qualification")
    parser.add_argument("--timeout", type=float, default=15, help="Per-operation deadline in seconds (1..60)")
    parser.add_argument("--isolated-coordinator", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.ros_python.is_absolute() or not args.ros_python.is_file():
        parser.error("--ros-python must name an existing absolute ROS Python executable")
    if not 0 <= args.domain_id <= 232:
        parser.error("--domain-id must be in 0..232")
    if not math.isfinite(args.timeout) or not 1 <= args.timeout <= 60:
        parser.error("--timeout must be in 1..60")
    output = args.output.resolve()
    if output.exists():
        parser.error("--output must be a new directory")
    if args.isolated_coordinator:
        from .runner import run
        return run(args.ros_python, output, args.domain_id, args.timeout)
    env = os.environ.copy()
    env.update(ROS_DOMAIN_ID=str(args.domain_id), ROS_LOCALHOST_ONLY="1",
               ROS_AUTOMATIC_DISCOVERY_RANGE="LOCALHOST", ROS_STATIC_PEERS="",
               RMW_IMPLEMENTATION=args.rmw)
    if args.rmw == "rmw_cyclonedds_cpp":
        env["CYCLONEDDS_URI"] = CYCLONE_LOOPBACK
        env["SCREPH_ROS_QUALIFICATION_NETWORK_PROFILE"] = "cyclone-loopback-unicast"
    else:
        env["SCREPH_ROS_QUALIFICATION_NETWORK_PROFILE"] = "ros-localhost"
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    # Recognized Windows RoboStack environments are prepared by the child
    # environment owner; no caller activation is required for that layout.
    # The project interpreter remains the coordinator. ROS SDK paths belong
    # only to the two ROS children launched with --ros-python.
    completed = subprocess.run(
        [sys.executable, "-m", "ros_integration.qualification", "--ros-python", str(args.ros_python),
         "--output", str(output), "--domain-id", str(args.domain_id), "--timeout", str(args.timeout),
         "--rmw", args.rmw,
         "--isolated-coordinator"], env=env, **options,
    )
    print(str(output / "evidence.json"))
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
