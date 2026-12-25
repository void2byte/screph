from __future__ import annotations

from dataclasses import dataclass
import os
from urllib.parse import unquote
from typing import Any, Mapping

from ..editor_documents import (
    DiffPreviewSnapshot,
    DocumentSnapshot,
    DocumentStore,
    infer_language_from_path,
)
from .configuration import (
    MONACO_EDITOR_CONTRACT_VERSION,
    MONACO_EMBEDDED_LANGUAGE_WORKERS,
    MonacoEditorConfiguration,
    MonacoLanguageServiceCapability,
)


@dataclass(frozen=True)
class MonacoBridgeEvent:
    kind: str
    payload: dict[str, Any]


class MonacoBridge:
    """Python-side command/event contract for the active Monaco web editor."""

    def __init__(self, *, document_store: DocumentStore) -> None:
        self.document_store = document_store
        self._ready = False
        self._frontend_language_workers: tuple[str, ...] = ()
        self._applied_configuration: dict[str, Any] | None = None
        self._publication = 0
        # Each browser model gets an immutable publication generation.  Its
        # document version advances with content changes without replacing the
        # model, so a navigation request must bind both values.
        self._published_documents: dict[str, tuple[str, int, int]] = {}
        self._latest_reveal_request: dict[str, Any] | None = None

    @property
    def is_ready(self) -> bool:
        return self._ready

    @property
    def frontend_language_workers(self) -> tuple[str, ...]:
        return self._frontend_language_workers

    @property
    def applied_configuration(self) -> dict[str, Any] | None:
        return (
            dict(self._applied_configuration)
            if self._applied_configuration is not None
            else None
        )

    def open_document_command(self, snapshot: DocumentSnapshot) -> dict[str, Any]:
        return {
            "type": "openDocument",
            "document": self._snapshot_payload(snapshot),
        }

    def request_snapshot_command(self) -> dict[str, Any]:
        return {"type": "requestSnapshot"}

    def document_binding(self, document_id: str) -> dict | None:
        published = self._published_documents.get(document_id)
        if published is None:
            return None
        return {
            "documentId": document_id,
            "uri": published[0],
            # Keep `version` as the established publication identity for the
            # checkpoint protocol.  New callers name that fact `generation`.
            "generation": published[1],
            "version": published[1],
            "documentVersion": published[2],
        }

    @staticmethod
    def matches_document_binding(payload, binding) -> bool:
        return (
            payload.get("documentId") == binding["documentId"]
            and os.path.normcase(unquote(str(payload.get("uri") or "")))
            == os.path.normcase(unquote(binding["uri"]))
            and type(payload.get("version")) is int
            and payload["version"] == binding["version"]
            and (
                "generation" not in payload
                or payload.get("generation") == binding["generation"]
            )
        )

    def reveal_range_command(
        self,
        snapshot: DocumentSnapshot,
        *,
        request_id: int,
        start_line: int,
        start_column: int,
        end_line: int,
        end_column: int,
        focus: bool,
    ) -> dict[str, Any]:
        binding = self.document_binding(snapshot.document_id)
        if binding is None or binding["documentVersion"] != snapshot.version:
            raise RuntimeError("The document is no longer published for range navigation.")
        request = {
            "requestId": request_id,
            "documentId": snapshot.document_id,
            "uri": binding["uri"],
            "generation": binding["generation"],
            "version": snapshot.version,
            "startLine": start_line,
            "startColumn": start_column,
            "endLine": end_line,
            "endColumn": end_column,
            "focus": focus,
        }
        self._latest_reveal_request = dict(request)
        return {"type": "revealRange", "request": request}

    def activate_document_command(self, snapshot: DocumentSnapshot) -> dict[str, Any]:
        binding = self.document_binding(snapshot.document_id)
        document = self._snapshot_payload(snapshot) if binding is None else {
            **binding, "filePath": snapshot.file_path, "language": snapshot.language,
            "text": snapshot.current_text, "dirty": snapshot.dirty,
        }
        return {"type": "activateDocument", "document": document}

    def saved_document_action(self, previous_id, snapshot):
        self._published_documents.pop(previous_id, None)
        return {"action": "saved", "previousDocumentId": previous_id,
                "document": self._snapshot_payload(snapshot), "savedText": snapshot.saved_text}

    def reconcile_documents_command(
        self, changes: tuple[tuple[DocumentSnapshot, DocumentSnapshot], ...],
    ) -> dict[str, Any]:
        for previous, _next in changes:
            self._published_documents.pop(previous.document_id, None)
        return {
            "type": "reconcileDocuments",
            "documents": [
                {"previousDocumentId": previous.document_id,
                 "document": self._snapshot_payload(current)}
                for previous, current in changes
            ],
            "activeDocumentId": self.document_store.active_document_id,
        }

    def configure_editor_command(
        self,
        configuration: MonacoEditorConfiguration,
        language_services: tuple[MonacoLanguageServiceCapability, ...],
    ) -> dict[str, Any]:
        return {
            "type": "configureEditor",
            "contractVersion": MONACO_EDITOR_CONTRACT_VERSION,
            "configuration": configuration.to_payload(),
            "languageServices": [
                capability.to_payload() for capability in language_services
            ],
        }

    @staticmethod
    def configure_navigation_command(*, show_linked_objects: str) -> dict[str, Any]:
        """Publish labels owned by the Qt translation context to the frontend."""
        if not isinstance(show_linked_objects, str) or not show_linked_objects.strip():
            raise ValueError("The linked-objects navigation label must be non-empty.")
        return {
            "type": "configureNavigation",
            "labels": {"showLinkedObjects": show_linked_objects},
        }

    def set_navigation_links_command(
        self,
        snapshot: DocumentSnapshot,
        links: list[Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Bind inline navigation lenses to one current browser publication."""
        binding = self.document_binding(snapshot.document_id)
        if binding is None or binding["documentVersion"] != snapshot.version:
            raise RuntimeError("The document is no longer published for inline navigation.")
        return {
            "type": "setNavigationLinks",
            "document": dict(binding),
            "links": [dict(link) for link in links],
        }

    def close_document_command(
        self,
        *,
        document_id: str,
        next_document: DocumentSnapshot | None,
    ) -> dict[str, Any]:
        self._published_documents.pop(str(document_id), None)
        self._cancel_reveal_for_document(str(document_id))
        return {
            "type": "closeDocument",
            "documentId": str(document_id),
            "nextDocument": (
                self.activate_document_command(next_document)["document"]
                if next_document is not None
                else None
            ),
        }

    def show_diff_command(self, preview: DiffPreviewSnapshot) -> dict[str, Any]:
        return {
            "type": "showDiff",
            "preview": {
                "previewId": preview.preview_id,
                "title": preview.title,
                "filePath": preview.file_path,
                "language": preview.language,
                "originalUri": preview.original_uri,
                "modifiedUri": preview.modified_uri,
                "originalText": preview.original_text,
                "modifiedText": preview.modified_text,
            },
        }

    def close_diff_command(
        self,
        snapshot: DocumentSnapshot | None,
    ) -> dict[str, Any]:
        return {
            "type": "closeDiff",
            "document": (
                self.activate_document_command(snapshot)["document"] if snapshot is not None else None
            ),
        }

    def set_diagnostics_command(
        self,
        *,
        uri: str,
        diagnostics: list[Mapping[str, Any]],
        owner: str = "screph-codegen",
    ) -> dict[str, Any]:
        return {
            "type": "setDiagnostics",
            "uri": str(uri),
            "owner": str(owner or "screph-codegen"),
            "diagnostics": [dict(item) for item in diagnostics],
        }

    def set_decorations_command(
        self,
        *,
        uri: str,
        decorations: list[Mapping[str, Any]],
    ) -> dict[str, Any]:
        return {
            "type": "setDecorations",
            "uri": str(uri),
            "decorations": [dict(item) for item in decorations],
        }

    def parse_event(self, payload: Mapping[str, Any]) -> MonacoBridgeEvent:
        kind = str(payload.get("type") or "").strip()
        if not kind:
            raise ValueError("Monaco bridge event must include a non-empty type.")
        raw_payload = payload.get("payload")
        if isinstance(raw_payload, Mapping):
            event_payload = dict(raw_payload)
        else:
            event_payload = {
                key: value for key, value in dict(payload).items() if key != "type"
            }
        return MonacoBridgeEvent(kind=kind, payload=event_payload)

    def handle_event(self, payload: Mapping[str, Any]) -> MonacoBridgeEvent | None:
        event = self.parse_event(payload)
        if event.kind == "ready":
            self._handle_ready(event.payload)
        elif event.kind == "configurationApplied":
            self._handle_configuration_applied(event.payload)
        elif event.kind == "configurationRejected":
            raise ValueError(
                "Monaco rejected editor configuration: "
                f"{event.payload.get('message') or 'unknown error'}"
            )
        elif event.kind == "documentChanged":
            if not self._handle_document_changed(event.payload):
                return None
        elif event.kind == "selectionChanged":
            if not self._handle_selection_changed(event.payload):
                return None
        elif event.kind == "snapshot":
            if not self._handle_snapshot(event.payload):
                return None
        elif event.kind == "rangeRevealed":
            if not self._handle_range_revealed(event.payload):
                return None
        elif event.kind == "domainNavigationRequested":
            if not self._handle_domain_navigation_requested(event.payload):
                return None
        elif event.kind == 'debugBreakpointToggled':
            snapshot = self._event_document(event.payload)
            binding = self.document_binding(str(event.payload.get('documentId') or ''))
            line = event.payload.get('line')
            if (snapshot is None or binding is None
                    or event.payload.get('generation') != binding['generation']
                    or event.payload.get('documentVersion') != binding['documentVersion']
                    or type(line) is not int or not 0 < line <= len(snapshot.current_text.splitlines())):
                return None
        return event

    def _handle_ready(self, payload: Mapping[str, Any]) -> None:
        version = payload.get("contractVersion")
        if version != MONACO_EDITOR_CONTRACT_VERSION:
            raise ValueError(
                "Unsupported Monaco frontend contract version: "
                f"{version!r}; expected {MONACO_EDITOR_CONTRACT_VERSION}."
            )
        workers_value = payload.get("embeddedLanguageWorkers")
        if not isinstance(workers_value, list):
            raise ValueError(
                "Monaco ready event must publish embeddedLanguageWorkers."
            )
        workers = tuple(
            sorted(
                {
                    str(worker or "").strip().lower()
                    for worker in workers_value
                    if str(worker or "").strip()
                }
            )
        )
        missing = MONACO_EMBEDDED_LANGUAGE_WORKERS.difference(workers)
        if missing:
            raise ValueError(
                "Monaco frontend is missing required language workers: "
                + ", ".join(sorted(missing))
            )
        self._frontend_language_workers = workers
        self._ready = True

    def _handle_configuration_applied(
        self,
        payload: Mapping[str, Any],
    ) -> None:
        version = payload.get("contractVersion")
        if version != MONACO_EDITOR_CONTRACT_VERSION:
            raise ValueError(
                "Monaco configuration acknowledgement uses unsupported "
                f"contract version: {version!r}."
            )
        configuration = payload.get("configuration")
        if not isinstance(configuration, Mapping):
            raise ValueError(
                "Monaco configuration acknowledgement is missing configuration."
            )
        self._applied_configuration = dict(configuration)

    def _handle_document_changed(self, payload: Mapping[str, Any]) -> bool:
        snapshot = self._event_document(payload)
        if snapshot is None:
            return False
        text = str(payload.get("text") or "")
        updated = (
            snapshot
            if snapshot.current_text == text
            else self.document_store.update_document_text(snapshot.document_id, text)
        )
        self._update_document_version(updated)
        return True

    def _handle_selection_changed(self, payload: Mapping[str, Any]) -> bool:
        snapshot = self._event_document(payload, check_version=False)
        if snapshot is None:
            return False
        self.document_store.set_active_selection(
            selected_text=str(payload.get("selectedText") or ""),
            start=_optional_int(payload.get("start")),
            end=_optional_int(payload.get("end")),
            document_id=snapshot.document_id,
        )
        return True

    def _handle_snapshot(self, payload: Mapping[str, Any]) -> bool:
        return self.accept_document_snapshot(payload)

    def accept_document_snapshot(self, payload: Mapping[str, Any]) -> bool:
        snapshot = self._event_document(payload)
        if snapshot is None:
            return False
        # Only a successful host save changes the disk baseline. Browser dirty
        # flags cannot declare bytes saved, including delayed clean snapshots.
        text = str(payload.get("text") or "")
        updated = (
            snapshot
            if snapshot.current_text == text
            else self.document_store.update_document_text(snapshot.document_id, text)
        )
        self._update_document_version(updated)
        return True

    def _handle_range_revealed(self, payload: Mapping[str, Any]) -> bool:
        request = self._latest_reveal_request
        if request is None or payload.get("requestId") != request["requestId"]:
            return False
        if not self._matches_reveal_request(payload, request):
            return False
        binding = self.document_binding(request["documentId"])
        if (
            binding is None
            or os.path.normcase(unquote(binding["uri"]))
            != os.path.normcase(unquote(request["uri"]))
            or binding["generation"] != request["generation"]
            or binding["documentVersion"] != request["version"]
        ):
            # The model was re-published, renamed, closed, or edited while the
            # browser was revealing it. This acknowledgement cannot safely
            # change the active document.
            self._latest_reveal_request = None
            return False
        self._latest_reveal_request = None
        if payload.get("success") is True:
            self.document_store.activate_document(request["documentId"])
        return True

    def _handle_domain_navigation_requested(self, payload: Mapping[str, Any]) -> bool:
        document_id = str(payload.get("documentId") or "")
        binding = self.document_binding(document_id)
        if binding is None or not self.matches_document_binding(payload, binding):
            return False
        if payload.get("generation") != binding["generation"]:
            return False
        if payload.get("documentVersion") != binding["documentVersion"]:
            return False
        if "inline" in payload and type(payload.get("inline")) is not bool:
            return False
        return _positive_int(payload.get("line")) and _positive_int(payload.get("column"))

    def _matches_reveal_request(
        self,
        payload: Mapping[str, Any],
        request: Mapping[str, Any],
    ) -> bool:
        return all(payload.get(key) == request[key] for key in (
            "requestId", "documentId", "uri", "generation", "version",
            "startLine", "startColumn", "endLine", "endColumn",
        ))

    def _update_document_version(self, snapshot: DocumentSnapshot) -> None:
        published = self._published_documents.get(snapshot.document_id)
        if published is None:
            return
        self._published_documents[snapshot.document_id] = (
            published[0],
            published[1],
            snapshot.version,
        )

    def _cancel_reveal_for_document(self, document_id: str) -> None:
        if (
            self._latest_reveal_request is not None
            and self._latest_reveal_request["documentId"] == document_id
        ):
            self._latest_reveal_request = None

    def _event_document(self, payload: Mapping[str, Any], *, check_version=True):
        document_id = str(payload.get("documentId") or "")
        published = self._published_documents.get(document_id)
        if published is None or os.path.normcase(unquote(str(payload.get("uri") or ""))) != os.path.normcase(unquote(published[0])):
            return None
        if check_version and (type(payload.get("version")) is not int or payload["version"] != published[1]):
            return None
        return self.document_store.document_snapshot(document_id)

    def _snapshot_payload(self, snapshot: DocumentSnapshot) -> dict[str, Any]:
        language = snapshot.language or infer_language_from_path(snapshot.file_path)
        self._publication += 1
        self._cancel_reveal_for_document(snapshot.document_id)
        self._published_documents[snapshot.document_id] = (
            snapshot.uri,
            self._publication,
            snapshot.version,
        )
        return {
            "documentId": snapshot.document_id,
            "uri": snapshot.uri,
            "filePath": snapshot.file_path,
            "language": language,
            "text": snapshot.current_text,
            "dirty": snapshot.dirty,
            "generation": self._publication,
            "version": self._publication,
            "documentVersion": snapshot.version,
        }


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except Exception:
        return None


def _positive_int(value: Any) -> bool:
    return type(value) is int and value > 0
