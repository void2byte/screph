"""Transport-neutral ports for execution control."""

from __future__ import annotations

from typing import Callable, Protocol, runtime_checkable

from .contracts import (
    ControlAck,
    ControlCommandEnvelope,
    RuntimeControlEvent,
    RuntimeSessionRef,
    RuntimeStateSnapshot,
    RuntimeTargetDescriptor,
)

RuntimeControlObserver = Callable[[RuntimeControlEvent], None]
AttachResult = tuple[RuntimeSessionRef, RuntimeStateSnapshot]


@runtime_checkable
class ControlSubscription(Protocol):
    """A closeable observer registration owned by a client."""

    def close(self) -> None:
        """Success confirms release; failure retains the same subscription.

        Retry is idempotent on that original owner. Unknown native disposal
        cannot become successful cleanup through a later no-op.
        """
        ...


@runtime_checkable
class RuntimeControlBackend(Protocol):
    """Port implemented beside the owner of a controlled runtime target."""

    def describe_target(self) -> RuntimeTargetDescriptor:
        """Return the current owner-published target and capability descriptor."""
        ...

    def attach(self) -> AttachResult:
        """Attach and return the initial owner-confirmed state."""
        ...

    def get_state(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        """Read the latest owner-confirmed state for an attached session."""
        ...

    def submit(
        self,
        session: RuntimeSessionRef,
        command: ControlCommandEnvelope,
    ) -> ControlAck:
        """Submit one command; accepted does not imply applied."""
        ...

    def subscribe(
        self,
        session: RuntimeSessionRef,
        observer: RuntimeControlObserver,
    ) -> ControlSubscription:
        """Observe ordered control-plane events for one session."""
        ...

    def detach(self, session: RuntimeSessionRef) -> None:
        """Release the attachment without taking ownership of target lifetime.

        Success confirms release; failure retains the exact session for an
        idempotent cleanup retry. It never authorizes attaching a replacement.
        """
        ...


@runtime_checkable
class RuntimeControlClient(Protocol):
    """Port consumed by a control tool or UI.

    A local adapter may implement both client and backend ports. A future
    transport can place serialization between them without changing callers.
    """

    def describe_target(self) -> RuntimeTargetDescriptor: ...

    def attach(self) -> AttachResult: ...

    def get_state(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot: ...

    def submit(
        self,
        session: RuntimeSessionRef,
        command: ControlCommandEnvelope,
    ) -> ControlAck: ...

    def subscribe(
        self,
        session: RuntimeSessionRef,
        observer: RuntimeControlObserver,
    ) -> ControlSubscription: ...

    def detach(self, session: RuntimeSessionRef) -> None: ...
