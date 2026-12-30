"""Typed Agent tools backed by the Selector application command owner."""

from __future__ import annotations

from copy import deepcopy
from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.element_commands import (
    ElementCommandError, ElementCommandService, QUERY_SCHEMA,
)
from screen_selector.selector.application.canvas_object_inventory import INSPECT_OBJECTS_SCHEMA
from screen_selector.selector.application.agent_activation import AgentActivationService, ACTIVATE_OBJECT_SCHEMA

from ..contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus


QUERY_ELEMENTS = "canvas.query_elements"
READ_QUERY_PAGE = "canvas.read_query_page"
INSPECT_OBJECTS = "canvas.inspect_objects"
ACTIVATE_OBJECT = "canvas.activate_object"
OPERATIONS = {
    "canvas.delete_elements": "delete",
    "canvas.select_elements": "select",
    "canvas.set_elements_visibility": "visibility",
    "canvas.set_elements_locked": "lock",
    "canvas.rename_elements": "rename",
    "canvas.create_selection_area": "area",
    "canvas.split_element_grid": "grid",
}


def selector_command_specs() -> tuple[ActionSpec, ...]:
    result = [ActionSpec(
        kind=QUERY_ELEMENTS, competence="canvas", adapter_key="selector_commands",
        title=QCoreApplication.translate("AgentSelectorCommands", 'Найти рамки'), summary=(
            "Search all canonical elements with AND filters. width/height/diagonal and coordinates "
            "are source-image pixels, area is pixels squared. diagonal=hypot(width,height). "
            "An empty query searches all elements. The returned query_ref addresses ALL matches, "
            "even if displayed elements are truncated. Use canvas.read_query_page with next_offset "
            "to inspect remaining elements. Never invent query references. "
            "element_ids accepts ids and keys of elements."),
        input_schema=deepcopy(QUERY_SCHEMA),
    ), ActionSpec(
        kind=READ_QUERY_PAGE, competence="canvas", adapter_key="selector_commands",
        title=QCoreApplication.translate("AgentSelectorCommands", "Прочитать следующую страницу рамок"),
        summary="Read up to 50 elements from a query made in this turn, using its next_offset. "
                "Does not change selection or Canvas. The query must still match the current project revision.",
        input_schema={"type": "object", "additionalProperties": False,
                      "properties": {"query_ref": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
                                     "offset": {"type": "integer", "minimum": 0}},
                      "required": ["query_ref", "offset"]},
    ), ActionSpec(
        kind=INSPECT_OBJECTS, competence="canvas", adapter_key="selector_commands",
        title=QCoreApplication.translate("AgentSelectorCommands", "Прочитать структуру Canvas"),
        summary="Inspect all Canvas elements (including selection areas), image features and relations, "
                "including hidden objects. Returns counts and up to 50 structural records without image pixels. "
                "Use next_offset and the returned revision as expected_revision for further pages. "
                "id is the short number in the open project, key is permanent: an action that names an object takes either. "
                "placed_frame says where the object is drawn: frame_ref, its clip_id and zero-based frame_index as in "
                "capture.seek_frame (frame_indices when placed several times). clip_id and frame_index are null when the frame "
                "is not on the timeline; placed_frame is null when the geometry names no frame. "
                "Use object_kind to inspect features or edges directly; use canvas.query_elements for geometry filters and actions.",
        input_schema=deepcopy(INSPECT_OBJECTS_SCHEMA),
    ), ActionSpec(
        kind=ACTIVATE_OBJECT, competence="canvas", adapter_key="selector_commands",
        title=QCoreApplication.translate("AgentSelectorCommands", "Активировать объект Canvas"),
        summary="Activate one inspected element or feature as the current Canvas subject, separately from the SelectionSet. "
                "Use canvas.inspect_objects in this turn and pass its revision. Preserves the editable CV draft, "
                "clears previous derived results and never runs CV or restores a saved recipe. "
                "Read cv.inspect_workflow again after activation before assignment or execution.",
        input_schema=deepcopy(ACTIVATE_OBJECT_SCHEMA), risk_level=ActionRiskLevel.LOW,
        permission_required=True,
    )]
    for kind, title, properties, risk in (
        ("canvas.delete_elements", QCoreApplication.translate("AgentSelectorCommands", 'Удалить найденные рамки'), {}, ActionRiskLevel.DESTRUCTIVE),
        ("canvas.select_elements", QCoreApplication.translate("AgentSelectorCommands", 'Выделить найденные рамки'), {}, ActionRiskLevel.LOW),
        ("canvas.set_elements_visibility", QCoreApplication.translate("AgentSelectorCommands", 'Изменить видимость рамок'),
         {"visible": {"type": "boolean"}}, ActionRiskLevel.LOW),
        ("canvas.set_elements_locked", QCoreApplication.translate("AgentSelectorCommands", 'Изменить блокировку рамок'),
         {"locked": {"type": "boolean"}}, ActionRiskLevel.MEDIUM),
        ("canvas.rename_elements", QCoreApplication.translate("AgentSelectorCommands", 'Переименовать рамки'),
         {"mode": {"type": "string", "enum": ["replace", "prefix", "suffix"]},
          "text": {"type": "string", "minLength": 1, "maxLength": 160}}, ActionRiskLevel.MEDIUM),
        ("canvas.create_selection_area", QCoreApplication.translate("AgentSelectorCommands", 'Создать область вокруг рамок'),
         {"padding": {"type": "integer", "minimum": 0, "maximum": 10000}}, ActionRiskLevel.MEDIUM),
        ("canvas.split_element_grid", QCoreApplication.translate("AgentSelectorCommands", 'Разделить рамку на сетку'),
         {"rows": {"type": "integer", "minimum": 1, "maximum": 100},
          "columns": {"type": "integer", "minimum": 1, "maximum": 100}}, ActionRiskLevel.MEDIUM),
    ):
        fields = {"query_ref": {"type": "string", "pattern": "^[a-f0-9]{32}$"}, **properties}
        result.append(ActionSpec(
            kind=kind, competence="canvas", adapter_key="selector_commands", title=title,
            summary="Prepare this operation on the complete result of a previous element query. Await user confirmation; preparation is not execution.",
            risk_level=risk, permission_required=True,
            input_schema={"type": "object", "additionalProperties": False,
                          "properties": fields, "required": list(fields)},
        ))
    return tuple(result)


