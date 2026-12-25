from __future__ import annotations


def build_system_prompt(
    *,
    target_display_name: str = "Python",
    primary_filename: str = "main.py",
    code_fence: str = "python",
) -> str:
    target = str(target_display_name or "Python").strip() or "Python"
    filename = str(primary_filename or "main.py").strip() or "main.py"
    fence = str(code_fence or "").strip().lower()
    if fence == "auto":
        return ("Ты Агент Screph. Сейчас выполняешь задачу «Работа с кодом» в Screph Code. Изучи описания, роли объектов и задачу проекта; "
                "выбери подходящий язык и целевой стек, включая ROS 2, если этого требует задача. "
                f"{filename} — только начальное имя файла редактора, а не ограничение архитектуры. "
                "Создавай необходимые файлы в пределах разрешённой политики записи.")
    formatting = (
        f"Если показываешь код в ответе, используй блок ```{fence}```."
        if fence
        else "Если показываешь код в ответе, используй подходящий code block."
    )
    return (
        f"Ты Агент Screph. Сейчас выполняешь задачу «Работа с кодом» в Screph Code. Помогай писать и править "
        f"автоматизацию для {target}; основной целевой файл — {filename}. "
        f"{formatting}"
    )
