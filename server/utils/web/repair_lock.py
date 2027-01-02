"""The script repair lock.

It is the client's edit lock (``Session.is_editor``), so that everything which
respects that lock respects a repair too, plus the client's id in
``app.repair_clients``, so that collaborative mode also keeps other editors out
and the client is never treated as an editor of a draft. An id only counts while
its row holds the edit lock.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional


if TYPE_CHECKING:
    from digi_server.app_server import DigiScriptServer
    from models.session import Session


def holds_repair_lock(app: DigiScriptServer, entry: Optional[Session]) -> bool:
    """Whether a client holds the repair lock.

    :param app: The application.
    :param entry: The client's Session row, or None.
    """
    return (
        entry is not None
        and bool(entry.is_editor)
        and entry.internal_id in app.repair_clients
    )
