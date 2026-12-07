"""
Whether the script has an active draft, on any revision.

Hand-off 2.9: order changes and deletes are blocked while the script has an active
draft, meaning unsaved changes, or someone with it open for editing even with nothing
changed yet. The state is read from the database only, so the REST endpoint, the
websocket push and the running-order draft check always agree:

* ``draft``: a :class:`models.script_draft.ScriptDraft` row exists for a revision of
  the show (the collaborative editor checkpoints unsaved changes there);
* ``editing``: no draft, but a connected client holds the script edit lock
  (``Session.is_editor``). In collaborative mode that flag is what makes a client an
  editor of the room (``RoomManager`` gives the editor role only to such clients, and
  ``has_editors`` is true exactly while one is in the room); in classic mode it is the
  only sign that someone has the editor open;
* ``none``: neither.

The check is registered in :data:`services.running_order_service.DRAFT_CHECKS` when
this module is imported, so every order change and delete answers ``409
{"reason": "draft", "details": <status>}`` while the state is not ``none``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional, Set

from sqlalchemy import select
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

#: Websocket action pushed whenever the status changes. The client handles it with a
#: ``getScriptDraftStatus`` Pinia action (convention-based dispatch).
WS_ACTION = "GET_SCRIPT_DRAFT_STATUS"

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
    editing = (
        session.scalar(select(Session.internal_id).where(Session.is_editor).limit(1))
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


def draft_check(session: DBSession, show: Show) -> Optional[Dict[str, Any]]:
    """The :data:`~services.running_order_service.DRAFT_CHECKS` entry."""
    status = get_draft_status(session, show)
    return status if status["state"] != STATE_NONE else None


def register() -> None:
    """Register :func:`draft_check` once (importing this module does it)."""
    if draft_check not in running_order_service.DRAFT_CHECKS:
        running_order_service.DRAFT_CHECKS.append(draft_check)


register()


def _current_show_status(application: DigiScriptServer) -> Dict[str, Any]:
    show_setting = application.digi_settings.settings.get("current_show")
    show_id = show_setting.get_value() if show_setting else None
    with application.get_db().sessionmaker() as session:
        show = session.get(Show, show_id) if show_id else None
        return get_draft_status(session, show)


async def push_if_changed(application: DigiScriptServer) -> None:
    """
    Broadcast ``GET_SCRIPT_DRAFT_STATUS`` (with the status as data) if the status
    differs from the last one broadcast by this application.

    :param application: The application
    """
    try:
        status = _current_show_status(application)
        # Until something has been pushed, clients assume nothing blocks.
        last = getattr(application, "script_draft_status", None) or NO_DRAFT
        if status == last:
            return
        application.script_draft_status = status
        await application.ws_send_to_all("NOOP", WS_ACTION, status)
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
