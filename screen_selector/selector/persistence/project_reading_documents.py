"""Readable views of declared project inputs; never a second project authority."""

from __future__ import annotations

import json
from urllib.parse import quote

from ide_interaction.agent_handoff_v2.readable_documents import render_json_markdown

DOCUMENT_NAMES = ("PROJECT.md", "CV_METHODS.md", "ENVIRONMENT.md", "FILES.md", "START_HERE.md")


def build_project_reading_documents(paths, declared_files) -> dict[str, bytes]:
    from .project_python_environment_adapter import load_project_python_environment

    with paths.source_project_path.open("rb") as stream:
        canonical = stream.read(32 * 1024 * 1024 + 1)
    if len(canonical) > 32 * 1024 * 1024:
        raise ValueError("Canonical project exceeds the readable document input budget")
    source_ref = paths.source_project_path.relative_to(paths.result_root).as_posix()
    documents = {
        "PROJECT.md": render_json_markdown(
            canonical,
            source_ref=source_ref,
            title_key="canonical.json",
            document_ref="PROJECT.md",
            max_bytes=16 * 1024 * 1024,
        ),
    }
    documents["CV_METHODS.md"] = _cv_reading_document(paths, canonical)
    target = json.loads(canonical).get("platform_target")
    if target:
        from mode_plugins.project_target import validate_target_state
        active = validate_target_state(target)["active"]
        documents["PROJECT.md"] += (
            "\n\n## Целевая платформа\n\n"
            "Сохранённый выбор платформы обязателен для конечной программы и кодового агента. "
            "Используйте точную выбранную платформу и инструкции; недоступный стек требует "
            "явного решения пользователя. Подготовка материалов не подтверждает исполнение на оборудовании.\n\n"
            + "```json\n" + json.dumps(active, ensure_ascii=False, indent=2) + "\n```\n"
        ).encode("utf-8")
    documents["PROJECT.md"] += (
        "\n\n## Настроенные схемы обработки\n\n"
        "[Режим передачи, исходники, параметры и проверка результата](CV_METHODS.md). "
        "Учитывайте выбранный режим перед изменением программы.\n"
    ).encode("utf-8")
    try:
        environment = load_project_python_environment(paths.result_root)
    except (OSError, ValueError, RuntimeError) as exc:
        environment = None
        documents["ENVIRONMENT.md"] = (
            "# Окружение проекта\n\nСостояние: не проверено. Контракт окружения недоступен или некорректен.\n\n"
            + str(exc).replace("<", "&lt;").replace(">", "&gt;")
            + "\n"
        ).encode("utf-8")
    if environment:
        data = environment.contract_path.read_bytes()
        observation = f"Текущее состояние: **{environment.payload['status']}**. Ниже — сохранённый контракт; его прежний статус не подтверждает готовность после изменения зависимостей.\n\n"
        documents["ENVIRONMENT.md"] = observation.encode(
            "utf-8"
        ) + render_json_markdown(
            data,
            source_ref=".screph/python-environment.json",
            title_key="python_environment_contract",
            document_ref="ENVIRONMENT.md",
            max_bytes=16 * 1024 * 1024,
        )
    files = [
        "# Файлы проекта",
        "",
        f"Канонический исходный проект: [JSON]({quote(source_ref)}).",
        "",
        "Генерируемые файлы обновляются только при совпадении с сохранённой контрольной суммой. Изменённые и чужие файлы сохраняются.",
        "",
    ]
    for name in sorted(
        set(declared_files) | set(documents) | {"FILES.md", "START_HERE.md"}
    ):
        label = name.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
        files.append(f"- [{label}]({quote(name)}): объявленный выходной файл проекта.")
    documents["FILES.md"] = ("\n".join(files) + "\n").encode("utf-8")
    start = [
        "# START_HERE",
        "",
        "1. [Проект, данные и требования](PROJECT.md).",
        "2. [Файлы и правила обновления](FILES.md).",
        "3. [Настроенные схемы обработки и обязательный режим их использования](CV_METHODS.md).",
    ]
    if "ENVIRONMENT.md" in documents:
        start.append(
            "4. [Фактическое состояние окружения и команда запуска](ENVIRONMENT.md)."
        )
    else:
        start.extend(
            [
                "",
                "Окружение ещё не подготовлено. Документы доступны для чтения; готовность запуска не проверена.",
            ]
        )
    if "main.py" in declared_files:
        start.extend(
            [
                "",
                "Рабочий код: [main.py](main.py). Сохранение проекта сохраняет ручные правки этого файла.",
            ]
        )
    start.extend(
        [
            "",
            "Изображения и их относительные ссылки остаются в проекте. Если агент не умеет просматривать изображения, он может работать с текстом, описаниями и путями. Визуальные выводы в этом случае остаются непроверенными.",
            "",
        ]
    )
    documents["START_HERE.md"] = "\n".join(start).encode("utf-8")
    return documents


