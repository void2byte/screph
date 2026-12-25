"""Canonical parsing and validation for assistant demonstration links."""

from __future__ import annotations

from PySide6.QtCore import QUrl


DEMO_LINK_SCHEME = "screph-demo"


def known_demonstration_ids() -> frozenset[str]:
    # Keep the catalog lazy: rendering ordinary transcripts must not import the
    # full demonstration journey graph.
    from application_test_lab.demonstrations import DEMONSTRATIONS

    return frozenset(definition.scenario_id for definition in DEMONSTRATIONS)


def scenario_id_from_url(url: QUrl) -> str:
    """Accept only the exact canonical ``screph-demo:<scenario_id>`` form."""
    if not isinstance(url, QUrl) or url.scheme() != DEMO_LINK_SCHEME:
        return ""
    scenario_id = url.path()
    if (
        not scenario_id
        or url.host()
        or url.userInfo()
        or url.port(-1) != -1
        or url.query()
        or url.fragment()
        or url.toString(QUrl.ComponentFormattingOption.FullyEncoded)
        != f"{DEMO_LINK_SCHEME}:{scenario_id}"
    ):
        return ""
    return scenario_id if scenario_id in known_demonstration_ids() else ""


def is_known_scenario_id(scenario_id: str) -> bool:
    return str(scenario_id or "") in known_demonstration_ids()

