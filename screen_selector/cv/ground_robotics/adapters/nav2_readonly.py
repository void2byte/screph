from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .ros2_readonly import Ros2ReadonlyAdapterContract, Ros2ReadonlyDecision


NAV2_READONLY_CAPABILITIES = frozenset({"get_costmap_snapshot"})
NAV2_COSTMAP_SERVICE_TYPES = frozenset(
    {
        "nav2_msgs/srv/GetCostmap",
        "nav2_msgs/srv/GetCostmap_Request",
    }
)


@dataclass(frozen=True)
class Nav2ReadonlyRequest:
    service: str
    message_type: str = "nav2_msgs/srv/GetCostmap"
    evidence_ref: str = ""
    request_metadata: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "Nav2ReadonlyRequest":
        metadata = payload.get("request_metadata")
        return cls(
            service=str(payload.get("service") or "").strip(),
            message_type=str(
                payload.get("message_type") or "nav2_msgs/srv/GetCostmap"
            ).strip(),
            evidence_ref=str(payload.get("evidence_ref") or "").strip(),
            request_metadata=dict(metadata) if isinstance(metadata, Mapping) else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "service": self.service,
            "message_type": self.message_type,
            "evidence_ref": self.evidence_ref,
            "request_metadata": dict(self.request_metadata or {}),
        }


def validate_nav2_readonly_request(
    contract: Ros2ReadonlyAdapterContract,
    request: Nav2ReadonlyRequest | Mapping[str, Any],
) -> Ros2ReadonlyDecision:
    resolved = (
        request
        if isinstance(request, Nav2ReadonlyRequest)
        else Nav2ReadonlyRequest.from_dict(request)
    )
    if resolved.message_type not in NAV2_COSTMAP_SERVICE_TYPES:
        return Ros2ReadonlyDecision(
            allowed=False,
            code="message_type_mismatch",
            message=(
                "Ground robotics Nav2 read-only request must use "
                "nav2_msgs/srv/GetCostmap."
            ),
            metadata=resolved.to_dict(),
        )
    decision = contract.require_service(
        service=resolved.service,
        message_type=resolved.message_type,
    )
    if not decision.allowed:
        return decision
    if not resolved.evidence_ref:
        return Ros2ReadonlyDecision(
            allowed=False,
            code="evidence_ref_required",
            message=(
                "Ground robotics Nav2 read-only snapshot requires an evidence_ref "
                "for request/response metadata."
            ),
            metadata=resolved.to_dict(),
        )
    return Ros2ReadonlyDecision(
        allowed=True,
        code="allowed",
        message="Ground robotics Nav2 read-only costmap snapshot is allowlisted.",
        metadata=resolved.to_dict(),
    )
