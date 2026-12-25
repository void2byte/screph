"""Typed region proposals from pixels explicitly attached to the current task."""

from copy import deepcopy

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.application.region_proposals import CanvasRegionProposalService, MarkupTypeUnavailable
from screen_selector.selector.application.region_proposal_schema import REGIONS_SCHEMA

from ..contracts import ActionSpec, ActionResult, ActionRiskLevel, ActionStatus
from .application_program_mode import PROGRAM_MODE_SWITCH_ROUTE, selector_program_mode_summary
from .selector_commands import element_command_error_message


def canvas_region_specs():
    return (
        ActionSpec(kind="canvas.describe_region_tools", competence="canvas", adapter_key="canvas_regions",
            title=QCoreApplication.translate("AgentCanvasRegions", "Виды рамок и правила координат"),
            summary="Read region purposes, shapes and the active markup type catalog before creating regions from attached images.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False}),
        ActionSpec(kind="canvas.create_regions", competence="canvas", adapter_key="canvas_regions",
            title=QCoreApplication.translate("AgentCanvasRegions", "Создать найденные рамки"),
            summary="Prepare up to 100 regions found in an explicitly attached Canvas image. Use original image coordinates and a delivered image_id. Choose purpose and shape separately; write what each region is and what it is for in description; markup_type is an optional structural kind. class_label describes the proposed object. Dataset areas still require a separate explicit Learning import. Await confirmation.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema={"type": "object", "additionalProperties": False, "required": ["image_id", "regions"],
                "properties": {"image_id": {"type": "string", "pattern": "^canvas-frame-[a-f0-9]{32}$"},
                               "regions": deepcopy(REGIONS_SCHEMA)}}),
    )


class CanvasRegionsAgentAdapter:
    key = "canvas_regions"

    def __init__(self, canvas, *, frames, element_commands, check_policy):
        self.frames = frames
        self.check_policy = check_policy
        self.commands = CanvasRegionProposalService(canvas, source=frames.source, element_commands=element_commands)

    def preview(self, request, spec):
        return self._run(request, spec, apply=False)

    def apply(self, request, spec):
        return self._run(request, spec, apply=True)

    def discard_preview_token(self, token):
        self.commands.discard(token)

    def capture_turn_revision(self):
        return self.commands.element_commands.capture_turn_revision()

    def require_turn_revision(self, revision):
        self.commands.element_commands.require_turn_revision(revision)

    def _program_mode(self):
        """Display facts for the reader; a failed read never blocks the Canvas action."""
        try:
            return selector_program_mode_summary(self.commands.canvas.main_window_logic)
        except Exception as exc:
            return {"available": False, "reason": type(exc).__name__, "switch": PROGRAM_MODE_SWITCH_ROUTE}

    def _run(self, request, spec, *, apply):
        try:
            self.check_policy()
            if spec.kind == "canvas.describe_region_tools":
                output = self.commands.describe()
                output["program_mode"] = self._program_mode()
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence="canvas", output_payload=output)
            image_id = request.input_payload["image_id"]
            regions = request.input_payload["regions"]
            frame = self.frames.reference(image_id)
            if apply:
                output = self.commands.apply(request.preview_token, image_id, regions)
                return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence="canvas", output_payload=output,
                    message=QCoreApplication.translate("AgentCanvasRegions", "Рамки созданы и проверены. Импорт в датасет выполняется отдельным действием."))
            token, preview = self.commands.prepare(frame, regions)
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence="canvas",
                preview_payload=preview, preview_token=token, requires_confirmation=True,
                message=QCoreApplication.translate("AgentCanvasRegions", "Найденных рамок: {count}. Проверьте геометрию, классы и назначение перед применением.").format(count=preview["count"]))
        except ElementCommandError as exc:
            return ActionResult.blocked(kind=spec.kind, competence="canvas", code="agent.canvas." + exc.code,
                message=element_command_error_message(exc), details={"reason": str(exc)})
        except MarkupTypeUnavailable as exc:
            # The type list follows the whole-program mode; name the active
            # catalog and the reviewed route that changes it.
            return ActionResult.blocked(kind=spec.kind, competence="canvas", code="agent.canvas.regions_unavailable",
                message=QCoreApplication.translate("AgentCanvasRegions",
                    "Тип разметки не входит в каталог «{catalog}» текущего режима программы. Выберите тип из "
                    "списка или смените режим программы.").format(catalog=exc.catalog_id),
                details={"reason": str(exc), "markup_catalog_id": exc.catalog_id,
                         "markup_type_ids": list(exc.type_ids), "program_mode": self._program_mode(),
                         "next": "Pick markup_type from markup_type_ids or omit it where REGION exists, "
                                 "or change the program mode: " + PROGRAM_MODE_SWITCH_ROUTE})
        except (ValueError, RuntimeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence="canvas", code="agent.canvas.regions_unavailable",
                message=QCoreApplication.translate("AgentCanvasRegions", "Не удалось подготовить рамки. Проверьте исходный кадр, геометрию и настройки изображений."),
                details={"reason": str(exc)})