class SelectorCommandsAgentAdapter:
    key = "selector_commands"
    competence = "canvas"

    def __init__(self, canvas: object) -> None:
        self.canvas = canvas
        self.commands = ElementCommandService(canvas)
        self.activation = AgentActivationService(canvas, self.commands)

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, apply=False)

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, apply=True)

    def discard_preview_token(self, token: str) -> None:
        self.commands.discard(token)
        self.activation.discard(token)

    def capture_turn_revision(self):
        return self.commands.capture_turn_revision()

    def require_turn_revision(self, revision):
        self.commands.require_turn_revision(revision)

    def require_turn_frame(self, revision):
        self.commands.require_turn_frame(revision)

    def preview_after_first_save(self, token, revision, path):
        return self.commands.preview_after_first_save(token, revision, path)

    def require_turn_project(self, revision):
        self.commands.require_turn_project(revision)

    def prepare_source_frame_transition(self, revision, **target):
        return self.commands.prepare_source_frame_transition(revision, **target)

    def prepare_pending_source_frame_transition(self, revision, **timeline):
        return self.commands.prepare_pending_source_frame_transition(revision, **timeline)

    def consume_source_frame_transition(self, transition):
        return self.commands.consume_source_frame_transition(transition)

    def discard_source_frame_transition(self, transition):
        self.commands.discard_source_frame_transition(transition)

    def _dispatch(self, request: ActionRequest, spec: ActionSpec, *, apply: bool) -> ActionResult:
        try:
            if spec.kind == ACTIVATE_OBJECT:
                if apply:
                    output = self.activation.apply(request.preview_token, request.input_payload)
                    return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                                        message=QCoreApplication.translate("AgentSelectorCommands", "Объект активирован. Черновик обработки сохранён; заново прочитайте состояние обработки."),
                                        output_payload=output)
                token, preview = self.activation.prepare(request.input_payload)
                return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                                    message=QCoreApplication.translate("AgentSelectorCommands", "Активировать объект, сохранив черновик обработки?"),
                                    preview_payload=preview, preview_token=token, requires_confirmation=True)
            if spec.kind in {QUERY_ELEMENTS, READ_QUERY_PAGE, INSPECT_OBJECTS}:
                if spec.kind == READ_QUERY_PAGE:
                    output = self.commands.read_query_page(**dict(request.input_payload))
                elif spec.kind == INSPECT_OBJECTS:
                    output = self.commands.inspect_objects(request.input_payload)
                else:
                    output = self.commands.query(request.input_payload)
                return ActionResult(
                    status=ActionStatus.APPLIED if apply else ActionStatus.PREVIEW,
                    kind=spec.kind, competence=self.competence,
                    message=QCoreApplication.translate("AgentSelectorCommands", 'Данные Canvas прочитаны.'), output_payload=output,
                )
            operation = OPERATIONS.get(spec.kind)
            if operation is None:
                return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
            arguments = dict(request.input_payload)
            query_ref = arguments.pop("query_ref")
            if apply:
                output = self.commands.apply(request.preview_token, query_ref, operation, arguments)
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=self.competence,
                                    message=QCoreApplication.translate("AgentSelectorCommands", 'Действие применено.'), output_payload=output)
            token, preview = self.commands.prepare(query_ref, operation, arguments)
            return ActionResult(
                status=ActionStatus.PREVIEW, kind=spec.kind, competence=self.competence,
                message=QCoreApplication.translate("AgentSelectorCommands", "{action}: {count}. Подтвердите действие в агенте.").format(action=spec.title, count=preview['count']),
                preview_payload=preview, preview_token=token, requires_confirmation=True,
            )
        except ElementCommandError as exc:
            return element_command_refusal(spec, exc)
        except (ValueError, RuntimeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=self.competence,
                                        code="agent.canvas.owner_rejected", message=str(exc))


