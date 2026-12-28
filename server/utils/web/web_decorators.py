import functools
from typing import Awaitable, Callable, List, Optional

from jsonpath import JSONPatch
from sqlalchemy import select
from tornado.web import HTTPError

from controllers.api.constants import (
    ERROR_COLLAB_EDITING_ENABLED,
    ERROR_LIVE_SESSION,
    ERROR_NO_SHOW_LOADED,
    ERROR_SCRIPT_DRAFT_ACTIVE,
)
from digi_server.settings import COLLAB_EDITING_SETTING
from models.script import Script
from models.script_draft import ScriptDraft
from models.show import Show
from utils.web.base_controller import BaseController


def requires_show(
    method: Callable[..., Optional[Awaitable[None]]],
) -> Callable[..., Optional[Awaitable[None]]]:
    @functools.wraps(method)
    def wrapper(self: BaseController, *args, **kwargs):
        if not self.get_current_show():
            self.set_status(400)
            self.finish({"message": ERROR_NO_SHOW_LOADED})
            return None
        return method(self, *args, **kwargs)

    return wrapper


def require_admin(
    method: Callable[..., Optional[Awaitable[None]]],
) -> Callable[..., Optional[Awaitable[None]]]:
    @functools.wraps(method)
    def wrapper(self: BaseController, *args, **kwargs):
        if not self.current_user:
            raise HTTPError(401, log_message="Not logged in")
        if not self.current_user["is_admin"]:
            raise HTTPError(403, log_message="Not admin user")
        return method(self, *args, **kwargs)

    return wrapper


def no_live_session(
    method: Callable[..., Optional[Awaitable[None]]],
) -> Callable[..., Optional[Awaitable[None]]]:
    @functools.wraps(method)
    def wrapper(self: BaseController, *args, **kwargs):
        current_show = self.get_current_show()
        if current_show and current_show["current_session_id"]:
            self.set_status(409)
            self.finish({"message": ERROR_LIVE_SESSION})
            return None
        return method(self, *args, **kwargs)

    return wrapper


def no_collaborative_editing(
    method: Callable[..., Optional[Awaitable[None]]],
) -> Callable[..., Optional[Awaitable[None]]]:
    """Refuse a classic (REST) script edit while collaborative editing is switched on.

    In collaborative mode the shared draft is the only way to change the script, so a
    REST write — e.g. from an old-UI client that ignored the mode — must not slip
    through and diverge from it. Reads the setting with ``Settings.get_sync`` so this
    stays a plain sync wrapper, like its siblings.

    :param method: The request handler to guard.
    :returns: The wrapped handler, which answers 409 with
        ``ERROR_COLLAB_EDITING_ENABLED`` instead of calling *method* in that mode.
    """

    @functools.wraps(method)
    def wrapper(self: BaseController, *args, **kwargs):
        if self.application.digi_settings.get_sync(COLLAB_EDITING_SETTING):
            self.set_status(409)
            self.finish({"message": ERROR_COLLAB_EDITING_ENABLED})
            return None
        return method(self, *args, **kwargs)

    return wrapper


def no_active_script_draft(
    method: Callable[..., Optional[Awaitable[None]]],
) -> Callable[..., Optional[Awaitable[None]]]:
    # A plain sync wrapper, matching the sibling decorators in this module —
    # it works transparently whether the wrapped method is sync or async,
    # since Tornado awaits a coroutine return value itself. An `async def`
    # wrapper that `await`s the result breaks any sync handler it wraps
    # (awaiting a sync method's None return raises TypeError).
    @functools.wraps(method)
    def wrapper(self: BaseController, *args, **kwargs):
        with self.make_session() as session:
            show = session.get(Show, self.get_current_show()["id"])
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script and script.current_revision:
                    current_revision_id = script.current_revision

                    active_draft = session.scalar(
                        select(ScriptDraft).where(
                            ScriptDraft.revision_id == current_revision_id
                        )
                    )
                    room_manager = getattr(self.application, "room_manager", None)
                    room = room_manager.get_active_room() if room_manager else None
                    # is_in_use, not "not room.is_empty": Phase 4 Step A made a
                    # mere viewer join the room too (to watch the live draft),
                    # which would otherwise make *any* collaborative-mode page
                    # view block every REST write this guards (cuts included).
                    # There is only something to collide with while someone is
                    # editing, or the room holds edits which aren't checkpointed.
                    if active_draft or (room and room.is_in_use):
                        self.set_status(409)
                        self.finish({"message": ERROR_SCRIPT_DRAFT_ACTIVE})
                        return None

        return method(self, *args, **kwargs)

    return wrapper


def holds_script_lock(
    method: Callable[..., Awaitable[None]],
) -> Callable[..., Awaitable[None]]:
    """Run a handler while no collaborative draft can be opened, saved or discarded.

    For handlers which change something a draft refers to, and so must still be
    true that there is no draft when they commit. Waiting for the lock takes time,
    so a live session is checked for again once it is held: ``no_live_session``
    only saw the show as it was when the request arrived.

    :param method: The async request handler. Must be inside ``requires_show``.
    :returns: The handler, run under the room manager's lock.
    """

    @functools.wraps(method)
    async def wrapper(self: BaseController, *args, **kwargs):
        async with self.application.room_manager.script_lock:
            with self.make_session() as session:
                show = session.get(Show, self.get_current_show()["id"])
                if show and show.current_session_id:
                    self.set_status(409)
                    self.finish({"message": ERROR_LIVE_SESSION})
                    return
            await method(self, *args, **kwargs)

    return wrapper


def api_authenticated(
    method: Callable[..., Optional[Awaitable[None]]],
) -> Callable[..., Optional[Awaitable[None]]]:
    @functools.wraps(method)
    def wrapper(self: BaseController, *args, **kwargs) -> Optional[Awaitable[None]]:
        if not self.current_user:
            raise HTTPError(401, log_message="User is not logged in")
        return method(self, *args, **kwargs)

    return wrapper


def allow_when_password_required(
    method: Callable[..., Optional[Awaitable[None]]],
) -> Callable[..., Optional[Awaitable[None]]]:
    """
    Decorator to mark a handler method as accessible even when user has requires_password_change=True.

    Apply this to specific HTTP methods (get, post, patch, etc.) that should be accessible
    during forced password change, such as change-password and logout endpoints.

    Example:
        @allow_when_password_required
        async def patch(self):
            # Password change logic
    """

    @functools.wraps(method)
    def wrapper(self: BaseController, *args, **kwargs) -> Optional[Awaitable[None]]:
        return method(self, *args, **kwargs)

    # Mark the wrapper with an attribute so prepare() can detect it
    wrapper._allow_when_password_required = True  # type: ignore
    return wrapper


def redact_data_paths(
    paths: List[str],
) -> Callable[
    [Callable[..., Optional[Awaitable[None]]]], Callable[..., Optional[Awaitable[None]]]
]:
    patch = None
    if paths:
        patch = JSONPatch()
        for path in paths:
            patch.replace(path, "<-- REDACTED -->")

    def decorator(
        method: Callable[..., Optional[Awaitable[None]]],
    ) -> Callable[..., Optional[Awaitable[None]]]:
        @functools.wraps(method)
        def wrapper(self: BaseController, *args, **kwargs) -> Optional[Awaitable[None]]:
            return method(self, *args, **kwargs)

        wrapper._redacted_data_paths = patch
        return wrapper

    return decorator
