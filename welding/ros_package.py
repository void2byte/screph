"""Export-only ROS 2 adapter. ROS imports exist only in the generated program."""
import hashlib
import textwrap


def package_files(observations: bytes) -> dict[str, bytes]:
    digest = hashlib.sha256(observations).hexdigest()
    node = textwrap.dedent('''\
        """Publish one reviewed image snapshot, retained for inspection; no robot commands."""
        import hashlib
        import json
        from pathlib import Path

        import rclpy
        from rclpy.node import Node
        from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
        from ament_index_python.packages import get_package_share_directory
        from std_msgs.msg import String

        EXPECTED_SHA256 = "__DIGEST__"

        def load_observations(path):
            raw = Path(path).read_bytes()
            if hashlib.sha256(raw).hexdigest() != EXPECTED_SHA256:
                raise ValueError("Snapshot changed; review and export again in Screph")
            payload = json.loads(raw)
            if (payload.get("schema") != "screph.welding.observations"
                    or payload.get("version") != 1
                    or payload.get("coordinate_space") != "source_image_px"
                    or payload.get("kind") != "reviewed_image_snapshot"
                    or not payload.get("accepted")):
                raise ValueError("Unsupported pixel observation contract")
            return raw.decode("utf-8")

        def main(args=None):
            path = Path(get_package_share_directory("screph_welding_review")) / "observations.json"
            data = load_observations(path)
            rclpy.init(args=args)
            node = Node("screph_welding_review")
            try:
                qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                 durability=DurabilityPolicy.TRANSIENT_LOCAL)
                publisher = node.create_publisher(String, "screph/welding/reviewed_pixels", qos)
                message = String()
                message.data = data
                publisher.publish(message)
                node.get_logger().info("Saved reviewed pixel snapshot; no live inference or robot motion")
                rclpy.spin(node)
            except KeyboardInterrupt:
                pass
            finally:
                node.destroy_node()
                rclpy.shutdown()

        if __name__ == "__main__":
            main()
        ''').replace("__DIGEST__", digest)
    setup = textwrap.dedent('''\
        from setuptools import setup
        setup(
            name="screph_welding_review", version="0.1.0", packages=["screph_welding_review"],
            data_files=[
                ("share/ament_index/resource_index/packages", ["resource/screph_welding_review"]),
                ("share/screph_welding_review", ["package.xml", "observations.json"]),
            ],
            install_requires=["setuptools"], zip_safe=False,
            entry_points={"console_scripts": ["reviewed_pixels = screph_welding_review.node:main"]},
        )
        ''')
    manifest = '''<?xml version="1.0"?>
<package format="3">
  <name>screph_welding_review</name><version>0.1.0</version>
  <description>Saved reviewed welding observations in source image pixels.</description>
  <maintainer email="owner@example.invalid">Project owner</maintainer>
  <license>LicenseRef-Project-Owner</license>
  <buildtool_depend>ament_python</buildtool_depend>
  <exec_depend>rclpy</exec_depend><exec_depend>std_msgs</exec_depend>
  <exec_depend>ament_index_python</exec_depend>
  <export><build_type>ament_python</build_type></export>
</package>
'''
    prefix = "ros2_ws/src/screph_welding_review/"
    return {prefix + name: data if isinstance(data, bytes) else data.encode("utf-8") for name, data in {
        "screph_welding_review/__init__.py": "",
        "screph_welding_review/node.py": node,
        "observations.json": observations,
        "resource/screph_welding_review": "",
        "setup.py": setup,
        "setup.cfg": "[develop]\nscript_dir=$base/lib/screph_welding_review\n[install]\ninstall_scripts=$base/lib/screph_welding_review\n",
        "package.xml": manifest,
    }.items()}
