"""Qt-free layout policy for the independent Canvas pane collection."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CanvasWorkspaceLayoutTemplate:
    layout_id: str
    pane_capacity: int
    label: str


class CanvasWorkspaceLayoutPolicy:
    """Single owner of supported templates, capacities and pane identities."""

    SINGLE = "single"
    SPLIT_VERTICAL = "split_vertical"
    SPLIT_HORIZONTAL = "split_horizontal"
    THREE_PANE = "three_pane"
    GRID_2X2 = "grid_2x2"
    PRIMARY_PANE_ID = "primary"
    PANE_SPECS = (
        ("primary", "View A"),
        ("view_b", "View B"),
        ("view_c", "View C"),
        ("view_d", "View D"),
    )
    TEMPLATES = (
        CanvasWorkspaceLayoutTemplate(SINGLE, 1, "1 — одна область"),
        CanvasWorkspaceLayoutTemplate(
            SPLIT_VERTICAL,
            2,
            "2 — рядом",
        ),
        CanvasWorkspaceLayoutTemplate(
            SPLIT_HORIZONTAL,
            2,
            "2 — одна над другой",
        ),
        CanvasWorkspaceLayoutTemplate(
            THREE_PANE,
            3,
            "3 — одна слева, две справа",
        ),
        CanvasWorkspaceLayoutTemplate(GRID_2X2, 4, "4 — сетка 2×2"),
    )
    _BY_ID = {template.layout_id: template for template in TEMPLATES}

    @classmethod
    def layout_ids(cls) -> tuple[str, ...]:
        return tuple(template.layout_id for template in cls.TEMPLATES)

    @classmethod
    def template(cls, layout_id: object) -> CanvasWorkspaceLayoutTemplate | None:
        return cls._BY_ID.get(str(layout_id or "").strip().lower())

    @classmethod
    def capacity(cls, layout_id: object) -> int | None:
        template = cls.template(layout_id)
        return template.pane_capacity if template is not None else None

    @classmethod
    def pane_ids_for_capacity(cls, capacity: int) -> tuple[str, ...]:
        count = int(capacity)
        if count < 1 or count > len(cls.PANE_SPECS):
            return ()
        return tuple(pane_id for pane_id, _label in cls.PANE_SPECS[:count])

    @classmethod
    def fill_pane_order(
        cls,
        pane_ids: object,
        capacity: int,
    ) -> tuple[str, ...]:
        """Return the stable collection after filling empty template places."""

        order = cls.validate_pane_order(pane_ids)
        count = int(capacity)
        if count < len(order) or count > len(cls.PANE_SPECS):
            raise ValueError(
                f"Canvas pane capacity {count} cannot contain {len(order)} panes"
            )
        allowed = tuple(pane_id for pane_id, _label in cls.PANE_SPECS)
        return order + tuple(
            pane_id
            for pane_id in allowed
            if pane_id not in order
        )[: count - len(order)]

    @classmethod
    def layout_for_count(
        cls,
        pane_count: int,
        *,
        preferred: str = "",
    ) -> str:
        count = int(pane_count)
        if count == 1:
            return cls.SINGLE
        if count == 2:
            return (
                cls.SPLIT_HORIZONTAL
                if str(preferred) == cls.SPLIT_HORIZONTAL
                else cls.SPLIT_VERTICAL
            )
        if count == 3:
            return cls.THREE_PANE
        if count == 4:
            return cls.GRID_2X2
        raise ValueError(f"Canvas pane count must be between one and four: {count}")

    @classmethod
    def validate_pane_order(cls, pane_ids: object) -> tuple[str, ...]:
        try:
            normalized = tuple(str(pane_id or "").strip() for pane_id in pane_ids)
        except TypeError as exc:
            raise ValueError("Canvas pane order must be a sequence") from exc
        allowed = {pane_id for pane_id, _label in cls.PANE_SPECS}
        if (
            not normalized
            or normalized[0] != cls.PRIMARY_PANE_ID
            or len(normalized) > len(cls.PANE_SPECS)
            or len(set(normalized)) != len(normalized)
            or any(pane_id not in allowed for pane_id in normalized)
        ):
            raise ValueError(
                "Canvas pane order must contain unique supported ids and start "
                "with 'primary'"
            )
        return normalized

    @classmethod
    def label_for_pane(cls, pane_id: str) -> str:
        normalized = str(pane_id or "")
        for candidate, label in cls.PANE_SPECS:
            if candidate == normalized:
                return label
        raise ValueError(f"Unsupported Canvas pane id: {pane_id!r}")
