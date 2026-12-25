import logging
from typing import Optional

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType
from screen_selector.selector.ui.dataset_area_relation_warning import (
    choose_dataset_area_relation,
    relation_for_dataset_choice,
)

# GraphManager is expected to be passed in from outside,
# to avoid circular dependencies with core.
# from ..core.selection_manager import GraphManager # We will not do that for now

logger = logging.getLogger(__name__)


class ConnectionUIManager:
    """
    Manages the process of creating and changing relations between elements through the UI.
    """

    def __init__(self, graph_manager, main_window=None):
        """
        Initializes the connection manager.

        Args:
            graph_manager: GraphManager instance for interacting with the graph.
            main_window: MainWindow instance (optional, for future UI interactions such as dialogs).
        """
        self.graph_manager = graph_manager
        self.main_window = (
            main_window  # For future dialogs or status bar updates
        )

        self.source_node_id: Optional[int] = None
        self.is_connecting_active: bool = False  # Flag that we are in relation creation mode

        # For future extensions:
        # self.connection_type: str = "directed" # "directed", "undirected", "custom"
        # self.edge_attributes: dict = {}

    def _relation_service(self) -> RelationService:
        elements_map = getattr(self.graph_manager, "elements", {})
        if not isinstance(elements_map, dict):
            elements_map = {}
        canvas = getattr(self.main_window, "canvas_controller", None)
        return RelationService(
            graph_manager=self.graph_manager,
            elements_map=elements_map,
            features_map=getattr(canvas, "features_map", {}),
            mutation_guard=getattr(canvas, "require_objects_unlocked", None),
            feature_profile_owner=self.main_window,
        )

    def set_connection_mode(self, active: bool):
        """
        Activates or deactivates relation creation mode.
        Deactivation resets the current source selection state.
        """
        self.is_connecting_active = active
        if not active:
            self.reset_connection_state()
        logger.debug(f"Relation creation mode: {'active' if active else 'inactive'}")

    def reset_connection_state(self):
        """Resets the source node selection state."""
        if self.source_node_id is not None:
            logger.debug(
                f"Choice of source node {self.source_node_id} for the relation canceled."
            )
            # DEPRECATED: hook for visual node highlighting.
            # main_window.canvas.update_visual_feedback_for_node is not used; ready to be removed.
            # if self.main_window and hasattr(self.main_window, 'canvas'):
            #      self.main_window.canvas.update_visual_feedback_for_node(self.source_node_id, 'normal')
        self.source_node_id = None
        # self.edge_attributes = {} # If there will be attributes

    def handle_node_click(self, clicked_node_id: Optional[int]) -> bool:
        """
        Handles a click on a node in relation creation mode.

        Args:
            clicked_node_id: ID of the clicked node. None if the click was not on a node.

        Returns:
            bool: True if an attempt to create an edge was made (successful or not).
                  False if only the source node was chosen or the choice was reset.
        """
        if not self.is_connecting_active:
            logger.warning("Attempt to handle a relation click while the mode is inactive.")
            return False

        if clicked_node_id is None:
            logger.debug(
                "The click in relation mode did not hit a node. The current source was reset."
            )
            self.reset_connection_state()
            return False

        if self.source_node_id is None:
            # First click: choose the source node
            self.source_node_id = clicked_node_id
            logger.info(f"Source node chosen for the relation: {self.source_node_id}")
            # DEPRECATED: visual feedback through canvas.update_visual_feedback_for_node
            # if self.main_window and hasattr(self.main_window, 'canvas'):
            #      self.main_window.canvas.update_visual_feedback_for_node(self.source_node_id, 'source_selected')
            if self.main_window and hasattr(self.main_window, "update_status_bar"):
                self.main_window.update_status_bar(
                    QCoreApplication.translate(
                        "ConnectionUIManager",
                        "Выбран узел-источник {node_id}. Кликните на целевой узел.",
                    ).format(node_id=self.source_node_id)
                )
            return False

        elif self.source_node_id == clicked_node_id:
            # Another click on the source node: cancel the choice
            logger.info(
                f"Choice of source node {self.source_node_id} for the relation canceled."
            )
            self.reset_connection_state()
            if self.main_window and hasattr(self.main_window, "update_status_bar"):
                self.main_window.update_status_bar(
                    QCoreApplication.translate(
                        "ConnectionUIManager",
                        "Выбор узла-источника отменен.",
                    )
                )
            return False

        else:
            # Second click: choose the target node and create the edge
            target_node_id = clicked_node_id
            logger.info(
                f"Target node chosen for the relation: {target_node_id}. Attempting to create edge {self.source_node_id} -> {target_node_id}."
            )

            # In the future a dialog for choosing the edge type/direction can be opened here
            # connection_properties = self.get_connection_properties_from_user(self.source_node_id, target_node_id)
            # if connection_properties is None: # The user canceled
            #     self.reset_connection_state()
            #     return False

            # Create a directed edge with the current GraphManager API
            properties = {"ui_created": True, "creation_mode": "manual_connection"}
            service = self._relation_service()
            choice = choose_dataset_area_relation(
                parent=self.main_window,
                elements=(
                    service.elements_map.get(str(item))
                    for item in (self.source_node_id, target_node_id)
                ),
                settings_manager=getattr(self.main_window, "settings_manager", None),
            )
            if choice is None:
                self.reset_connection_state()
                return True
            source = EdgeEndpoint.element(self.source_node_id)
            target = EdgeEndpoint.element(target_node_id)
            edge_type, properties = relation_for_dataset_choice(
                choice,
                source,
                target,
                EdgeType.ASSOCIATION,
                service.elements_map,
                properties,
            )
            new_edge = service.create_edge(
                source=source,
                target=target,
                edge_type=edge_type,
                description=QCoreApplication.translate("SelectorMessages", "Связь создана через UI"),
                properties=properties,
            )

            if new_edge:
                logger.info(
                    f"Edge created successfully: {self.source_node_id} -> {target_node_id}"
                )
                if self.main_window and hasattr(self.main_window, "update_status_bar"):
                    self.main_window.update_status_bar(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Создана связь: {source_node_id} → {target_node_id}",
                        ).format(source_node_id=self.source_node_id, target_node_id=target_node_id)
                    )
                if self.main_window and hasattr(
                    self.main_window, "canvas"
                ):  # Update Canvas to show the new edge
                    self.main_window.canvas.update()
            else:
                logger.warning(
                    f"Failed to create edge: {self.source_node_id} -> {target_node_id}"
                )
                if self.main_window and hasattr(self.main_window, "update_status_bar"):
                    self.main_window.update_status_bar(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Ошибка создания связи: {source_node_id} → {target_node_id}",
                        ).format(source_node_id=self.source_node_id, target_node_id=target_node_id)
                    )

            # Reset the source node for the next operation,
            # but first remove the "source" highlight from it
            # DEPRECATED: resetting visual feedback through canvas.update_visual_feedback_for_node
            # if self.main_window and hasattr(self.main_window, 'canvas'):
            #      self.main_window.canvas.update_visual_feedback_for_node(self.source_node_id, 'normal')
            self.source_node_id = None  # Reset after the connection attempt
            return True  # There was an attempt to create an edge

    # --- Methods for future extension ---
    # def get_connection_properties_from_user(self, source_id, target_id):
    #     """ Opens a dialog for configuring the edge properties (direction, type, attributes). """
    #     if not self.main_window:
    #         logger.warning("MainWindow was not provided, cannot open the connection properties dialog.")
    #         # By default create a directed edge without extra attributes
    #         return {"source": source_id, "target": target_id, "attributes": {"type": "default_directed"}}

    #     # The logic that calls the QDialog will go here
    #     # dialog = ConnectionPropertiesDialog(self.main_window, source_id, target_id)
    #     # if dialog.exec():
    #     #     return dialog.get_properties()
    #     # else:
    #     #     return None
    #     pass

    def get_source_node_id(self) -> Optional[int]:
        """Returns the ID of the currently chosen source node, if there is one."""
        return self.source_node_id
