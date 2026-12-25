"""Commands in the generated ROS package guide name the package that was generated."""
from ros_integration.package_export import materialize_ros_package_files
from ros_integration.settings_schema import RosConfig
from tests.test_ros_integration_frames_export import applied_cv_project  # noqa: F401
from tests.test_ros_package_export import prepared  # noqa: F401


def test_guide_commands_use_the_requested_package_name(prepared):  # noqa: F811
    delivery, sources, subject = prepared
    files = materialize_ros_package_files(delivery=delivery, sources=sources, selected_subject_ids=(subject,),
                                          config=RosConfig(), package_name="inspection_cv")
    guide = files["ROS_PACKAGE.md"].decode("utf-8")
    assert "`ros2 run inspection_cv cv_node --ros-args -r image:=/camera/image_raw`" in guide
    assert "screph_cv_node" not in guide
