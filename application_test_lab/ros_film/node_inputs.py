"""Visible ROS program input choices; only the final topic is executed."""

from ros_integration.node_input import SCHEMA


def topic_input():
    return dict(schema=SCHEMA, mode="ros_topic", topic="/screph/ros_film/input",
                message_type="sensor_msgs/msg/Image", qos="reliable")


def configure_topic(navigation):
    ex, widget = navigation.ex, navigation.ros.node_input
    yield from navigation.actions.choose(widget.mode, "ros_topic")
    yield from navigation.edit(widget.location, topic_input()["topic"])
    if widget.message_type.currentData() != "sensor_msgs/msg/Image":
        yield from navigation.actions.choose(widget.message_type, "sensor_msgs/msg/Image")
    if widget.qos.currentData() != "reliable":
        yield from navigation.actions.choose(widget.qos, "reliable")
    if widget.get_input() != topic_input():
        raise AssertionError("The native node input differs from the teaching publisher")


def inspect_node_inputs(navigation):
    ex, widget = navigation.ex, navigation.ros.node_input
    modes = [widget.mode.itemData(index) for index in range(widget.mode.count())]
    expected = {"ros_interface", "ros_topic", "camera", "image_file", "image_folder",
                "video_file", "network_stream"}
    if set(modes) != expected:
        raise AssertionError("The ROS input editor does not expose the authored source choices")
    demonstrations = []
    yield from navigation.actions.choose(widget.mode, "camera")
    if navigation.presenting:
        yield from ex.presentation.point(widget.device)
    demonstrations.append(dict(mode="camera", acquired=False))
    yield from navigation.actions.choose(widget.mode, "image_folder")
    yield from navigation.edit(widget.location, navigation.parts.inputs[0].path.parent)
    demonstrations.append(dict(mode="image_folder", configuration=widget.get_input(), acquired=False))
    yield from navigation.actions.choose(widget.mode, "network_stream")
    yield from navigation.edit(widget.location, "rtsp://camera.example/stream")
    demonstrations.append(dict(mode="network_stream", configuration=widget.get_input(), acquired=False))
    yield from navigation.actions.choose(widget.mode, "ros_interface")
    yield from navigation.edit(widget.location, "image")
    if navigation.presenting:
        yield from ex.presentation.point(widget.note)
    demonstrations.append(dict(mode="ros_interface", configuration=widget.get_input(), acquired=False))
    yield from configure_topic(navigation)
    from ros_integration.settings_schema import read_config
    saved_config = read_config(ex.selector.settings_manager)
    saved = saved_config.node_input
    domain = ex.parameters["domain_id"]
    if (saved != topic_input() or navigation.ros.service.config.node_input != saved
            or saved_config.domain_id != domain or navigation.ros.service.config.domain_id != domain):
        raise AssertionError("The exported node input draft is not the admitted saved ROS topic")
    evidence = dict(owner="ROS settings / RosNodeInputWidget", available_modes=modes,
        demonstrated=demonstrations, selected=widget.get_input(), saved_draft=saved,
        domain_id=domain, source_acquisition="ros_topic_only", capture_is_input_authority=False)
    ex.final_evidence["ros_node_input"] = evidence
    return [evidence]
