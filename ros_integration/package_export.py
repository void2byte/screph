"""Pure finite ament_python material plan from an already verified CV delivery."""
from __future__ import annotations

import hashlib
from importlib.resources import files as resource_files
import json
import re

from .settings_schema import RosConfig
from .node_input import configured_input, input_digest


def _json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def materialize_ros_package_files(*, delivery, sources: dict[str, bytes],
                                  selected_subject_ids: tuple[str, ...], config: RosConfig,
                                  package_name: str = "screph_cv_node",
                                  default_subject_id: str | None = None) -> dict[str, bytes]:
    """No writes, ROS imports, model calls or project-path selection occur here."""
    if not isinstance(config, RosConfig) or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", package_name):
        raise ValueError("Invalid ROS package configuration")
    if delivery.mode != "code":
        raise ValueError("ROS package requires saved CV source delivery")
    selected = tuple(selected_subject_ids)
    if not selected or len(selected) != len(set(selected)):
        raise ValueError("Select unique exact CV subject IDs")
    if default_subject_id is not None and default_subject_id not in selected:
        raise ValueError("Default CV subject must be explicitly included in selected subjects")
    expected = {item.target_ref: item for item in delivery.files}
    if set(sources) != set(expected) or not sources or len(sources) > 512:
        raise ValueError("CV source inventory mismatch")
    total = 0
    for name, data in sources.items():
        if (not name.startswith("cv_methods/") or any(part in {"", ".", ".."} for part in name.split("/"))
                or "\\" in name or ":" in name or not isinstance(data, bytes)):
            raise ValueError("Invalid CV source path or bytes")
        item = expected[name]
        total += len(data)
        if (len(data) != item.size_bytes or hashlib.sha256(data).hexdigest() != item.sha256
                or total > 64 * 1024 * 1024):
            raise ValueError("CV source identity mismatch")
    subjects = {}
    index = delivery.index
    for identity in selected:
        matches = [row for row in index["subjects"] if row["subject_id"] == identity]
        if len(matches) != 1:
            raise ValueError("Unknown or ambiguous saved CV subject")
        item = matches[0]
        manifest = json.loads(sources[item["manifest_ref"]])
        if manifest.get("subject_id") != identity:
            raise ValueError("CV manifest subject mismatch")
        if manifest.get("draft") is not False:
            raise ValueError("ROS package requires a saved executable CV subject, not a draft")
        if identity.startswith("run:") and manifest["input"].get("run_id") != identity[4:]:
            raise ValueError("CV manifest run mismatch")
        outputs = manifest["outputs"]
        if not outputs or any(row["kind"] not in {"image", "mask", "contours"} for row in outputs):
            raise ValueError("Unsupported portable ROS output kind")
        if len({row["key"] for row in outputs}) != len(outputs):
            raise ValueError("Ambiguous output keys")
        subjects[identity] = {"entrypoint": item["entrypoint"], "input": manifest["input"], "outputs": outputs,
                              "methods": list(dict.fromkeys(row["method_id"] for row in manifest.get("source_map", [])
                                                            if row.get("method_id")))}
    base = f"src/{package_name}"
    module = f"{base}/{package_name}"
    result = {f"{module}/{name}": data for name, data in sources.items()}
    resources = resource_files("ros_integration.package_templates")
    for name in ("node", "processing", "result_codec", "open_screph", "source_reader"):
        result[f"{module}/{name}.py"] = resources.joinpath(name + ".py.txt").read_bytes()
    from runtime.native_payload import payload_files
    native = payload_files("ros-export")
    if native is None:
        result[f"{module}/input_contract.py"] = resource_files("ros_integration").joinpath("node_input.py").read_bytes()
    else:
        expected_native = {"input_contract.cpython-312-x86_64-linux-gnu.so"}
        if set(native) != expected_native or any(not isinstance(data, bytes) for data in native.values()):
            raise ValueError("Invalid ROS native dependency inventory")
        if any(not data.startswith(b"\x7fELF") for data in native.values()):
            raise ValueError("ROS native dependency is not an ELF module")
        if sum(map(len, native.values())) > 48 * 1024 * 1024:
            raise ValueError("ROS native dependency budget exceeded")
        result.update({f"{module}/{name}": data for name, data in native.items()})
    # Use the same reviewed, source-delivered adapter and license as Code's skill.
    from .export import _skill_files
    skill = _skill_files()
    result[f"{module}/ros_image.py"] = skill[".agents/skills/ros2-codegen/assets/ros_image.py.txt"]
    result[f"{base}/LICENSE"] = skill[".agents/skills/ros2-codegen/assets/COPYING.txt"]
    ros = {name: getattr(config, name) for name in ("input_topic", "image_topic", "result_topic", "qos", "output_qos", "domain_id")}
    manifest = {"schema": "screph.ros.python-package.v1", "package_name": package_name,
                "project_id": index["project_id"], "canonical_sha256": index["canonical_sha256"],
                "generation_id": index["generation_id"], "subjects": subjects,
                "default_subject_id": (default_subject_id if default_subject_id is not None else
                                       selected[0] if len(selected) == 1 else ""), "ros": ros,
                "node_input": configured_input(config), "node_input_sha256": input_digest(configured_input(config)),
                "cv_files": {name: hashlib.sha256(data).hexdigest() for name, data in sources.items()}}
    result[f"{module}/package_manifest.json"] = _json(manifest)
    result[f"{module}/__init__.py"] = b'"""Generated standalone ROS CV program."""\n'
    if native is not None:
        from runtime.native_payload import ABI_GUARD_SOURCE
        result[f"{module}/__init__.py"] += ABI_GUARD_SOURCE
        manifest["native_runtime"] = {"implementation": "cpython", "python": "3.12", "platform": "linux", "machine": "x86_64"}
        manifest["native_files"] = {name: hashlib.sha256(data).hexdigest() for name, data in native.items()}
        result[f"{module}/package_manifest.json"] = _json(manifest)
    result[f"{base}/resource/{package_name}"] = b""
    result[f"{base}/setup.cfg"] = f"[develop]\nscript_dir=$base/lib/{package_name}\n[install]\ninstall_scripts=$base/lib/{package_name}\n".encode()
    result[f"{base}/setup.py"] = (
        "from setuptools import find_packages, setup\n"
        "from glob import glob\n"
        f"package_name = {package_name!r}\n"
        "setup(name=package_name, version='0.1.0', packages=find_packages(),\n"
        " package_data={'': ['*.json', '*.txt', '*.so']},\n"
        " data_files=[('share/ament_index/resource_index/packages', ['resource/' + package_name]),\n"
        " ('share/' + package_name, ['package.xml', 'LICENSE', 'THIRD_PARTY_NOTICES.md']),\n"
        " ('share/' + package_name + '/launch', glob('launch/*.launch.py')),\n"
        " ('share/' + package_name + '/config', glob('config/*.yaml'))],\n"
        " install_requires=['setuptools'], zip_safe=False, license='AGPL-3.0-only',\n"
        " description='Exact saved Screph CV source with a standalone ROS 2 node',\n"
        " maintainer='Project author', maintainer_email='author@example.invalid',\n"
        f" entry_points={{'console_scripts': ['cv_node = {package_name}.node:main',\n"
        f" 'open_screph = {package_name}.open_screph:main']}})\n"
    ).encode()
    result[f"{base}/package.xml"] = (
        '<?xml version="1.0"?>\n<package format="3">\n'
        f'  <name>{package_name}</name><version>0.1.0</version>\n'
        '  <description>Exact saved CV processing for ROS 2</description>\n'
        '  <maintainer email="author@example.invalid">Project author</maintainer>\n'
        '  <license>AGPL-3.0-only</license>\n  <buildtool_depend>ament_python</buildtool_depend>\n'
        + ''.join(f'  <exec_depend>{dependency}</exec_depend>\n' for dependency in (
            'rclpy', 'rcl_interfaces', 'sensor_msgs', 'std_msgs', 'std_srvs', 'launch', 'launch_ros',
            'ament_index_python', 'python3-numpy', 'python3-opencv'))
        + '  <export><build_type>ament_python</build_type></export>\n</package>\n'
    ).encode()
    node_input = manifest["node_input"]
    params = {"subject_id": manifest["default_subject_id"], "input_topic": "",
              "result_topic": config.result_topic, "image_topic": config.image_topic,
              "input_qos": "", "output_qos": config.output_qos,
              "input_config": json.dumps(node_input, ensure_ascii=False, separators=(",", ":"))}
    # JSON is a YAML subset and handles arbitrary saved subject strings safely.
    result[f"{base}/config/ros.yaml"] = _json({"/**": {"ros__parameters": params}})
    result[f"{base}/launch/cv.launch.py"] = (
        "from launch import LaunchDescription\n"
        "from launch.actions import DeclareLaunchArgument, SetEnvironmentVariable\n"
        "from launch.substitutions import LaunchConfiguration\n"
        "from launch_ros.actions import Node\n\n"
        "from launch_ros.parameter_descriptions import ParameterValue\n\n"
        "def generate_launch_description():\n"
        "    return LaunchDescription([\n"
        + ''.join(f"        DeclareLaunchArgument({key!r}, default_value={str(value)!r}),\n"
                  for key, value in {**params, "domain_id": config.domain_id}.items())
        + "        SetEnvironmentVariable('ROS_DOMAIN_ID', LaunchConfiguration('domain_id')),\n"
        f"        Node(package={package_name!r}, executable='cv_node', output='screen', parameters=[{{\n"
        + ''.join(f"            {key!r}: ParameterValue(LaunchConfiguration({key!r}), value_type=str),\n" for key in params)
        + "        }]),\n    ])\n"
    ).encode()
    result[f"{base}/launch/author.launch.py"] = (
        "from launch import LaunchDescription\n"
        "from launch.actions import DeclareLaunchArgument, ExecuteProcess\n"
        "from launch.substitutions import LaunchConfiguration, PathJoinSubstitution\n"
        "from launch_ros.substitutions import ExecutableInPackage\n\n"
        "def generate_launch_description():\n"
        "    return LaunchDescription([DeclareLaunchArgument('profile'),\n"
        f"        ExecuteProcess(cmd=[ExecutableInPackage(package={package_name!r}, executable='open_screph'),\n"
        "                            '--profile', LaunchConfiguration('profile')], output='screen', shell=False)])\n"
    ).encode()
    result[f"{base}/THIRD_PARTY_NOTICES.md"] = (
        "# Source and runtime dependencies\n\nGenerated Screph adapter and first-party CV implementation: AGPL-3.0-only; see LICENSE.\n"
        "No ROS, NumPy or OpenCV binary is bundled. Install compatible ROS distribution packages and the CV requirements in the target environment.\n"
        "ROS packages retain their own licenses; NumPy and OpenCV distributions include their own license/notice files and native dependencies.\n"
        "Record exact versions and qualification results before distributing a binary environment.\n"
    ).encode()
    result[f"{base}/test/test_contract.py"] = (
        f"from {package_name}.node import verified_manifest\n\n"
        "def test_frozen_cv_inventory():\n"
        "    manifest, digest = verified_manifest()\n"
        "    assert len(digest) == 64 and manifest['subjects']\n"
        "    for subject in manifest['subjects'].values():\n"
        "        assert subject['input']['shape'] and subject['outputs']\n"
    ).encode()
    table = "\n".join(f"| `{identity}` | {', '.join(row['methods'])} | `{row['entrypoint']}` |" for identity, row in subjects.items())
    result["ROS_PACKAGE.md"] = (
        f"# ROS 2: {package_name}\n\n"
        "Пакет содержит точную сохранённую CV-поставку. Программа не требует Screph GUI или модели.\n"
        f"Сохранённый выбор по умолчанию: `{manifest['default_subject_id'] or 'не выбран'}`. Первый или последний расчёт не подставляется.\n\n"
        "| subject_id | Операции | Вызов |\n| --- | --- | --- |\n" + table + "\n\n"
        f"`colcon build --packages-select {package_name}` (Windows: также `--merge-install`).\n"
        "Загрузите setup целевой ROS-среды и install/local_setup вашей сборки.\n"
        f"`ros2 run {package_name} cv_node`\n"
        f"`ros2 launch {package_name} cv.launch.py domain_id:={config.domain_id}`\n\n"
        "Чтобы выбрать другой сохранённый расчёт (или если выбор по умолчанию отсутствует), добавьте "
        "`--ros-args -p subject_id:=<ID>` к run либо `subject_id:=<ID>` к launch.\n"
        "Параметры: input_topic, result_topic, image_topic (префикс image/mask ports), input_qos/output_qos (sensor_data/reliable).\n"
        "Сохранённый domain_id действует и при ros2 run; явный ROS_DOMAIN_ID окружения имеет приоритет. Launch принимает domain_id.\n"
        f"Вход программы: `{node_input['mode']}`; точный контракт — node_input в package_manifest.json и input_config в config/ros.yaml.\n"
        "По умолчанию ros_interface ждёт Image на логическом относительном порту image, без выбранного физического источника.\n"
        f"Подключите издателя при запуске: `ros2 run {package_name} cv_node --ros-args -r image:=/camera/image_raw`.\n"
        "ros_topic принимает Image или CompressedImage; camera — индекс/путь устройства; image_file/image_folder/video_file — файлы; network_stream — RTSP/HTTP(S).\n"
        "Пути и устройства относятся к целевой машине; сами изображения и видео не копируются. Для переноса задайте целевой path явно.\n"
        "Папка: лексикографический порядок имён, без пропуска кадров; repeat включается явно. Файл/видео завершаются на EOF.\n"
        "Секретные URL передавайте через url_env; URL с логином, query или fragment в экспорт не принимаются.\n"
        "Входной Image декодируется без resize; shape и ROI определяет сохранённая схема.\n"
        "JSON std_msgs/String: screph.ros.cv-result.v1, исходный header/hash, project/run identity и именованные ports.\n"
        "Contours сохраняют точки/dtype/shape; image/mask публикуются как Image, topic/hash/shape указаны в JSON.\n"
        "Координаты остаются в объявленном пространстве; roi_offset применяется потребителем ровно один раз при переводе в source pixels.\n"
        "Отсутствующий, пустой и ошибочный результат различаются. Семантика задачи (число деталей, ориентация, команда роботу) принадлежит вашей программе.\n"
        "Один worker и один newest-frame слот; лишние pending кадры заменяются. ~/status возвращает счётчики, ~/stop блокирует публикацию.\n"
        "Stop не прерывает native CV посередине; ~/shutdown завершает узел после активного расчёта. Никакие результаты после Stop не публикуются.\n"
        "При ошибке входного кадра результат не публикуется, растёт errors; ошибка вычисления публикуется status=error без ports.\n\n"
        f"`ros2 run {package_name} open_screph --profile <local.json>` или `ros2 launch {package_name} author.launch.py profile:=<local.json>`.\n"
        "Локальный профиль: {\"schema\":\"screph.ros.author-launch.v1\",\"executable\":\"Screph\",\"arguments\":[]}.\n"
        "Путь к Screph не включён в экспорт. Профиль запускает отдельную установленную программу без shell и без несуществующего --project.\n"
        "Перед выпуском заполните сведения об авторе в package.xml/setup.py; квалифицируйте целевые ABI, ROS build/run, QoS, outputs и shutdown.\n"
    ).encode("utf-8")
    if len(result) > 600 or sum(map(len, result.values())) > 70 * 1024 * 1024:
        raise ValueError("ROS package material budget exceeded")
    result["ROS_PACKAGE.json"] = _json({"schema": "screph.ros.package-materials.v1", "package_name": package_name,
        "project_id": index["project_id"], "canonical_sha256": index["canonical_sha256"],
        "selected_subject_ids": selected, "verification_status": "not_verified",
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(result.items())}})
    return result
