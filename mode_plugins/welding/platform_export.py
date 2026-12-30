"""Atomic, target-bound delivery of reviewed evidence, not machine poses."""
from dataclasses import asdict
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from mode_plugins.platforms import normalize_selection
from mode_plugins.project_target import describe_target
from .model import Review, from_dict


def _json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def bundle_files(review: Review, selection: dict) -> dict[str, bytes]:
    # Reuse the strict durable review contract for calls outside the Qt surface.
    review = from_dict(json.loads(_json(review.to_dict())))
    selection = normalize_selection(selection)
    target = describe_target("industrial", "welding", selection)
    accepted = [asdict(candidate) for candidate in review.candidates if candidate.status == "accepted"]
    if not accepted:
        raise ValueError("welding_export_requires_accepted_candidates")
    observations = _json({
        "schema": "screph.welding.observations", "version": 1,
        "kind": "reviewed_image_snapshot", "coordinate_space": "source_image_px",
        "source": asdict(review.source), "review_revision": review.revision,
        "target": target, "accepted": accepted,
    })
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("id", "start_x_px", "start_y_px", "end_x_px", "end_y_px", "gap_image_px", "origin"))
    for item in accepted:
        writer.writerow((item["id"], *item["start"], *item["end"], item["gap_image_px"], item["origin"]))
    missing = "\n".join("- " + item for item in target["requirements"])
    readme = f"""# Подготовка сварочных работ для {target['title']}

1. В Screph проверены и приняты {len(accepted)} линии. `review.json` хранит полную проверку;
   `observations.json` и `accepted.csv` содержат только принятые линии.
2. Координаты — `source_image_px`; начало, направление и прямоугольник исходника
   зафиксированы в `source`. Это сохранённый снимок, без изображения и без времени
   физического захвата. Для нового кадра выполните распознавание и проверку заново.
3. `target.json` — точная цель проекта и требования пользователя. Передайте эту папку
   в Code. Агент должен сначала запросить недостающие сведения:

{missing}

4. {target['guidance']}
5. После подготовки адаптера проверьте систему координат, достижимость, коллизии
   и процесс в целевой среде. Этот пакет не содержит готовых поз робота или команд сварки.

Документация среды: {target['docs_url'] or 'указана владельцем проекта'}.
Контроль целостности исходного экспорта: `manifest.json`. Код можно дорабатывать
в Code; данные проверки и цели оставляйте неизменными. Новый экспорт всегда
создаёт новую папку, чтобы сохранить ваши изменения.
"""
    agent = """# Контракт проекта для кодового агента

Начните с README.md, target.json, review.json и observations.json. Выбранная среда
является требованием пользователя. Не заменяйте её другой средой без его указания.
Отделяйте сохранённые наблюдения от live-данных и исполнительных команд.
Пиксельные координаты нельзя переименовывать в миллиметры, метры или robot pose.
Не выдумывайте калибровку, TCP, оснастку, кинематику и параметры сварки.
Получите недостающие сведения, реализуйте адаптер и проверки в целевой среде.
Экспорт и открытие Code не разрешают запуск оборудования.
"""
    files = {"review.json": _json(review.to_dict()), "observations.json": observations,
             "accepted.csv": stream.getvalue().encode("utf-8"), "target.json": _json(target),
             "README.md": readme.encode("utf-8"), "AGENTS.md": agent.encode("utf-8")}
    if target["platform_id"] == "ros2":
        from .ros_package import package_files
        files.update(package_files(observations))
        files["README.md"] += """

## Проверка ROS 2

В отдельной настроенной среде ROS 2 с rclpy, std_msgs, ament_index_python и colcon:

```sh
cd ros2_ws
colcon build --packages-select screph_welding_review
. install/setup.sh
ros2 run screph_welding_review reviewed_pixels
```

В другом терминале той же среды:

```sh
ros2 topic echo /screph/welding/reviewed_pixels std_msgs/msg/String --qos-durability transient_local
```

Узел публикует один сохранённый JSON-снимок с надёжной доставкой и transient-local
durability; остаётся запущенным, чтобы поздний подписчик получил снимок. Он не
считывает камеру, не публикует TF/Pose/Path и не отправляет команды роботу.
Имя темы можно изменить стандартным ROS remap. Перед распространением проекта
заполните владельца и лицензию в package.xml. ROS не устанавливается и не запускается Screph.
""".encode("utf-8")
    files["manifest.json"] = _json({
        "schema": "screph.welding.platform_bundle", "version": 1,
        "target": target, "source_digest": review.source.digest, "review_revision": review.revision,
        "files": {name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
                  for name, data in sorted(files.items())},
    })
    return files


def export_bundle(path, review, selection, checkpoint=lambda: None) -> str:
    """Publish a new directory. Never replace an existing user-authored bundle."""
    checkpoint()
    files = bundle_files(review, selection)
    destination = Path(path).absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("welding_export_destination_exists")
    if not destination.parent.is_dir():
        raise ValueError("welding_export_parent_missing")
    temporary = Path(tempfile.mkdtemp(prefix=".welding-export-", dir=destination.parent))
    output_parent = destination.parent.resolve()
    try:
        for name, data in files.items():
            checkpoint()
            output = temporary / name
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        _publish_directory(temporary, destination, checkpoint)
        return str(destination)
    finally:
        if temporary.exists():
            # This exact directory was created by this function in the verified
            # output parent; never compute cleanup from the destination name.
            if temporary.resolve().parent != output_parent or not temporary.name.startswith(".welding-export-"):
                raise RuntimeError("welding_export_cleanup_outside_parent")
            shutil.rmtree(temporary)


def _publish_directory(temporary, destination, checkpoint):
    # Windows filesystem scanners can briefly deny delete sharing after writes.
    # Retry only that error against the same staging directory and absent target;
    # never remove an existing output or fall back to a non-atomic copy.
    identity = temporary.stat(follow_symlinks=False)
    for attempt in range(26):
        checkpoint()
        current = temporary.stat(follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
            raise RuntimeError("welding_export_staging_changed")
        if destination.exists() or destination.is_symlink():
            raise FileExistsError("welding_export_destination_exists")
        try:
            temporary.rename(destination)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32) or attempt == 25:
                raise
            time.sleep(0.02)


def validate_bundle(path, review, selection) -> None:
    """Recheck immutable delivery inputs before Code receives a published bundle.

    Authored code may change in Code. Review, target and observation bytes must
    still match this export's receipt; a replacement requires a new review/export.
    """
    root = Path(path)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("welding_package_missing")
    root = root.resolve(strict=True)
    expected = bundle_files(review, selection)
    evidence = {"review.json", "observations.json", "target.json", "accepted.csv", "manifest.json"}
    evidence.update(name for name in expected if name.endswith("/observations.json"))
    for name in evidence:
        file = root / name
        data = expected[name]
        if (file.is_symlink() or not file.is_file() or not file.resolve(strict=True).is_relative_to(root)
                or file.stat().st_size != len(data) or file.read_bytes() != data):
            raise ValueError("welding_package_evidence_changed:" + name)
