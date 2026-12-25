"""Readable drill-down for each stage of the selected program step."""

from __future__ import annotations

import json

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem

from ..activity import Activity


class ActivityDetails(QTreeWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("programStageDetails")
        self.setColumnCount(2)
        self.setAlternatingRowColors(True)
        self.setWordWrap(True)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.setColumnWidth(0, self.fontMetrics().horizontalAdvance(QCoreApplication.translate(
            "ApplicationMessages",
            "Контрольный кадр №123  ",
        )))
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)

    def titles(self):
        return (self.tr("Разметка"), self.tr("Кадр"), self.tr("Распознавание"),
                self.tr("Решение"), self.tr("Исполнитель"), self.tr("Проверка"))

    def status(self, value):
        return {"unknown": self.tr("Ответ неизвестен"), "blocked": self.tr("Заблокировано"),
                "skipped": self.tr("Без команды"), "accepted": self.tr("Принято"),
                "completed": self.tr("Выполнено"), "confirmed": self.tr("Подтверждено"),
                "unconfirmed": self.tr("Не подтверждено"), "rejected": self.tr("Отклонено"),
                "incomplete": self.tr("Нет итога")}.get(value, "—")

    def labels(self, activity: Activity):
        a = activity
        first = a.observations[0] if a.observations else {}
        frame = first.get("frame")
        proof = [e for e in a.page["events"] if e["phase"] == "verification"]
        decision = self.tr("Команда") if a.intent else self.status(a.result.get("status"))
        return [
            self.tr("В запросе · {n}").format(n=len(a.used)) if a.context.get("elements") else "—",
            "{width} × {height}".format(**frame) if frame else "—",
            self.tr("{ms:.1f} мс").format(ms=first["recognition_ns"] / 1e6) if first else "—",
            decision, self.status(a.receipt.get("status")),
            self.status(proof[-1]["data"]["status"]) if proof else "—",
        ]

    def _row(self, parent, key, value, *, expand=False):
        branch = isinstance(value, dict) or (isinstance(value, list) and any(isinstance(v, dict) for v in value))
        text = str(len(value)) if branch else (value if isinstance(value, str) else json.dumps(
            value, ensure_ascii=False))
        row = QTreeWidgetItem(parent, [str(key), text])
        row.setToolTip(0, str(key))
        row.setToolTip(1, text)
        if branch:
            entries = value.items() if isinstance(value, dict) else enumerate(value, 1)
            for name, child in entries:
                self._row(row, name, child)
            row.setExpanded(expand)

    def show_stage(self, a, stage, element):
        self.clear()
        self.setHeaderLabels([self.tr("Параметр"), self.tr("Значение")])
        if not a:
            return

        def add(key, value, *, expand=False):
            if value is not None:
                self._row(self, key, value, expand=expand)

        first = a.observations[0] if a.observations else {}
        if stage == 0:
            if element:
                add(self.tr("Элемент Canvas"), element["name"])
                add(self.tr("В запросе шага"), self.tr("Да") if element["id"] in a.used else self.tr("Нет"))
                add(self.tr("Метод"), element.get("method"))
                add(self.tr("Границы разметки"), element.get("xywh"))
                add(self.tr("Настройки метода"), element.get("parameters"), expand=True)
                add(self.tr("Объект"), element["id"])
                add(self.tr("Исходные данные · SHA-256"), element.get("source_sha256"))
                add(self.tr("Метод · SHA-256"), element.get("binding_sha256"))
            add(self.tr("Проект"), a.scope[0])
            add(self.tr("Версии"), a.page["versions"])
        elif stage == 1:
            add(self.tr("Источник"), a.binding.get("source_id"))
            add(self.tr("Кадр до решения"), first.get("frame"), expand=True)
        elif stage == 2:
            add(self.tr("Обработчик"), a.context.get("recognize"))
            add(self.tr("Результат"), first.get("values"), expand=True)
            add(self.tr("Запрос"), first.get("request"), expand=True)
            add(self.tr("Время, нс"), first.get("recognition_ns"))
        elif stage == 3:
            add(self.tr("Правило"), a.context.get("decision"))
            add(self.tr("Причина"), (a.intent or a.result).get("reason"))
            add(self.tr("Намерение"), a.intent.get("operation"))
            add(self.tr("Аргументы"), a.intent.get("arguments"), expand=True)
            if not a.receipt:
                add(self.tr("Итог"), a.result.get("reason"))
        elif stage == 4:
            add(self.tr("Получатель"), a.binding.get("target_id"))
            add(self.tr("Поколение"), a.binding.get("target_generation"))
            add(self.tr("Обработчик"), a.context.get("execute"))
            add(self.tr("Запрошено"), a.intent.get("operation"))
            add(self.tr("Аргументы"), a.intent.get("arguments"), expand=True)
            for e in a.page["events"]:
                if e["phase"] in {"receipt", "reconcile"}:
                    add(self.tr("Квитанция №{n}").format(n=e["seq"]), e["data"], expand=True)
            if not a.receipt:
                add(self.tr("Квитанция"), self.tr("Отсутствует"))
        else:
            add(self.tr("Итог"), self.status(a.result.get("status")))
            add(self.tr("Причина"), a.result.get("reason"))
            for e in a.page["events"]:
                data = e["data"]
                if e["phase"] == "observation" and data.get("checking"):
                    add(self.tr("Контрольный кадр №{n}").format(n=e["seq"]), data.get("frame"))
                    add(self.tr("Наблюдение"), data.get("values"), expand=True)
                    add(self.tr("Запрос"), data.get("request"))
                elif e["phase"] == "verification":
                    add(self.tr("Проверка №{n}").format(n=e["seq"]), data)
        if a.page["omitted"]:
            add(self.tr("Пропущено в середине"), a.page["omitted"])
        add(self.tr("Запуск"), a.view.run_id)
        add(self.tr("Шаг"), a.step_id)
        add(self.tr("Сеанс"), a.binding.get("session_id"))
        add(self.tr("События"), a.page["events"])
