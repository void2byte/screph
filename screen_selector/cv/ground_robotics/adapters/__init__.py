"""Read-only robotics adapter contracts for Ground Robotics CV mode."""

from .nav2_readonly import (
    NAV2_READONLY_CAPABILITIES,
    Nav2ReadonlyRequest,
    validate_nav2_readonly_request,
)
from .live_context import (
    LIVE_READONLY_SENSOR_CONTEXT_SCHEMA,
    GroundRoboticsReadonlyLiveContextSource,
    build_ground_robotics_readonly_live_sensor_context,
)
from .mcap_writer import (
    GroundRoboticsMcapChannel,
    GroundRoboticsMcapReplayPreflight,
    GroundRoboticsMcapSchema,
    GroundRoboticsMcapWriterCapability,
    GroundRoboticsMcapWriterBackend,
    GroundRoboticsMcapWriterScaffold,
    build_ground_robotics_mcap_replay_preflight,
    ground_robotics_mcap_writer_capability_report,
    require_ground_robotics_mcap_writer_backend,
)
from .ros2_readonly import (
    ROS2_READONLY_CAPABILITIES,
    ROS2_PROHIBITED_CAPABILITIES,
    Ros2ReadonlyAdapterContract,
    Ros2ReadonlyDecision,
)

__all__ = (
    "NAV2_READONLY_CAPABILITIES",
    "LIVE_READONLY_SENSOR_CONTEXT_SCHEMA",
    "GroundRoboticsReadonlyLiveContextSource",
    "GroundRoboticsMcapChannel",
    "GroundRoboticsMcapReplayPreflight",
    "GroundRoboticsMcapSchema",
    "GroundRoboticsMcapWriterCapability",
    "GroundRoboticsMcapWriterBackend",
    "GroundRoboticsMcapWriterScaffold",
    "Nav2ReadonlyRequest",
    "ROS2_READONLY_CAPABILITIES",
    "ROS2_PROHIBITED_CAPABILITIES",
    "Ros2ReadonlyAdapterContract",
    "Ros2ReadonlyDecision",
    "build_ground_robotics_mcap_replay_preflight",
    "build_ground_robotics_readonly_live_sensor_context",
    "ground_robotics_mcap_writer_capability_report",
    "require_ground_robotics_mcap_writer_backend",
    "validate_nav2_readonly_request",
)
