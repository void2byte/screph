---
name: robot-readonly-integration-contracts
description: "Prepare code for reading typed robotics exports and checking read-only ROS/Nav2 contracts: exact allowlists/types, artifact integrity, frame/time/transform provenance and sidecars."
---

# Read-only robotics integration

In this package, the owner is the Screph component that stores an export or a recording
and publishes its paths and identities. Take paths and source identity from the current
owner delivery, not from a model response.

1. To parse and review published data offline or to check a read-only ROS/Nav2 contract,
   read the [program contract](references/readonly-contracts.md).
2. For sensor recordings, also read
   [clocks and container completeness](references/recorded-clocks.md).

A contract check is local and covers only the values passed to it. The presence of a
validator does not mean that a ROS/Nav2 transport or a device is connected.

Ground Robotics is `deferred`, `selectable=false`, `workflow_ready=false`; its execution
backend is only a Protocol. The package gives knowledge and a recipe for the Code agent, not a
ready robot workflow. Do not publish topics, send goals, clear a costmap, change a lifecycle
state, install ROS or dependencies, or change control grants on the basis of the skill text.