def element_command_refusal(spec: ActionSpec, error: ElementCommandError) -> ActionResult:
    """One answer of every action about a Canvas object the owner refused."""
    return ActionResult.blocked(kind=spec.kind, competence=spec.competence, code=f"agent.canvas.{error.code}",
                                message=element_command_error_message(error), details={"reason": str(error)})


def element_command_error_message(error: ElementCommandError) -> str:
    messages = {
        "missing_subject": QCoreApplication.translate("AgentSelectorCommands", "Объекта с таким номером или ключом нет в открытом проекте: он удалён или относится к другому проекту. Прочитайте объекты заново."),
        "ambiguous_subject": QCoreApplication.translate("AgentSelectorCommands", "Один ключ принадлежит нескольким объектам. Укажите номер объекта."),
        "object_hidden": QCoreApplication.translate("AgentSelectorCommands", "Объект скрыт на Canvas. Сначала покажите его."),
        "unsupported_object": QCoreApplication.translate("AgentSelectorCommands", "Объект есть в проекте, но для этого действия не подходит."),
        "query_expired": QCoreApplication.translate("AgentSelectorCommands", "Результат поиска истёк. Повторите поиск."),
        "busy": QCoreApplication.translate("AgentSelectorCommands", "Другое изменение рамок ещё выполняется."),
        "preview_expired": QCoreApplication.translate("AgentSelectorCommands", "Подготовьте действие заново перед применением."),
        "preview_mismatch": QCoreApplication.translate("AgentSelectorCommands", "Параметры действия изменились после просмотра. Подготовьте его заново."),
        "owner_rejected": QCoreApplication.translate("AgentSelectorCommands", "Selector отклонил изменение. Проверьте состояние рамок."),
        "hierarchy_failed": QCoreApplication.translate("AgentSelectorCommands", "Не удалось связать ячейки сетки. Изменение отменено."),
        "turn_stale": QCoreApplication.translate("AgentSelectorCommands", "Проект изменился во время подготовки ответа. Отправьте запрос заново."),
        "frame_changed": QCoreApplication.translate("AgentSelectorCommands", "На Canvas открыт другой кадр, а это действие работает с пикселями исходного. Вернитесь к нему и повторите."),
        "unsupported_operation": QCoreApplication.translate("AgentSelectorCommands", "Это действие с рамками не поддерживается."),
        "empty_query": QCoreApplication.translate("AgentSelectorCommands", "По заданным условиям рамки не найдены."),
        "history_unavailable": QCoreApplication.translate("AgentSelectorCommands", "История проекта недоступна. Изменение не подготовлено."),
        "delete_blocked": QCoreApplication.translate("AgentSelectorCommands", "Удаление заблокировано: проверьте существование, блокировку и группы выбранных объектов."),
        "objects_locked": QCoreApplication.translate("AgentSelectorCommands", "Сначала снимите блокировку с рамок."),
        "area_owner_unavailable": QCoreApplication.translate("AgentSelectorCommands", "Сервис областей выделения недоступен."),
        "geometry_source_stale": QCoreApplication.translate("AgentSelectorCommands", "Рамка относится к другому исходному кадру."),
        "single_region_required": QCoreApplication.translate("AgentSelectorCommands", "Для создания сетки выберите ровно одну область."),
        "grid_too_large": QCoreApplication.translate("AgentSelectorCommands", "В сетке может быть не больше 100 ячеек."),
        "stale_query": QCoreApplication.translate("AgentSelectorCommands", "Проект изменился после поиска. Повторите поиск и подготовку действия."),
        "source_unavailable": QCoreApplication.translate("AgentSelectorCommands", "Не удалось определить исходное изображение Selector."),
        "project_too_large": QCoreApplication.translate("AgentSelectorCommands", "Поиск агента поддерживает проекты до 20 000 объектов."),
        "query_too_large": QCoreApplication.translate("AgentSelectorCommands", "Найдено больше 5 000 рамок. Уточните условия поиска."),
        "invalid_geometry": QCoreApplication.translate("AgentSelectorCommands", "У рамки некорректная геометрия. Исправьте её перед поиском."),
        "invalid_arguments": QCoreApplication.translate("AgentSelectorCommands", "Некорректные параметры инструмента. Действие не выполнено."),
        "invalid_name": QCoreApplication.translate("AgentSelectorCommands", "Каждое новое имя должно содержать от 1 до 160 символов."),
        "grid_too_dense": QCoreApplication.translate("AgentSelectorCommands", "Ширина и высота каждой ячейки должны быть не меньше одного пикселя."),
    }
    return messages.get(error.code) or QCoreApplication.translate("AgentSelectorCommands", "Не удалось подготовить или применить изменение рамок.")
