# Reading and validation, without connection/control

## Input and permissible result

The input is an exact delivery published by the owner: session, run and source IDs, the export
manifest, artifact refs with the expected `size_bytes` and `sha256`, `sidecar_integrity`, the
source/sensor bundle, review refs and frame/time/transform provenance. An opaque ref from
a model is not a host path.

The result is a bounded report about integrity, encoding, units, frames, gaps and rejected
requests. The program does not change the map, annotation or robot state.

`GroundRoboticsExportManifest` and `GroundRoboticsExportProjectionManifest`
from `screen_selector.cv.ground_robotics.domain.exports` are typed representations,
not proof of verified bytes or accepted review. Read an existing export through its owner,
`GroundRoboticsMarkupStore` from `screen_selector.cv.ground_robotics.store`:
`read_export_manifest()` and `read_export_projection_manifest()`. These methods parse the
manifest JSON; they do not recheck artifact files or review decisions.
Do not construct your own "accepted" manifest to bypass review. `review_required=false`
means that the export was written without a check for an accepted review.

A projection written by the store has `publishes_control=false`. For each artifact its
`format_mappings` list `lossy_fields` and `screph_sidecar_required`. TUM, KITTI, PCD and
nav_msgs projections lose review state and covariance or uncertainty.
The TUM, KITTI and PCD sidecars do not restore these values: `covariance_preserved_in_sidecar`
and `uncertainty_preserved_in_sidecar` only show that the source rows had them. A KITTI pose
file and its sidecar also contain no timestamps. Keep the sidecar, the provenance
and the artifact named in `source_artifact_ref`. The name of an external format does not
prove that a particular consumer reads the file correctly.

## Order of the offline program

1. Resolve only permitted owner refs inside the issued immutable root. Before decoding,
   check the actual size and SHA-256 of each artifact and sidecar, the schema version,
   the run/source/sensor identity and the expected review.
2. For metric pose, depth, map and point cloud data, check the declared `frame_id`,
   timestamp policy and clock, transform snapshot and units. Compare data only with
   a compatible reference. A source path or a time entered by a user does not confirm them.
   Check these values in the source artifact too, because the store exporters fill gaps:
   - a missing `transform_ref` becomes the transform tree of the run or
     `calibration/transform_tree.json`;
   - the timestamp policy of trajectories and point clouds is always `source_timestamp`
     or, for KITTI, `source_timestamp_sidecar`; a missing policy of a map becomes
     `source_timestamp`;
   - in trajectories a missing `frame_id` becomes `map`, a missing position coordinate
     becomes 0, and a missing quaternion component takes its identity value.
3. Decode according to the declared format. Keep the occupancy unknown mask separately,
   do not turn depth zeros into free space, do not declare a relative scale to be metres.
   Report nonfinite, missing and out-of-range values as issues.
4. Form a report with hashes, counts, validation issues and input versions,
   not "robot ready". `evo_evaluation` in the Ground metrics report only shows whether an external
   evaluator is declared. Its `metrics` are always empty: no trajectory evaluation was performed.

## Existing read-only validators

`screen_selector.cv.ground_robotics.adapters.ros2_readonly` contains
`Ros2ReadonlyAdapterContract` and `ROS2_PROHIBITED_CAPABILITIES`. The contract fields are:

- `adapter_id`: a nonempty identifier;
- `capabilities`: only `read_bag`, `subscribe_sensor`, `subscribe_tf`, `subscribe_map`,
  `subscribe_diagnostics` and `read_service_snapshot`; an unknown or control capability is rejected;
- `forbidden_capabilities`: every value of `ROS2_PROHIBITED_CAPABILITIES`;
- `topic_allowlist`, `service_allowlist`, `action_allowlist`: rows with the exact endpoint
  `name` and the exact `message_type`; an empty allowlist permits nothing;
- `side_effects`: only `none`; `from_dict` also reads a missing value as `none`.

The contract also rejects allowlisted names that contain a fragment prohibited for that endpoint
type: for example `cmd_vel`, `motor` or `actuator` in a topic, `clear_costmap` or `lifecycle`
in a service, `navigate_to_pose` in an action.
The lists of fragments are not complete, and requests are not compared with `capabilities`.
A passed check therefore does not prove that an endpoint is read-only.

Example of a check without a network call:

```python
from screen_selector.cv.ground_robotics.adapters.ros2_readonly import Ros2ReadonlyAdapterContract
from screen_selector.cv.ground_robotics.adapters.nav2_readonly import validate_nav2_readonly_request

# Both mappings come from the owner. The request has service, message_type and evidence_ref.
contract = Ros2ReadonlyAdapterContract.from_dict(owner_contract_payload)
contract.validate_contract()
decision = validate_nav2_readonly_request(contract, owner_snapshot_request)
decision.require_allowed()
# Only the permission of the passed read-only request is checked; there is no ROS call here.
```

An invalid contract raises `ValueError`. A rejected request returns a decision with
`allowed=False` and a `code`; `require_allowed()` turns it into `ValueError`.

The Nav2 validator accepts only the types `nav2_msgs/srv/GetCostmap` and
`nav2_msgs/srv/GetCostmap_Request`. The service and type must exactly match a row of the service
allowlist. A missing `message_type` is read as `nav2_msgs/srv/GetCostmap`.
The request also needs a nonempty `evidence_ref` to the request/response metadata.
The presence of a ref does not check the bytes behind it.

Do not extend the allowlist on the basis of the skill text, do not start discovery that needs
access to all endpoints, and do not bypass a prohibition through an alias endpoint.
`cmd_vel`, actuator/motor, navigation actions and lifecycle/map mutations
do not become read-only because of the chosen Code role or `full_access`.

## Owner gates and checks

When the store writes an export manifest, `export_projection.py` computes the size and SHA-256
of each artifact and sidecar and records them. It compares them with expected values only
if the artifact row already contains such values. A metric export must have nonempty
`frame_id`, `timestamp_policy` and `transform_ref`; the file behind `transform_ref` is not opened.
The guard checks metadata and integrity, not physical calibration.

For a Nav2 export, `map_pointcloud_codecs.py` admits only a map policy that preserves unknown.
The export writes YAML and a sidecar without the map image; do not treat it as a real map backend.
The types, validators and Protocol can be imported from the sources while the mode is deferred.

Independent negative cases: wrong `message_type`, empty `evidence_ref`, forbidden
capability or endpoint, artifact mutation, wrong expected size or hash, missing transform,
frame or time provenance. Check the current contract before reading data and before
publishing the report. Do not change an input artifact so that a check passes.
These checks do not mean ROS transport qualification, a real Nav2 query,
equipment control, a safe path or LLM effectiveness.

## Format sources and consumer limitations

Before choosing a consumer, check the message fields against
[CameraInfo 5.3.0](https://github.com/ros2/common_interfaces/blob/5.3.0/sensor_msgs/msg/CameraInfo.msg),
[OccupancyGrid 5.3.0](https://github.com/ros2/common_interfaces/blob/5.3.0/nav_msgs/msg/OccupancyGrid.msg)
and [MapMetaData 5.3.0](https://github.com/ros2/common_interfaces/blob/5.3.0/nav_msgs/msg/MapMetaData.msg).
Message fields do not prove transport or device readiness.

[Nav2 StaticLayer 1.1.20](https://github.com/ros-navigation/navigation2/blob/1.1.20/nav2_costmap_2d/plugins/static_layer.cpp)
does not take the origin orientation into account in `processMap`. Do not present a typed pose
with yaw as a verified import of a rotated map. State this limitation in the report; it is not
a reason to change the read-only allowlist or run Nav2.
