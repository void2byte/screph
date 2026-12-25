"""Canvas project map lesson: one route for the functional check, the demonstration and the films."""
import os


def agent_project_film():
    """The opt-in film module of this session, else None.

    The film shows a project that is not shipped, so its modules may be absent from the source tree.
    """
    if os.environ.get("SCREPH_AGENT_PROJECT_FILM") != "1":
        return None
    try:
        from . import bot_film
    except ImportError:
        return None
    return bot_film