def _cv_reading_document(paths, canonical: bytes) -> bytes:
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile
    from .cv_code_delivery import load_cv_project_delivery

    profile = project_cv_delivery_profile(json.loads(canonical))
    lines = ["# Схемы обработки проекта", ""]
    if profile.mode == "parameters":
        lines.extend([
            "Режим передачи: **Параметры**.", "",
            "Настройки операций и схем находятся в каноническом проекте и объявленных CV-артефактах. "
            "Кодовый агент реализует обработку по этим параметрам. Генерируемые Python-модули CV "
            "не входят в текущую передачу.", "",
            "Сохранившийся вручную изменённый код принадлежит пользователю; он не считается "
            "актуальной поставкой CV после переключения режима.",
        ])
    else:
        delivery = load_cv_project_delivery(paths.source_project_path)
        lines.extend([
            "Режим передачи: **Код**.", "",
            "Используйте переданные функции и их полные исходники. Параметры в исходном проекте "
            "остаются данными редактирования схемы; не восстанавливайте по ним вторую реализацию алгоритмов.",
            "", "Индекс точной генерации: [cv_delivery.json](cv_delivery.json).",
            "", f"Генерация: `{delivery.index['generation_id']}`.", "",
            "Функции доступны через `from cv_methods import CV_METHODS`; "
            "вызов `CV_METHODS[subject_id](image)` принимает изображение с геометрией, типом и порядком "
            "каналов из manifest.json выбранной схемы. Не подавайте результат обработки повторно вместо исходного изображения.",
            "", "## Настроенные схемы", "",
        ])
        for item in delivery.index["subjects"]:
            label = str(item["subject_id"]).replace("`", "\\`").replace("\n", " ")
            lines.append(f"- `{label}`: `{item['entrypoint']}`; [контракт]({quote(item['manifest_ref'])}).")
        if not delivery.index["subjects"]:
            lines.append("В сохранённом проекте нет применённых схем обработки. Режим «Код» выбран; исполняемых схем пока нет.")
        lines.extend(["", "## Зависимости", ""])
        lines.extend(f"- `{requirement}`" for requirement in delivery.index["requirements"])
        lines.extend([
            "", "## Проверка и ручные изменения", "",
            "Состояние этой поставки: **не проверено**. Генерация исходников не означает совпадения результатов. "
            "В панели компьютерного зрения можно открыть исходники и сравнить исполнение на зафиксированных входных изображениях. "
            "После правок сравнивайте именно изменённые файлы в том же окружении; отчёт другой генерации "
            "не подтверждает эту поставку.", "",
            "При повторном сохранении обновляются только неизменённые генерируемые файлы. "
            "Конфликт с правками требует решения пользователя; не подменяйте его переходом к параметрам.",
            "", "## Полные исходники и служебные файлы", "",
        ])
        for item in delivery.files:
            lines.append(f"- [{item.target_ref}]({quote(item.target_ref)}): `{item.sha256}`.")
    return ("\n".join(lines) + "\n").encode("utf-8")
