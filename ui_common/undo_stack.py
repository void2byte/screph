"""Lifetime-safe teardown of undo stack owners that the garbage collector reclaims."""

from PySide6.QtCore import QObject, QThread
from shiboken6 import delete, isValid, ownedByPython

# Owners reclaimed in another thread, with the top of their tree, until Qt deletes them in their own.
_handed_over: list[tuple[QObject, QObject]] = []


def destroy_undo_owner_before_collection(
    owner: QObject,
    *,
    # Bound at import: a finalizer can run while module globals are being torn down.
    _is_valid=isValid,
    _owned_by_python=ownedByPython,
    _delete=delete,
    _current_thread=QThread.currentThread,
    _waiting=_handed_over,
) -> None:
    """Destroy the owner on the C++ side when its wrapper is being reclaimed.

    Call it from the ``__del__`` of an object that owns a ``QUndoStack`` and
    nowhere else.

    PySide 6.6 records a pushed Python command as a child of the stack wrapper.
    When the cyclic collector clears a command wrapper before the wrapper of
    its stack, Shiboken hands the command back to Python while the C++ stack
    still lists it. The command is then deleted twice and the process dies
    with heap corruption. Which wrapper is cleared first depends on collector
    generations, so the failure looks random and surfaces in an unrelated test
    or at exit.

    Finalizers run before the collector clears anything. Destroying the owner
    here lets Qt delete the stacks, their commands and their adapters in its
    own order, with every wrapper still intact, exactly as when a parent
    deletes the owner. Emptying only the stacks is not enough: the remaining
    history objects of a replaced document still crashed in some orders.

    An owner whose C++ object outlives its wrapper is left alone: nothing is
    destroyed unless the top of the owner's parent chain belongs to Python,
    the case in which Python deletes the whole tree right after anyway.

    The collector runs in whichever thread happens to allocate. Deleting the
    stacks of a window from a worker crashed the process, so there the owner is
    kept alive and handed to the event loop of its own thread.
    """
    if not _is_valid(owner):
        return
    top = owner
    while (parent := top.parent()) is not None:
        top = parent
    if not _owned_by_python(top):
        return
    if owner.thread() != _current_thread():
        _waiting.append((top, owner))
        owner.deleteLater()
        return
    _waiting[:] = [kept for kept in _waiting if _is_valid(kept[1])]
    _delete(owner)
