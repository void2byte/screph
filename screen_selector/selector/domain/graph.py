"""
The module contains a simplified class for managing selected elements
using the NetworkX library.
"""

from typing import List, Dict, Optional, Tuple, Any, Set
import logging
import sys
import networkx as nx
import uuid

# Import ScreenElement from the models module instead of a local definition
from screen_selector.selector.domain.models import (
    ScreenElement,
    Edge,
    EdgeEndpoint,
    EdgeType,
)  # Added Edge, EdgeType
from screph_process.messages import translate

# Configure the logger with direct output to the console
logger = logging.getLogger(__name__)


class GraphManager:
    """Manager for element selection and their hierarchical relations using a graph structure."""

    def __init__(self):
        self.elements: Dict[str, ScreenElement] = {}  # numeric id -> element
        self.edge_objects: Dict[str, Edge] = {}
        self.graph = nx.DiGraph()  # Directed graph representing the hierarchy
        self._next_numeric_id: int = 1  # Counter for numeric IDs, starts at 1
        self._reserved_subject_numeric_ids: Set[str] = set()
        self.uuid_to_numeric_id_map: Dict[str, str] = (
            {}
        )  # Map of element UUID -> numeric ID
        self._next_created_sequence: int = 1
        logger.debug("GraphManager initialized using NetworkX")

    def allocate_subject_numeric_id(
        self,
        occupied_ids: Optional[Set[str]] = None,
    ) -> str:
        occupied = {
            str(item)
            for item in (occupied_ids or set())
            if str(item).isdigit()
        }
        occupied.update(self._reserved_subject_numeric_ids)
        occupied.update(str(item) for item in self.elements)
        candidate = max(1, int(self._next_numeric_id))
        while str(candidate) in occupied:
            candidate += 1
        numeric_id = str(candidate)
        self._reserved_subject_numeric_ids.add(numeric_id)
        self._next_numeric_id = candidate + 1
        return numeric_id

    def reserve_subject_numeric_id(self, numeric_id: object) -> bool:
        normalized = str(numeric_id or "").strip()
        if not normalized.isdigit() or int(normalized) < 1:
            logger.error(
                "GraphManager: subject numeric id must be a positive integer: %r",
                numeric_id,
            )
            return False
        if normalized in self._reserved_subject_numeric_ids:
            logger.error(
                "GraphManager: subject numeric id is already reserved: %s",
                normalized,
            )
            return False
        self._reserved_subject_numeric_ids.add(normalized)
        self._next_numeric_id = max(self._next_numeric_id, int(normalized) + 1)
        return True

    def add_element(self, element: ScreenElement) -> str:
        """Adds a new element. Uses element.id if it is provided, valid and not taken.
        Otherwise generates a new numeric ID. Returns the numeric ID, or an empty string on error.
        """
        if not element.uuid_val:
            logger.error(
                f"GraphManager: Element arrives without uuid_val. Generating a new UUID for the element named {element.name}."
            )
            element.uuid_val = str(uuid.uuid4())

        proposed_numeric_id_str: Optional[str] = None
        id_from_element = getattr(element, "id", None)

        if (
            id_from_element is not None
            and isinstance(id_from_element, str)
            and id_from_element.isdigit()
        ):
            if id_from_element not in self.elements:
                proposed_numeric_id_str = id_from_element
                logger.debug(
                    f"GraphManager: Using the proposed ID from the element: {proposed_numeric_id_str} for UUID {element.uuid_val}"
                )
            else:
                # Conflict with the ID from the file if it is already taken by another element (different UUID)
                if self.elements[id_from_element].uuid_val != element.uuid_val:
                    logger.warning(
                        f"GraphManager: The proposed ID from the file '{id_from_element}' for UUID {element.uuid_val} is already taken by the element with UUID {self.elements[id_from_element].uuid_val}. A new ID will be generated."
                    )
                else:
                    # This is the same element (same UUID), added again with the same ID. It may be OK on reload.
                    proposed_numeric_id_str = id_from_element
                    logger.debug(
                        f"GraphManager: Element with UUID {element.uuid_val} and ID {id_from_element} already exists. Adding again with the same ID."
                    )

        if proposed_numeric_id_str is None:
            proposed_numeric_id_str = self.allocate_subject_numeric_id()
            logger.debug(
                f"GraphManager: Generating a new ID: {proposed_numeric_id_str} for UUID {element.uuid_val}"
            )
        elif proposed_numeric_id_str not in self.elements:
            if not self.reserve_subject_numeric_id(proposed_numeric_id_str):
                logger.error(
                    "GraphManager: element id %s conflicts with another subject.",
                    proposed_numeric_id_str,
                )
                return ""

        # At this point proposed_numeric_id_str must be unique and ready to use
        numeric_id_str = proposed_numeric_id_str

        # Check for an unlikely numeric ID conflict (if the counter works incorrectly)
        # This check matters less if proposed_numeric_id_str is already checked or generated unique
        # if numeric_id_str in self.elements and self.elements[numeric_id_str].uuid_val != element.uuid_val:
        #     logger.critical(f"GraphManager: CRITICAL ERROR - Numeric ID conflict! ID '{numeric_id_str}' is already used by the element with UUID {self.elements[numeric_id_str].uuid_val}. New element UUID: {element.uuid_val}. This should not happen. Addition cancelled.")
        #     return "" # Explicit sign of a serious error

        original_id_before_assign = element.id  # Keep it in case of a rollback
        element.id = numeric_id_str
        element.display_id = (
            numeric_id_str  # Use the same numeric ID for display
        )
        self._ensure_created_sequence(element)

        # Temporarily add to the elements dictionary. If an error occurs in the graph, roll back.
        self.elements[element.id] = element

        try:
            # Add a node to the graph with attributes (using the numeric ID)
            self.graph.add_node(
                element.id,  # Numeric ID
                label=element.name or translate(
                    "SelectorMessages",
                    "Элемент {id}",
                ).format(id=element.id),
                uuid_val=element.uuid_val,  # Store the UUID in the node data for reference
                data=element,  # The element object itself
            )

            parent_id = getattr(
                element, "parent_id", None
            )  # parent_id must be a numeric ID

            if parent_id is not None and parent_id in self.elements:
                # Make sure the parent node also exists in the graph
                if not self.graph.has_node(parent_id):
                    logger.error(
                        f"GraphManager: Parent node {parent_id} for element {element.id} not found in the graph, although the parent element is in self.elements. The edge will not be created."
                    )
                else:
                    self.graph.add_edge(
                        parent_id, element.id, relationship="parent-child"
                    )
                    parent_element = self.elements[parent_id]
                    if element.id not in parent_element.children_ids:
                        parent_element.children_ids.append(element.id)

            if element.uuid_val and element.id is not None:
                self.uuid_to_numeric_id_map[element.uuid_val] = str(element.id)
                logger.debug(
                    f"GraphManager: Added an entry to uuid_map: {element.uuid_val} -> {element.id}"
                )

            logger.debug(
                f"GraphManager: Successfully added element with numeric ID {element.id} (UUID: {element.uuid_val}), size {element.width}x{element.height}"
            )
            # Update _next_numeric_id so that it is greater than the current maximum ID
            self._next_numeric_id = max(self._next_numeric_id, int(numeric_id_str) + 1)
            return element.id  # Return the assigned numeric ID

        except Exception as e:
            logger.error(
                f"GraphManager: Error while adding an element (numeric ID {numeric_id_str}, UUID {element.uuid_val}) to the graph or while setting up relations: {e}"
            )
            # Roll back the element's addition to the dictionary if something went wrong in try
            if (
                element.id in self.elements
                and self.elements[element.id].uuid_val == element.uuid_val
            ):  # Make sure we remove exactly the element we tried to add/update
                del self.elements[element.id]
            # If the node was added to the graph but then an error occurred, remove it as well
            if self.graph.has_node(element.id):
                self.graph.remove_node(element.id)

            element.id = original_id_before_assign  # Restore the element's original ID, if it had one
            return ""  # Explicit sign of an error during addition

    def _ensure_created_sequence(self, element: ScreenElement) -> None:
        properties = getattr(element, "properties", None)
        if not isinstance(properties, dict):
            properties = {}
            element.properties = properties
        raw_value = properties.get("created_sequence")
        try:
            created_sequence = int(str(raw_value))
        except Exception:
            created_sequence = 0
        if created_sequence <= 0:
            created_sequence = self._next_created_sequence
            properties["created_sequence"] = created_sequence
        self._next_created_sequence = max(
            self._next_created_sequence,
            created_sequence + 1,
        )

    def get_element_by_id(self, element_id: str) -> Optional[ScreenElement]:
        """Returns an element by its numeric ID."""
        return self.elements.get(element_id)

    def get_element_by_uuid(self, uuid_val: str) -> Optional[ScreenElement]:
        """Returns an element by its UUID."""
        for element in self.elements.values():
            if element.uuid_val == uuid_val:
                return element
        return None

    def get_all_elements_flat(self) -> List[ScreenElement]:
        """Returns a flat list of all elements."""
        return list(self.elements.values())

    def remove_element(self, element_id: str, remove_children: bool = False) -> bool:
        """Removes an element by its numeric ID."""
        element_to_remove = self.elements.get(element_id)
        if not element_to_remove:
            logger.warning(
                f"GraphManager: Attempt to remove a non-existent element with numeric ID: {element_id}"
            )
            return False

        # Removal from the graph and from the elements dictionary
        children_to_handle = []
        if self.graph.has_node(element_id):
            # Collect the descendants before removing the node from the graph
            children_to_handle = list(self.graph.successors(element_id))
            self.graph.remove_node(element_id)

        if element_id in self.elements:  # Check before removing
            del self.elements[element_id]
            logger.info(
                f"GraphManager: Element with numeric ID {element_id} (UUID: {element_to_remove.uuid_val}) removed."
            )
            if (
                element_to_remove.uuid_val
                and element_to_remove.uuid_val in self.uuid_to_numeric_id_map
            ):
                del self.uuid_to_numeric_id_map[element_to_remove.uuid_val]
                logger.debug(
                    f"GraphManager: Removed the entry from uuid_map for UUID {element_to_remove.uuid_val}"
                )
        else:
            logger.warning(
                f"GraphManager: Element with numeric ID {element_id} not found in self.elements during an attempt to remove it (possibly already removed, or an error)."
            )
            # If the element is not in the dictionary but could be in the graph, the graph is handled.
            # Return False if the main storage did not contain the element.
            return False

        # Update parent_id of the immediate descendants (they are left without a parent)
        # or remove them if remove_children=True
        for child_id in children_to_handle:  # child_id is already numeric here
            child_element = self.elements.get(child_id)
            if child_element:
                if remove_children:
                    logger.info(
                        f"GraphManager: Recursive removal of descendant {child_id} of element {element_id}"
                    )
                    self.remove_element(child_id, remove_children=True)
                else:
                    child_element.parent_id = None

        # Remove the element from its parent's children_ids list (if the parent exists)
        parent_id = element_to_remove.parent_id
        if parent_id and parent_id in self.elements:
            parent_element = self.elements[parent_id]
            if element_id in parent_element.children_ids:
                parent_element.children_ids.remove(element_id)

        # Remove all edges connected to this element
        edges_to_remove_ids = [
            edge.id
            for edge in self.edge_objects.values()
            if edge.source == EdgeEndpoint.element(element_id)
            or edge.target == EdgeEndpoint.element(element_id)
        ]
        for edge_id_to_remove in edges_to_remove_ids:
            if edge_id_to_remove in self.edge_objects:
                del self.edge_objects[edge_id_to_remove]
                logger.debug(
                    f"GraphManager: Edge object {edge_id_to_remove} removed because it is connected to element {element_id}."
                )

        return True

    def clear_all_data(self) -> None:
        """Clears all data: elements, edges, graph; resets the counters."""
        self.elements.clear()
        self.edge_objects.clear()
        self.graph = nx.DiGraph()
        self._next_numeric_id = 1
        self._reserved_subject_numeric_ids.clear()
        self.uuid_to_numeric_id_map.clear()  # Clearing the UUID map
        logger.info(
            "GraphManager: All data cleared (elements, edges, graph, counters reset)."
        )

    def get_children(self, parent_id: str) -> List[ScreenElement]:
        """Returns the list of child elements for the specified numeric parent_id."""
        if parent_id not in self.elements:
            return []
        if self.graph.has_node(parent_id):
            child_ids = list(self.graph.successors(parent_id))
            return [
                self.elements[child_id]
                for child_id in child_ids
                if child_id in self.elements
            ]
        return []

    def get_parent(self, child_id: str) -> Optional[ScreenElement]:
        """Returns the parent element for the specified numeric child_id."""
        child_element = self.elements.get(child_id)
        if (
            child_element
            and child_element.parent_id
            and child_element.parent_id in self.elements
        ):
            return self.elements[child_element.parent_id]
        return None

    def add_edge_object(self, edge: Edge) -> Optional[Edge]:
        """Stores a subject relation and mirrors only hierarchy into nx.DiGraph."""
        if not isinstance(edge, Edge) or not edge.id:
            logger.error(
                f"GraphManager: Attempt to add an invalid Edge object: {edge}"
            )
            return None
        if edge.edge_type == EdgeType.DATASET_MODEL:
            from screen_selector.selector.domain.dataset_relations import (
                canonical_dataset_model_endpoints,
                validate_dataset_model_properties,
            )

            source, target, properties = canonical_dataset_model_endpoints(
                edge.source, edge.target, edge.properties, self.elements
            )
            validate_dataset_model_properties(edge.edge_type, source, target, properties)
            edge = Edge(
                source=source,
                target=target,
                id=edge.id,
                edge_type=edge.edge_type,
                description=edge.description,
                properties=properties,
            )
        existing_by_id = self.edge_objects.get(edge.id)
        if existing_by_id is not None and (
            existing_by_id.source != edge.source
            or existing_by_id.target != edge.target
            or existing_by_id.edge_type != edge.edge_type
        ):
            logger.error(
                "GraphManager: refusing to repurpose edge UUID %s from %s/%s/%s "
                "to %s/%s/%s; use RelationService transition methods.",
                edge.id,
                existing_by_id.source,
                existing_by_id.target,
                existing_by_id.edge_type,
                edge.source,
                edge.target,
                edge.edge_type,
            )
            return None

        self.edge_objects[edge.id] = edge

        if edge.edge_type != EdgeType.HIERARCHY:
            logger.debug(
                "GraphManager: stored subject edge %s (%s:%s -> %s:%s).",
                edge.id,
                getattr(edge.source.kind, "value", edge.source.kind),
                edge.source.id,
                getattr(edge.target.kind, "value", edge.target.kind),
                edge.target.id,
            )
            return edge

        if not edge.is_element_pair:
            logger.error(
                "GraphManager: hierarchy edge %s has non-element endpoints.",
                edge.id,
            )
            self.edge_objects.pop(edge.id, None)
            return None
        if not self.graph.has_node(edge.source.id):
            logger.error(
                "GraphManager: hierarchy source element %s for edge %s is missing.",
                edge.source.id,
                edge.id,
            )
            self.edge_objects.pop(edge.id, None)
            return None
        if not self.graph.has_node(edge.target.id):
            logger.error(
                "GraphManager: hierarchy target element %s for edge %s is missing.",
                edge.target.id,
                edge.id,
            )
            self.edge_objects.pop(edge.id, None)
            return None

        graph_edge_attrs = {
            "edge_id": edge.id,
            "type": (
                edge.edge_type.value
                if hasattr(edge.edge_type, "value")
                else str(edge.edge_type)
            ),
            "description": edge.description,
        }

        if self.graph.has_edge(edge.source.id, edge.target.id):
            logger.info(
                f"GraphManager: Edge ({edge.source.id} -> {edge.target.id}) already exists in nx.DiGraph. Updating attributes for edge_id: {edge.id}"
            )
            self.graph.edges[edge.source.id, edge.target.id].update(
                graph_edge_attrs
            )
        else:
            self.graph.add_edge(
                edge.source.id, edge.target.id, **graph_edge_attrs
            )

        logger.debug(
            f"GraphManager: Added hierarchy Edge {edge.id} ({edge.source.id} -> {edge.target.id})"
        )
        return edge

    def add_edge(
        self,
        source: EdgeEndpoint,
        target: EdgeEndpoint,
        edge_type: EdgeType = EdgeType.ASSOCIATION,
        description: str = "",
        edge_id: Optional[str] = None,
        properties: Optional[Dict[str, Any]] = None,
    ) -> Optional[Edge]:
        """
        Adds a directed edge source_id → target_id (numeric node IDs).
        Creates an Edge object and adds it to the storage.
        The ID of the edge itself (edge.id) remains a UUID.
        """
        if not isinstance(source, EdgeEndpoint) or not isinstance(target, EdgeEndpoint):
            logger.error("GraphManager: edge endpoints must be EdgeEndpoint instances.")
            return None
        if edge_type == EdgeType.DATASET_MODEL:
            from screen_selector.selector.domain.dataset_relations import (
                canonical_dataset_model_endpoints,
                validate_dataset_model_properties,
            )

            source, target, properties = canonical_dataset_model_endpoints(
                source, target, dict(properties or {}), self.elements
            )
            validate_dataset_model_properties(edge_type, source, target, properties)
        if source == target:
            logger.warning(
                "GraphManager: refusing self edge %s:%s.", getattr(source.kind, "value", source.kind), source.id
            )
            return None
        if edge_type == EdgeType.HIERARCHY:
            if getattr(source.kind, "value", source.kind) != "element" or getattr(target.kind, "value", target.kind) != "element":
                logger.error("GraphManager: hierarchy requires element endpoints.")
                return None
            if source.id not in self.elements or target.id not in self.elements:
                logger.error(
                    "GraphManager: hierarchy endpoints are missing: %s -> %s.",
                    source.id,
                    target.id,
                )
                return None

        new_edge_id = edge_id if edge_id else str(uuid.uuid4())

        if new_edge_id in self.edge_objects:
            existing_edge = self.edge_objects[new_edge_id]
            logger.error(
                "GraphManager: edge UUID already exists: %s (%s -> %s, %s).",
                new_edge_id,
                existing_edge.source,
                existing_edge.target,
                existing_edge.edge_type,
            )
            return None

        new_edge = Edge(
            id=new_edge_id,
            source=source,
            target=target,
            edge_type=edge_type,
            description=description,
            properties=properties if properties is not None else {},
        )
        return self.add_edge_object(new_edge)

    def sync_elements_from_cache(self, elements_map: Dict[str, ScreenElement]):
        """
        Synchronizes GraphManager with elements loaded externally (e.g. from DataManager).
        Assumes that elements_map contains elements with numeric id and uuid_val already assigned.
        Restores the graph and the parent/child relations.
        """
        self.clear_all_data()

        max_id_val = -1
        temp_elements_with_parents = []

        for numeric_id_str, element in elements_map.items():
            if not element.id:
                logger.warning(
                    f"GraphManager.sync: Element with UUID {element.uuid_val} arrived without a numeric ID. Skipping."
                )
                continue
            if element.id != numeric_id_str:
                logger.warning(
                    f"GraphManager.sync: Element key '{numeric_id_str}' in elements_map does not match element.id '{element.id}'. element.id is used. UUID: {element.uuid_val}"
                )

            # Make sure element.id is used as the key for self.elements
            current_id_to_use = element.id
            if not self.reserve_subject_numeric_id(current_id_to_use):
                logger.error(
                    "GraphManager.sync: duplicate or invalid subject numeric id %s.",
                    current_id_to_use,
                )
                continue

            self.elements[current_id_to_use] = element
            self.graph.add_node(
                current_id_to_use,
                label=element.name or translate(
                    "SelectorMessages",
                    "Элемент {current_id_to_use}",
                ).format(current_id_to_use=current_id_to_use),
                uuid_val=element.uuid_val,
                data=element,
            )
            try:
                current_numeric_id = int(current_id_to_use)
                if current_numeric_id > max_id_val:
                    max_id_val = current_numeric_id
            except ValueError:
                logger.warning(
                    f"GraphManager.sync: Numeric element ID '{current_id_to_use}' is not a number. The counter may be incorrect."
                )

            if element.parent_id:
                temp_elements_with_parents.append(element)

        for element in temp_elements_with_parents:
            parent_id = element.parent_id
            # Make sure the current element ID is used (which is now current_id_to_use)
            child_id_to_use = element.id

            if parent_id and parent_id in self.elements:
                if self.graph.has_node(parent_id) and self.graph.has_node(
                    child_id_to_use
                ):
                    self.graph.add_edge(
                        parent_id, child_id_to_use, relationship="parent-child"
                    )
                    parent_element = self.elements[parent_id]
                    if child_id_to_use not in parent_element.children_ids:
                        parent_element.children_ids.append(child_id_to_use)
                else:
                    logger.warning(
                        f"GraphManager.sync: Failed to create an edge for {child_id_to_use} from {parent_id} - one of the nodes is missing from the graph."
                    )
            elif parent_id:
                logger.warning(
                    f"GraphManager.sync: Parent element {parent_id} for {child_id_to_use} not found among the loaded elements."
                )

        self._next_numeric_id = max(1, max_id_val + 1)
        logger.info(
            f"GraphManager: Synchronization complete. Loaded {len(self.elements)} elements. Next numeric ID: {self._next_numeric_id}"
        )

    # ... other existing methods ...
