"""Standard Agent runtime scoped to one original ROI owner."""
from dataclasses import replace
from uuid import uuid4
import numpy as np
from PySide6.QtCore import QCoreApplication
from ai_agent.runtime import AIAgentRuntime
from ai_agent.chat.transient_images import AgentTransientImage, AgentImageError
from ai_agent.adapters.cv_roi import CVROIChatAdapter, roi_specs
from ai_agent.adapters.cv_roi import ROI_ACTIONS
from ai_agent.contracts import ActionResult


class CVROIChatRuntime(AIAgentRuntime):
    def __init__(self, *, settings_manager, target):
        super().__init__(settings_manager=settings_manager)
        self.roi_target = target
        self.roi_adapter = CVROIChatAdapter(target)
        self.action_router.adapters["cv_roi"] = self.roi_adapter
        for spec in roi_specs():
            self.action_router.registry.register(spec)
        self._roi_image = None
        self.roi_auto_apply_consent = None
        self.quick_image_intent = None

    def _require_canvas_image_policy(self):
        self._require_image_policy("cv")

    def prepare_chat_request(self, request):
        self.roi_adapter.begin_turn()
        from .cv_turn_consent import CVTurnConsent
        self.roi_auto_apply_consent = CVTurnConsent(request.session_id, request.request_id,
            self.roi_adapter.request_id, dict(self.roi_target.identity))
        metadata = {**dict(request.metadata), "roi_chat": True}
        if (self.quick_image_intent is not None and len(request.transient_images) == 1
                and request.transient_images[0].reference() == self.quick_image_intent):
            metadata["cv_quick_input"] = {"authority": "explicit_current_roi_image_button",
                "image_id": request.transient_images[0].image_id}
        return replace(request, metadata=metadata)

    def _tool_settings_error(self, request):
        if request.kind not in ROI_ACTIONS | {"agent.request_user_input"}:
            return ActionResult.blocked(kind=request.kind, competence="cv",
                code="agent.cv.unbound_action", message=QCoreApplication.translate(
                    "CVROIChat", "Этот чат может изменять только свою исходную рамку."))
        return super()._tool_settings_error(request)

    def refresh_chat_context(self, context, *, adopt_selection=True):
        self.roi_target.validate()
        return context

    def capture_canvas_frame(self):
        self._require_canvas_image_policy()
        self.roi_target.validate()
        pixels = self.roi_target.image
        if pixels.dtype != np.uint8 or pixels.ndim != 3 or pixels.shape[2] != 3 or pixels.nbytes > 24 * 1024 * 1024:
            raise AgentImageError("agent.cv.roi_image_invalid")
        rgba = np.empty((*pixels.shape[:2], 4), dtype=np.uint8)
        rgba[:, :, :3] = pixels[:, :, ::-1]
        rgba[:, :, 3] = 255
        image = AgentTransientImage(image_id=uuid4().hex, width=pixels.shape[1], height=pixels.shape[0],
            rgba=rgba.tobytes(), source={"kind": "cv_roi", **dict(self.roi_target.identity)}, label="CV ROI")
        if self._roi_image is None or replace(image, image_id=self._roi_image.image_id) != self._roi_image:
            self._roi_image = image  # The same picture taken again does not outdate the one of a request at work.
        return self._roi_image

    def require_current_canvas_frame(self, image):
        self._require_canvas_image_policy()
        self.roi_target.validate()
        if self._roi_image is None or image.image_id != self._roi_image.image_id or image.reference() != self._roi_image.reference():
            raise AgentImageError("agent.cv.roi_image_expired")
