from __future__ import annotations

import logging
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QPointF, Qt


from ..catalog import get_graph_node_catalog, graph_spec_cv_mode
from ..runtime_diff import find_next_runtime_trace_step
from ..text_formatting import plain_tooltip_html
from ..validation import analyze_graph_spec
from ..validation_navigator import count_validation_findings
from screen_selector.cv.pipeline.method_graph_ui.control_presentation import control_title

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _RecommendedAction:
    action_id: str
    title: str
    description: str = ""
    kind: str = ""
    priority: int = 0
    metadata: dict | None = None


class MethodFlowRecommendationMethods:
    """Methods composed explicitly into the method-flow host."""
    def _build_runtime_recommended_actions(self) -> list[_RecommendedAction]:
        snapshot = self._runtime_snapshot()
        trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
        if not trace:
            return []

        actions: list[_RecommendedAction] = []
        normalized = self._normalize_runtime_step_index(snapshot, self._runtime_step_index)
        _visible_trace, visible_edges, current_entry, _bundle_index = self._visible_runtime_bundle()
        all_runtime_edges = [
            dict(entry)
            for entry in (getattr(snapshot, "edge_payloads", []) or [])
            if isinstance(entry, dict)
        ]
        current_node_id = str((current_entry or {}).get("id") or "").strip()
        selected_descriptor = self._current_selection_descriptor()
        selected_kind = str((selected_descriptor or {}).get("kind") or "").strip()
        selected_id = str((selected_descriptor or {}).get("id") or "").strip()
        if normalized is None:
            latest_index = len(trace) - 1
            latest_entry = dict(trace[latest_index] or {})
            latest_title = str(latest_entry.get("title") or latest_entry.get("type") or "step")
            actions.append(
                _RecommendedAction(
                    action_id=f"runtime-latest:{latest_index}",
                    title=QCoreApplication.translate('MethodFlowRecommendations', "Показать последний шаг выполнения: {title}").format(title=latest_title),
                    description=QCoreApplication.translate('MethodFlowRecommendations', "Откройте шаг {current} / {total} в режиме пошагового просмотра.").format(
                        current=latest_index + 1,
                        total=len(trace),
                    ),
                    kind="runtime_set_step",
                    priority=1080,
                    metadata={"step_index": latest_index},
                )
            )
        else:
            current_entry = dict(trace[normalized] or {})
            current_title = str(current_entry.get("title") or current_entry.get("type") or "step")
            current_node_id = str(current_entry.get("id") or "").strip()
            current_warnings = [str(item) for item in (current_entry.get("warnings") or []) if str(item).strip()]
            current_runtime_state = str(current_entry.get("runtime_state") or "").strip().lower()
            pin_title = QCoreApplication.translate('MethodFlowRecommendations', "Закрепить текущий шаг выполнения: {title}").format(title=current_title)
            pin_description = QCoreApplication.translate('MethodFlowRecommendations', "Держите этот шаг закреплённым для сравнения, пока продолжаете просматривать трассу.")
            if current_runtime_state == "error":
                pin_title = QCoreApplication.translate('MethodFlowRecommendations', "Закрепить этот шаг ошибки: {title}").format(title=current_title)
                pin_description = QCoreApplication.translate('MethodFlowRecommendations',
                    "Закрепите текущий шаг ошибки, чтобы сравнивать его с последующими шагами восстановления или повторной попытки."
                )
            elif current_warnings:
                pin_title = QCoreApplication.translate('MethodFlowRecommendations', "Закрепить этот шаг предупреждения: {title}").format(title=current_title)
                pin_description = QCoreApplication.translate('MethodFlowRecommendations',
                    "Закрепите текущий шаг предупреждения, чтобы сравнивать его с последующими runtime-состояниями."
                )
            actions.append(
                _RecommendedAction(
                    action_id="runtime-full",
                    title=QCoreApplication.translate('MethodFlowRecommendations', "Вернуться к полной трассе"),
                    description=QCoreApplication.translate('MethodFlowRecommendations', "Выйдите из пошагового режима и покажите полную сводку runtime после шага {title}.").format(
                        title=current_title
                    ),
                    kind="runtime_full",
                    priority=1210,
                )
            )
            if not self._pinned_runtime_step:
                actions.append(
                    _RecommendedAction(
                        action_id=f"runtime-pin:{normalized}",
                        title=pin_title,
                        description=pin_description,
                        kind="runtime_pin_current",
                        priority=1220,
                    )
                )
            else:
                try:
                    pinned_index = int(dict(self._pinned_runtime_step or {}).get("step_index"))
                except Exception as exc:
                    logger.debug("Method-flow recommendations: failed to normalize pinned execution step index", exc_info=exc)
                    pinned_index = None
                if pinned_index is not None and pinned_index != normalized:
                    actions.append(
                        _RecommendedAction(
                            action_id=f"runtime-jump-pinned:{pinned_index}",
                            title=QCoreApplication.translate('MethodFlowRecommendations', "Перейти к закреплённому шагу выполнения ({index})").format(index=pinned_index + 1),
                            description=QCoreApplication.translate('MethodFlowRecommendations', "Вернитесь к закреплённому шагу выполнения для сравнения."),
                            kind="runtime_jump_pinned",
                            priority=1215,
                        )
                    )
            if current_node_id and not (selected_kind == "node" and selected_id == current_node_id):
                actions.append(
                    _RecommendedAction(
                        action_id=f"runtime-node:{current_node_id}",
                        title=QCoreApplication.translate('MethodFlowRecommendations', "Показать текущий runtime-узел: {title}").format(title=current_title),
                        description=QCoreApplication.translate('MethodFlowRecommendations', "Выберите узел текущего шага выполнения и откройте его в основном инспекторе."),
                        kind="runtime_select_node",
                        priority=1260,
                        metadata={"node_id": current_node_id},
                    )
                )
            runtime_fix_candidates = self._suggested_fix_candidates_for_node(current_node_id)
            if runtime_fix_candidates:
                first_fix = runtime_fix_candidates[0]
                actions.append(
                    _RecommendedAction(
                        action_id=f"runtime-fix:{current_node_id}",
                        title=QCoreApplication.translate('MethodFlowRecommendations', "Применить предложенное исправление к runtime-узлу: {title}").format(
                            title=first_fix.title
                        ),
                        description=QCoreApplication.translate('MethodFlowRecommendations',
                            "Выберите {current} и вставьте {fix} как типизированное исправление, ориентированное на runtime."
                        ).format(current=current_title, fix=first_fix.title),
                        kind="runtime_apply_fix",
                        priority=1290,
                        metadata={"node_id": current_node_id},
                    )
                )
            actions.append(
                _RecommendedAction(
                    action_id=f"runtime-diff:{normalized}",
                    title=QCoreApplication.translate('MethodFlowRecommendations', "Показать разницу / пояснение шага: {title}").format(title=current_title),
                    description=QCoreApplication.translate('MethodFlowRecommendations', "Переведите фокус клавиатуры на панель runtime-диффа для текущего шага."),
                    kind="runtime_focus_diff",
                    priority=1240,
                )
            )

        runtime_targets = [
            ("error", QCoreApplication.translate('MethodFlowRecommendations', "Перейти к следующей runtime-ошибке"), 1280),
            ("warning", QCoreApplication.translate('MethodFlowRecommendations', "Перейти к следующему runtime-предупреждению"), 1270),
            ("control", QCoreApplication.translate('MethodFlowRecommendations', "Перейти к следующему контрольному шагу"), 1235),
            ("method", QCoreApplication.translate('MethodFlowRecommendations', "Перейти к следующему шагу схемы"), 1230),
        ]
        for target, title, priority in runtime_targets:
            target_index = find_next_runtime_trace_step(
                self._panel,
                current_index=normalized,
                target=target,
            )
            if target_index is None:
                continue
            entry = dict(trace[target_index] or {})
            entry_title = str(entry.get("title") or entry.get("type") or target)
            actions.append(
                _RecommendedAction(
                    action_id=f"runtime-next:{target}:{target_index}",
                    title=f"{title}: {entry_title}",
                    description=QCoreApplication.translate('MethodFlowRecommendations', "Сфокусируйте шаг выполнения {current} / {total}.").format(
                        current=target_index + 1,
                        total=len(trace),
                    ),
                    kind="runtime_set_step",
                    priority=priority,
                    metadata={"step_index": target_index},
                )
            )

        interesting_edges: list[dict] = []
        interesting_input_edges: list[dict] = []
        if current_node_id:
            interesting_edges = [
                dict(edge)
                for edge in visible_edges
                if str(edge.get("source_node_id") or "").strip() == current_node_id
            ]
            interesting_input_edges = [
                dict(edge)
                for edge in all_runtime_edges
                if str(edge.get("target_node_id") or "").strip() == current_node_id
            ]
        if not interesting_edges:
            interesting_edges = [dict(edge) for edge in visible_edges]

        def _edge_priority(entry: dict) -> tuple[int, int]:
            state = str(entry.get("state") or "").strip()
            state_rank = {
                "error": 0,
                "fallback": 1,
                "rejected": 2,
                "selected": 3,
                "merged": 4,
                "forwarded": 5,
            }.get(state, 9)
            has_reason = 0 if str(entry.get("reason") or "").strip() else 1
            return state_rank, has_reason

        def _input_edge_priority(entry: dict) -> tuple[int, int]:
            state = str(entry.get("state") or "").strip()
            state_rank = {
                "error": 0,
                "fallback": 1,
                "condition": 2,
                "rejected": 3,
                "selected": 4,
                "merged": 5,
                "missing": 6,
            }.get(state, 9)
            has_reason = 0 if str(entry.get("reason") or "").strip() else 1
            return state_rank, has_reason

        def _find_input_edge_by_states(
            edges: list[dict],
            states: tuple[str, ...],
            *,
            exclude_ids: set[str] | None = None,
        ) -> dict | None:
            excluded = {str(item or "").strip() for item in (exclude_ids or set()) if str(item or "").strip()}
            state_set = {str(item or "").strip() for item in (states or ()) if str(item or "").strip()}
            candidates = [
                dict(edge)
                for edge in (edges or [])
                if str(edge.get("id") or "").strip() not in excluded
                and str(edge.get("state") or "").strip() in state_set
            ]
            if not candidates:
                return None
            return sorted(candidates, key=_input_edge_priority)[0]

        def _append_runtime_edge_action(
            edge_entry: dict | None,
            *,
            title_prefix: str,
            description_prefix: str,
            priority: int,
        ) -> None:
            if not isinstance(edge_entry, dict):
                return
            edge_id = str(edge_entry.get("id") or "").strip()
            if not edge_id or (selected_kind == "edge" and selected_id == edge_id):
                return
            source_port = str(edge_entry.get("source_port_key") or "?")
            target_port = str(edge_entry.get("target_port_key") or "?")
            state = str(edge_entry.get("state") or "payload").strip()
            actions.append(
                _RecommendedAction(
                    action_id=f"runtime-special-edge:{title_prefix}:{edge_id}",
                    title=f"{title_prefix}: {source_port} -> {target_port}",
                    description=f"{description_prefix} ({state}).",
                    kind="runtime_select_edge",
                    priority=priority,
                    metadata={"edge_id": edge_id},
                )
            )

        if interesting_input_edges:
            branch_entry = sorted(interesting_input_edges, key=_input_edge_priority)[0]
            branch_edge_id = str(branch_entry.get("id") or "").strip()
            if branch_edge_id and not (selected_kind == "edge" and selected_id == branch_edge_id):
                branch_state = str(branch_entry.get("state") or "payload").strip()
                source_port = str(branch_entry.get("source_port_key") or "?")
                target_port = str(branch_entry.get("target_port_key") or "?")
                branch_title = QCoreApplication.translate('MethodFlowRecommendations', "Показать исходную ветку")
                branch_description = QCoreApplication.translate('MethodFlowRecommendations', "Выберите наиболее важную входящую ветку для текущего шага выполнения")
                if branch_state == "error":
                    branch_title = QCoreApplication.translate('MethodFlowRecommendations', "Показать ошибочную upstream-связь")
                    branch_description = QCoreApplication.translate('MethodFlowRecommendations', "Выберите upstream-связь, которая привела к текущей runtime-ошибке")
                elif branch_state == "fallback":
                    branch_title = QCoreApplication.translate('MethodFlowRecommendations', "Показать источник fallback-ветки")
                    branch_description = QCoreApplication.translate('MethodFlowRecommendations', "Выберите входящую fallback-ветку для текущего шага выполнения")
                elif branch_state == "rejected":
                    branch_title = QCoreApplication.translate('MethodFlowRecommendations', "Показать отклонённую ветку")
                    branch_description = QCoreApplication.translate('MethodFlowRecommendations', "Выберите входящую отклонённую ветку для текущего шага выполнения")
                elif branch_state == "condition":
                    branch_title = QCoreApplication.translate('MethodFlowRecommendations', "Показать условную связь")
                    branch_description = QCoreApplication.translate('MethodFlowRecommendations', "Выберите условную связь, которая управляла этим control-flow шагом")
                elif branch_state == "missing":
                    branch_title = QCoreApplication.translate('MethodFlowRecommendations', "Показать отсутствующую входную связь")
                    branch_description = QCoreApplication.translate('MethodFlowRecommendations', "Выберите отсутствующую или пустую входящую связь для текущего шага выполнения")
                actions.append(
                    _RecommendedAction(
                        action_id=f"runtime-branch-edge:{branch_edge_id}",
                        title=f"{branch_title}: {source_port} -> {target_port}",
                        description=f"{branch_description} ({branch_state}).",
                        kind="runtime_select_edge",
                        priority=1265 if branch_state in {"error", "fallback", "condition", "rejected"} else 1185,
                        metadata={"edge_id": branch_edge_id},
                    )
                )

            branch_edge_ids = {branch_edge_id} if branch_edge_id else set()
            current_debug = dict((current_entry or {}).get("debug") or {})
            current_runtime_state = str((current_entry or {}).get("runtime_state") or "").strip().lower()
            current_type = str((current_entry or {}).get("type") or "").strip().lower()

            failing_entry = _find_input_edge_by_states(
                interesting_input_edges,
                ("error",),
                exclude_ids=branch_edge_ids,
            )
            rejected_entry = _find_input_edge_by_states(
                interesting_input_edges,
                ("rejected", "missing"),
                exclude_ids=branch_edge_ids,
            )
            fallback_entry = _find_input_edge_by_states(
                interesting_input_edges,
                ("fallback",),
                exclude_ids=branch_edge_ids,
            )
            condition_entry = _find_input_edge_by_states(
                interesting_input_edges,
                ("condition",),
                exclude_ids=branch_edge_ids,
            )

            if current_runtime_state == "error" and failing_entry is not None:
                _append_runtime_edge_action(
                    failing_entry,
                    title_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Показать ошибочную upstream-связь"),
                    description_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Выберите upstream-связь, которая привела к текущей runtime-ошибке"),
                    priority=1275,
                )
            elif current_type.startswith("if_"):
                if bool(current_debug.get("selected_branch_missing")) and condition_entry is not None:
                    _append_runtime_edge_action(
                        condition_entry,
                        title_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Показать условную связь"),
                        description_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Выберите условную связь, которая привела к пустой выбранной ветке control-flow"),
                        priority=1268,
                    )
                elif bool(current_debug.get("used_fallback")) and fallback_entry is not None:
                    _append_runtime_edge_action(
                        fallback_entry,
                        title_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Показать fallback-ветку"),
                        description_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Выберите fallback-ветку, которая заменила пустую выбранную ветку"),
                        priority=1268,
                    )
                if rejected_entry is not None:
                    _append_runtime_edge_action(
                        rejected_entry,
                        title_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Показать отклонённую ветку"),
                        description_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Выберите ветку, которая была отклонена или не использовалась"),
                        priority=1245,
                    )
                elif condition_entry is not None and str(current_debug.get("selected_branch") or "").strip():
                    _append_runtime_edge_action(
                        condition_entry,
                        title_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Показать условную связь"),
                        description_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Выберите условную связь, которая определила текущую control-flow ветку"),
                        priority=1238,
                    )
            elif current_type.startswith("merge_"):
                if rejected_entry is not None:
                    _append_runtime_edge_action(
                        rejected_entry,
                        title_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Показать отсутствующий вход merge"),
                        description_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Выберите более слабую входящую ветку merge для текущего шага выполнения"),
                        priority=1248,
                    )
                elif failing_entry is not None:
                    _append_runtime_edge_action(
                        failing_entry,
                        title_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Показать ошибочный вход merge"),
                        description_prefix=QCoreApplication.translate('MethodFlowRecommendations', "Выберите вход merge, который сломался выше по потоку"),
                        priority=1248,
                    )

        if interesting_edges:
            edge_entry = sorted(interesting_edges, key=_edge_priority)[0]
            edge_id = str(edge_entry.get("id") or "").strip()
            if edge_id and not (selected_kind == "edge" and selected_id == edge_id):
                source_port = str(edge_entry.get("source_port_key") or "?")
                target_port = str(edge_entry.get("target_port_key") or "?")
                state = str(edge_entry.get("state") or "payload").strip()
                actions.append(
                    _RecommendedAction(
                        action_id=f"runtime-edge:{edge_id}",
                        title=QCoreApplication.translate('MethodFlowRecommendations', "Показать runtime-связь: {source} -> {target}").format(
                            source=source_port,
                            target=target_port,
                        ),
                        description=QCoreApplication.translate('MethodFlowRecommendations',
                            "Выберите наиболее подходящий видимый payload runtime-связи ({state}) для просмотра."
                        ).format(state=state),
                        kind="runtime_select_edge",
                        priority=1250 if str(state or "") in {"error", "fallback", "rejected"} else 1190,
                        metadata={"edge_id": edge_id},
                    )
                )
        return actions


    @staticmethod
    def _repair_priority(severity: str) -> int:
        normalized = str(severity or "").strip().lower()
        if normalized == "blocker":
            return 1100
        if normalized == "warning":
            return 900
        if normalized == "note":
            return 700
        return 600


    def _build_recommended_actions(
        self,
        *,
        validation,
        repair_suggestions=None,
    ) -> list[_RecommendedAction]:
        actions: list[_RecommendedAction] = []
        actions.extend(self._build_runtime_recommended_actions())
        selected_node = self.graph_view.get_selected_node()
        if selected_node is not None:
            candidates = self._suggested_fix_candidates_for_node(str(selected_node.id or ""))
            if candidates:
                first = candidates[0]
                actions.append(
                    _RecommendedAction(
                        action_id=f"fix:{selected_node.id}",
                        title=QCoreApplication.translate('MethodFlowRecommendations', "Применить предложенное исправление: {title}").format(title=first.title),
                        description=QCoreApplication.translate('MethodFlowRecommendations', "Вставьте {fix}, чтобы обновить устаревшие входы у {node}.").format(
                            fix=first.title,
                            node=selected_node.title,
                        ),
                        kind="apply_selected_fix",
                        priority=1300,
                        metadata={"node_id": str(selected_node.id or "")},
                    )
                )

        blocker_count = count_validation_findings(self._validation_findings, "blocker")
        warning_count = count_validation_findings(self._validation_findings, "warning")
        if blocker_count > 0:
            actions.append(
                _RecommendedAction(
                    action_id="jump:blocker",
                    title=QCoreApplication.translate('MethodFlowRecommendations', "Проверить следующий блокер ({count})").format(count=blocker_count),
                    description=QCoreApplication.translate('MethodFlowRecommendations', "Перейдите к следующему блокеру в навигаторе проверки."),
                    kind="jump_validation",
                    priority=1200,
                    metadata={"severity": "blocker"},
                )
            )
        elif warning_count > 0:
            actions.append(
                _RecommendedAction(
                    action_id="jump:warning",
                    title=QCoreApplication.translate('MethodFlowRecommendations', "Проверить следующее предупреждение ({count})").format(count=warning_count),
                    description=QCoreApplication.translate('MethodFlowRecommendations', "Перейдите к следующему предупреждению в навигаторе проверки."),
                    kind="jump_validation",
                    priority=850,
                    metadata={"severity": "warning"},
                )
            )

        for suggestion in list(repair_suggestions or [])[:3]:
            actions.append(
                _RecommendedAction(
                    action_id=f"repair:{suggestion.repair_id}",
                    title=f"Repair: {suggestion.title}",
                    description=str(suggestion.description or "").strip(),
                    kind="repair",
                    priority=self._repair_priority(getattr(suggestion, "severity", "")),
                    metadata={"repair_id": str(suggestion.repair_id or "")},
                )
            )

        node_count = len(self._graph_spec.nodes or [])
        snippet_priority_base = 800 if node_count <= 2 else 620
        for index, snippet in enumerate(self._recent_snippets(limit=2)):
            actions.append(
                _RecommendedAction(
                    action_id=f"snippet:{snippet.snippet_id}",
                    title=QCoreApplication.translate('MethodFlowRecommendations', "Вставить недавний фрагмент: {title}").format(title=snippet.title),
                    description=str(snippet.description or "").strip(),
                    kind="snippet",
                    priority=snippet_priority_base - index * 5,
                    metadata={"snippet_id": str(snippet.snippet_id or "")},
                )
            )

        recent_node_limit = 2 if node_count <= 6 else 1
        for index, node_type in enumerate(self._recent_node_types[:recent_node_limit]):
            descriptor = get_graph_node_catalog(graph_spec_cv_mode(self._graph_spec)).get(
                str(node_type or "").strip()
            )
            if descriptor is None:
                continue
            actions.append(
                _RecommendedAction(
                    action_id=f"recent-node:{node_type}",
                    title=QCoreApplication.translate(
                        "CVMessages",
                        "Быстро добавить недавний узел: {title}",
                    ).format(title=control_title(node_type, descriptor.title)),
                    description=QCoreApplication.translate(
                        "CVMessages",
                        "Добавить недавно использованный тип узла `{node_type}`.",
                    ).format(node_type=node_type),
                    kind="add_node_type",
                    priority=560 - index * 5,
                    metadata={"node_type": str(node_type or "")},
                )
            )

        if node_count <= 4:
            for index, node_type in enumerate(sorted(self._favorite_node_types)[:2]):
                descriptor = get_graph_node_catalog(graph_spec_cv_mode(self._graph_spec)).get(
                    str(node_type or "").strip()
                )
                if descriptor is None:
                    continue
                actions.append(
                    _RecommendedAction(
                        action_id=f"favorite-node:{node_type}",
                        title=QCoreApplication.translate(
                            "CVMessages",
                            "Быстро добавить избранный узел: {title}",
                        ).format(title=control_title(node_type, descriptor.title)),
                        description=QCoreApplication.translate(
                            "CVMessages",
                            "Добавить избранный тип узла `{node_type}`.",
                        ).format(node_type=node_type),
                        kind="add_node_type",
                        priority=500 - index * 5,
                        metadata={"node_type": str(node_type or "")},
                    )
                )

        deduped: dict[str, _RecommendedAction] = {}
        for action in sorted(actions, key=lambda item: (-int(item.priority), str(item.title or ""))):
            deduped.setdefault(str(action.action_id or ""), action)
        return list(deduped.values())[:5]


    def _refresh_recommended_actions(
        self,
        *,
        validation=None,
        repair_suggestions=None,
    ) -> None:
        if validation is None:
            snapshot = getattr(self, "_analysis_snapshot", None)
            validation = snapshot.validation if snapshot is not None else analyze_graph_spec(self._graph_spec)
        actions = self._build_recommended_actions(
            validation=validation,
            repair_suggestions=repair_suggestions if repair_suggestions is not None else self._repair_suggestions,
        )
        self._recommended_actions = actions
        if not actions:
            self.recommended_actions_hint.setText(
                QCoreApplication.translate('MethodFlowRecommendations', "Сейчас нет контекстных действий. Продолжайте редактирование или используйте Быстрое добавление / Фрагменты.")
            )
        else:
            self.recommended_actions_hint.setText(
                QCoreApplication.translate('MethodFlowRecommendations', "Контекстные следующие шаги на основе текущего выбора, проверки, исправлений и недавнего использования.")
            )
        for index, button in enumerate(self.recommended_action_buttons):
            if index >= len(actions):
                button.setVisible(False)
                button.setToolTip("")
                button.setText("")
                continue
            action = actions[index]
            button.setVisible(True)
            button.setText(str(action.title or QCoreApplication.translate('MethodFlowRecommendations', "Действие")))
            tooltip = str(action.description or action.title or "")
            button.setToolTip(plain_tooltip_html(tooltip) if tooltip else "")


    def _trigger_recommended_action(self, index: int) -> None:
        if index < 0 or index >= len(self._recommended_actions):
            return
        action = self._recommended_actions[index]
        metadata = dict(action.metadata or {})
        kind = str(action.kind or "").strip()
        if kind == "apply_selected_fix":
            node_id = str(metadata.get("node_id") or "").strip()
            if node_id:
                self.graph_view.select_node(node_id)
            self._apply_selected_node_suggested_fix()
            return
        if kind == "jump_validation":
            severity = str(metadata.get("severity") or "warning").strip() or "warning"
            self._jump_to_next_validation_finding(severity)
            return
        if kind == "runtime_set_step":
            try:
                step_index = int(metadata.get("step_index"))
            except Exception as exc:
                logger.debug("Method-flow recommendations: invalid runtime_set_step metadata=%s", metadata, exc_info=exc)
                return
            self._set_runtime_step_index(step_index)
            return
        if kind == "runtime_select_node":
            node_id = str(metadata.get("node_id") or "").strip()
            if node_id:
                self.graph_view.select_node(node_id)
                self.inspectors_tabs.setCurrentIndex(0)
            return
        if kind == "runtime_apply_fix":
            node_id = str(metadata.get("node_id") or "").strip()
            if node_id:
                self.graph_view.select_node(node_id)
                self.inspectors_tabs.setCurrentIndex(0)
                self._apply_suggested_fix_for_node(node_id, show_missing_message=False)
            return
        if kind == "runtime_select_edge":
            edge_id = str(metadata.get("edge_id") or "").strip()
            if edge_id:
                self.graph_view.select_edge(edge_id)
                self.inspectors_tabs.setCurrentIndex(0)
            return
        if kind == "runtime_focus_diff":
            self.runtime_diff.setFocus(Qt.FocusReason.ShortcutFocusReason)
            return
        if kind == "runtime_pin_current":
            self._pin_current_runtime_step()
            return
        if kind == "runtime_jump_pinned":
            self._jump_to_pinned_runtime_step()
            return
        if kind == "runtime_full":
            self._runtime_step_full()
            return
        if kind == "repair":
            repair_id = str(metadata.get("repair_id") or "").strip()
            suggestion = next(
                (item for item in (self._repair_suggestions or []) if str(item.repair_id or "") == repair_id),
                None,
            )
            if suggestion is not None:
                self._apply_repair_suggestion(suggestion)
            return
        if kind == "snippet":
            snippet_id = str(metadata.get("snippet_id") or "").strip()
            if snippet_id:
                self._insert_snippet(snippet_id, scene_pos=QPointF(*self._suggest_new_node_position()))
            return
        if kind == "add_node_type":
            node_type = str(metadata.get("node_type") or "").strip()
            if node_type:
                self._add_node_type(node_type, position=self._suggest_new_node_position())
