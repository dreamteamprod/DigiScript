"""
Whether the script has an active draft, on any revision.

Order changes and deletes are blocked while anyone could still have unsaved work on
the script, so the REST endpoint, the websocket push and the running-order draft check
all use :func:`get_draft_status`:

* ``draft``: there are unsaved changes to a revision of the show. Either a
  :class:`models.script_draft.ScriptDraft` row exists (the collaborative editor
  checkpoints unsaved changes there), or the open collaborative room holds changes that
  are not checkpointed (not yet, or because writing the checkpoint failed);
* ``editing``: no draft, but a connected client has the script open for editing
  (``Session.is_editor``) or for cuts (``Session.is_cutting``). In collaborative mode
  ``is_editor`` is what makes a client an editor of the room; in classic mode and cut
  mode these flags are the only sign of unsaved work in a browser;
* ``none``: neither.

The check is registered in :data:`services.running_order_service.DRAFT_CHECKS` when
this module is imported, so every order change and delete answers ``409
{"reason": "draft", "details": <status>}`` while the state is not ``none``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional, Set, Tuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session as DBSession
from tornado.ioloop import IOLoop

from digi_server.logger import get_logger
from models.script import Script, ScriptRevision
from models.script_draft import ScriptDraft
from models.session import Session
from models.show import Show
from services import running_order_service


if TYPE_CHECKING:
    from digi_server.app_server import DigiScriptServer


STATE_NONE = "none"
STATE_EDITING = "editing"
STATE_DRAFT = "draft"

#: Websocket action pushed, with the status as its data, whenever the status changes.
#: No client handles it yet.
WS_ACTION = "GET_SCRIPT_DRAFT_STATUS"

#: Key of ``Session.info`` under which the application makes its ``RoomManager``
#: available to the check, which is only handed a database session.
ROOM_MANAGER_INFO_KEY = "room_manager"

#: Broadcast whenever who is editing the script changes; each one triggers a check.
SCRIPT_CONFIG_STATUS_ACTION = "GET_SCRIPT_CONFIG_STATUS"

NO_DRAFT: Dict[str, Any] = {"state": STATE_NONE, "revision_ids": []}


def get_draft_status(session: DBSession, show: Optional[Show]) -> Dict[str, Any]:
    """
    Return the script draft status of a show.

    :param session: Database session
    :param show: The show (``None`` gives ``none``)
    :returns: ``{"state": "none" | "editing" | "draft", "revision_ids": [...]}``;
        ``revision_ids`` lists the revisions with a draft and the revision being
        edited (the current one), sorted
    """
    if show is None:
        return dict(NO_DRAFT, revision_ids=[])

    draft_revisions: Set[int] = set(
        session.scalars(
            select(ScriptDraft.revision_id)
            .join(ScriptRevision, ScriptRevision.id == ScriptDraft.revision_id)
            .join(Script, Script.id == ScriptRevision.script_id)
            .where(Script.show_id == show.id)
        )
    )
    unsaved_revision = _unsaved_room_revision(session, show)
    if unsaved_revision is not None:
        draft_revisions.add(unsaved_revision)

    editing = (
        session.scalar(
            select(Session.internal_id)
            .where(or_(Session.is_editor, Session.is_cutting))
            .limit(1)
        )
        is not None
    )

    revision_ids = set(draft_revisions)
    if editing:
        current = session.scalar(
            select(Script.current_revision).where(Script.show_id == show.id).limit(1)
        )
        if current is not None:
            revision_ids.add(current)

    if draft_revisions:
        state = STATE_DRAFT
    elif editing:
        state = STATE_EDITING
    else:
        state = STATE_NONE
    return {"state": state, "revision_ids": sorted(revision_ids)}


def _unsaved_room_revision(session: DBSession, show: Show) -> Optional[int]:
    """
    Return the revision of the open collaborative room if it belongs to the show and
    holds changes that exist only in memory, else ``None``.
    """
    room_manager = session.info.get(ROOM_MANAGER_INFO_KEY)
    room = room_manager.get_active_room() if room_manager else None
    if room is None or not room.is_dirty:
        return None
    return session.scalar(
        select(ScriptRevision.id)
        .join(Script, Script.id == ScriptRevision.script_id)
        .where(ScriptRevision.id == room.revision_id, Script.show_id == show.id)
    )


def draft_check(session: DBSession, show: Show) -> Optional[Dict[str, Any]]:
    """The :data:`~services.running_order_service.DRAFT_CHECKS` entry."""
    status = get_draft_status(session, show)
    return status if status["state"] != STATE_NONE else None


def register() -> None:
    """Register :func:`draft_check` once (importing this module does it)."""
    if draft_check not in running_order_service.DRAFT_CHECKS:
        running_order_service.DRAFT_CHECKS.append(draft_check)


register()


def _current_show_status(
    application: DigiScriptServer,
) -> Tuple[Optional[int], Dict[str, Any]]:
    show_setting = application.digi_settings.settings.get("current_show")
    show_id = show_setting.get_value() if show_setting else None
    with application.get_db().sessionmaker() as session:
        show = session.get(Show, show_id) if show_id else None
        return show_id, get_draft_status(session, show)


async def push_if_changed(application: DigiScriptServer) -> None:
    """
    Broadcast ``GET_SCRIPT_DRAFT_STATUS`` if the current show or its status differs
    from what this application last broadcast.

    Nothing is assumed about what clients saw before the first broadcast (they may have
    read a draft over REST that a restart kept), so the first check always sends.

    :param application: The application
    """
    try:
        current = _current_show_status(application)
        if application.script_draft_status == current:
            return
        # Recorded before sending, so two overlapping checks cannot leave the older
        # status recorded; forgotten if the send fails, so the next check retries.
        application.script_draft_status = current
        try:
            await application.ws_send_to_all("NOOP", WS_ACTION, current[1])
        except Exception:
            application.script_draft_status = None
            raise
    except Exception:
        get_logger().exception("Failed to push the script draft status")


def schedule_push(application: Optional[DigiScriptServer]) -> None:
    """
    Check the draft status once the current operation has finished, and push it if it
    changed. Safe to call from synchronous code and with no running loop.

    :param application: The application (``None`` does nothing)
    """
    if application is None:
        return
    try:
        IOLoop.current().add_callback(push_if_changed, application)
    except Exception:
        get_logger().exception("Failed to schedule a script draft status check")
