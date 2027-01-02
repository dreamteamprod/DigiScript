from __future__ import annotations

import base64
import datetime
import json
import time
from typing import TYPE_CHECKING, Any, Awaitable, Dict, Optional, Tuple, Union
from uuid import uuid4

from sqlalchemy import select
from tornado import gen
from tornado.concurrent import Future
from tornado.ioloop import IOLoop
from tornado.websocket import WebSocketClosedError, WebSocketHandler

from controllers.api.constants import (
    ERROR_COLLAB_EDITING_DISABLED,
    ERROR_COLLAB_EDITING_ENABLED,
    ERROR_CUTS_BLOCKED_BY_CUTTER,
    ERROR_CUTS_BLOCKED_BY_DRAFT,
    ERROR_CUTS_BLOCKED_BY_EDITOR,
    ERROR_EDIT_BLOCKED_BY_CUTTER,
    ERROR_EDIT_BLOCKED_BY_EDITOR,
    ERROR_EDIT_BLOCKED_BY_LIVE_SESSION,
    ERROR_INSUFFICIENT_PERMISSIONS,
    ERROR_REPAIR_BLOCKED_BY_OWN_EDIT,
)
from digi_server.logger import get_logger
from digi_server.settings import COLLAB_EDITING_SETTING
from models.script import Script
from models.session import Interval, Session, ShowSession
from models.show import Act, Show
from models.user import User
from rbac.role import Role
from utils.script.line_order import BrokenScriptError
from utils.web import app_metrics
from utils.web.base_controller import DatabaseMixin
from utils.web.jwt_service import (
    TOKEN_EXPIRED,
    TOKEN_REVOKED,
    TOKEN_VERSION_INVALID,
)
from utils.web.pending_disconnects import disconnect_key
from utils.web.repair_lock import holds_repair_lock
from utils.web.request_size_metrics import WSMessageSizeMetricsMixin
from utils.web.route import ApiRoute, ApiVersion
from utils.web.ws_session_lifecycle import (
    assign_session_user,
    broadcast,
    get_live_session,
    owner_is_connected,
    row_owner,
    safe_write,
    schedule_disconnect_deadline,
    schedule_room_close,
)


if TYPE_CHECKING:
    from digi_server.app_server import DigiScriptServer


# Collab-room operations that are refused when collaborative editing is switched off.
_COLLAB_ONLY_OPS = frozenset(
    {
        "JOIN_SCRIPT_ROOM",
        "YJS_SYNC",
        "YJS_UPDATE",
        "YJS_AWARENESS",
        "SAVE_SCRIPT_DRAFT",
        "DISCARD_SCRIPT_DRAFT",
    }
)


@ApiRoute("ws", ApiVersion.V1)
class WebSocketController(WSMessageSizeMetricsMixin, DatabaseMixin, WebSocketHandler):
    # Live-show ops only the leader may send, and the method that handles each.
    _LEADER_OP_HANDLERS = {
        "SCRIPT_SCROLL": "_op_script_scroll",
        "BEGIN_INTERVAL": "_op_begin_interval",
        "END_INTERVAL": "_op_end_interval",
        "RELOAD_CLIENTS": "_op_reload_clients",
    }

    # Script room / collaborative editing ops and the method that handles each.
    _SCRIPT_ROOM_OP_HANDLERS = {
        "REQUEST_SCRIPT_EDIT": "_op_request_script_edit",
        "REQUEST_SCRIPT_CUTS": "_op_request_script_cuts",
        "STOP_SCRIPT_EDIT": "_op_stop_script_edit",
        "JOIN_SCRIPT_ROOM": "_op_join_script_room",
        "LEAVE_SCRIPT_ROOM": "_op_leave_script_room",
        "YJS_SYNC": "_op_yjs_sync",
        "YJS_UPDATE": "_op_yjs_update",
        "YJS_AWARENESS": "_op_yjs_awareness",
        "SAVE_SCRIPT_DRAFT": "_op_save_script_draft",
        "DISCARD_SCRIPT_DRAFT": "_op_discard_script_draft",
    }

    _SESSION_OPS = frozenset({"NEW_CLIENT", "REFRESH_CLIENT", "LIVE_SHOW_JUMP_TO_PAGE"})
    # Every OP the server handles; the only values used for the ``op`` metric
    # label, so a client cannot create unlimited series.
    _KNOWN_OPS = (
        frozenset({"AUTHENTICATE", "REFRESH_TOKEN"})
        | _SESSION_OPS
        | frozenset(_LEADER_OP_HANDLERS)
        | frozenset(_SCRIPT_ROOM_OP_HANDLERS)
        | frozenset({"EVENTS_REPLAY"})
    )
    # Largest serialised ``events`` list a replay reply may carry; bigger means reset.
    REPLAY_MAX_BYTES = 512 * 1024
    # Largest integer a browser client can send exactly (``Number.MAX_SAFE_INTEGER``).
    REPLAY_MAX_SINCE = 2**53 - 1

    def __init__(self, application, request, **kwargs):
        super().__init__(application, request, **kwargs)
        # True between open() counting this connection and on_close() releasing it.
        self._counted_connection = False
        self.application: DigiScriptServer = application
        self.current_user_id = None
        self.current_username: str | None = None
        self._last_ping = 0.0
        self._last_pong = 0.0
        # on_close can be invoked twice (by Tornado, and by write_message on a
        # closed socket); only the first call may act.
        self._close_handled = False
        # The uuid open() created; REFRESH_CLIENT deletes only this row.
        self._placeholder_id: Optional[str] = None
        # A connection may resume a uuid via REFRESH_CLIENT at most once.
        self._resumed = False
        # The uuid this connection presented with REFRESH_CLIENT, even if it was
        # not resumed (its row had gone); used for the late leadership reclaim.
        self._presented_uuid: Optional[str] = None

    def _who(self) -> str:
        """Return ``username (ip)`` (or just the ip) for log messages."""
        if self.current_username:
            return f"{self.current_username} ({self.request.remote_ip})"
        return str(self.request.remote_ip)

    def update_session(self, user_id=None) -> bool:
        """Create or refresh the Session row for this connection's uuid.

        Edit/cut flags are never *granted* here (only ``REQUEST_SCRIPT_EDIT`` /
        ``REQUEST_SCRIPT_CUTS`` grant them). They are cleared if the row changes
        hands to a different user, see :func:`assign_session_user`.

        :param user_id: Authenticated user id, or None to leave it unchanged.
        :returns: True if edit/cut flags were cleared; the caller broadcasts.
        """
        cleared = False
        with self.make_session() as session:
            entry = session.get(Session, self.__getattribute__("internal_id"))
            if entry:
                entry.last_ping = self._last_ping
                entry.last_pong = self._last_pong
                cleared = assign_session_user(entry, user_id)
                if cleared:
                    self.application.repair_clients.discard(entry.internal_id)
            else:
                session.add(
                    Session(
                        internal_id=self.__getattribute__("internal_id"),
                        remote_ip=self.request.remote_ip,
                        last_ping=self._last_ping,
                        last_pong=self._last_pong,
                        user_id=user_id,
                    )
                )
            user = (
                session.get(User, self.current_user_id)
                if self.current_user_id
                else None
            )
            if user is not None:
                user.last_seen = datetime.datetime.now(tz=datetime.timezone.utc)
            session.commit()
        return cleared

    def data_received(self, chunk: bytes) -> Optional[Awaitable[None]]:
        raise RuntimeError(f"Data streaming not supported for {self.__class__}")

    def check_origin(self, origin):
        if self.settings.get("debug", False):
            return True
        return super().check_origin(origin)

    @gen.coroutine
    def open(self, *args: str, **kwargs: str) -> Optional[Awaitable[None]]:
        app_metrics.ws_connections.inc()
        self._counted_connection = True
        self.__setattr__("internal_id", str(uuid4()))
        self._placeholder_id = self.__getattribute__("internal_id")
        self.application.clients.append(self)

        self.update_session(user_id=self.current_user_id)
        get_logger().info(f"WebSocket opened from: {self.request.remote_ip}")

        yield self.write_message(
            {"OP": "SET_UUID", "DATA": self.__getattribute__("internal_id")}
        )
        yield self.write_message({"OP": "NOOP", "DATA": {}, "ACTION": "GET_SETTINGS"})

    def on_close(self) -> None:
        """Handle the socket closing, without treating the close as final.

        Tornado calls this when the socket drops, and ``write_message`` calls it
        again if a write finds the socket closed, so it only acts once per
        handler. If a connection authenticated as the row's owner still holds
        this uuid (the owner's reloaded tab, or a duplicate of that
        tab), nothing is released. Otherwise the uuid's grace deadline starts
        (see :func:`schedule_disconnect_deadline`), unless one is already
        running, in which case the original deadline is kept. At the deadline
        :func:`finalise_disconnect` releases the Session row, its edit/cut lock
        and live-show leadership, unless the owner has authenticated again by
        then. The handler leaves any collaborative-editing room immediately. If
        it was the room's last editor, :func:`close_room_if_editorless` runs after
        the window (not cancelled; it does nothing if an editor has rejoined).
        See issue #1419.
        """
        if self._close_handled:
            return
        self._close_handled = True
        if self._counted_connection:
            self._counted_connection = False
            app_metrics.ws_connections.dec()

        if self in self.application.clients:
            self.application.clients.remove(self)
        self._leave_room()

        internal_id = getattr(self, "internal_id", None)
        user_part = (
            f"{self.current_username} ({self.request.remote_ip})"
            if self.current_username
            else self.request.remote_ip
        )
        if internal_id is None:
            get_logger().info(f"WebSocket closed from: {user_part}")
            return

        try:
            _, owner_id = row_owner(self.application, internal_id)
        except Exception:
            get_logger().exception(f"Could not read the row of client {internal_id}")
            owner_id = None
        if owner_is_connected(self.application, internal_id, owner_id):
            get_logger().info(
                f"WebSocket closed from: {user_part} (client {internal_id} is still "
                f"connected as its owner; nothing to release)"
            )
            return

        registry = self.application.pending_disconnects
        if schedule_disconnect_deadline(self.application, internal_id):
            get_logger().info(
                f"WebSocket closed from: {user_part} (client {internal_id} held for "
                f"{registry.grace_seconds:g}s reconnect grace window)"
            )
        else:
            get_logger().info(
                f"WebSocket closed from: {user_part} (client {internal_id} keeps "
                f"its original grace deadline)"
            )

    def _leave_room(self) -> None:
        """Remove this (closed) handler from the collaborative-editing room.

        If it was the room's last editor, or this was the last client left in
        an already-editorless room (Phase 4 Step A: a plain viewer, not just an
        editor, can now be that last client), closing the room is deferred to
        the end of the grace window, so a reloading editor (or viewer) that
        rejoins in time keeps the room and its other viewers never see
        ``ROOM_CLOSED``.
        """
        room_manager = getattr(self.application, "room_manager", None)
        room = room_manager.get_room_for_client(self) if room_manager else None
        if room is None:
            return
        was_editor = room.clients.get(self) == "editor"
        room.remove_client(self)
        app = self.application

        async def _broadcast_members():
            try:
                with app.get_db().sessionmaker() as session:
                    await room.broadcast_members(session)
            except Exception:
                get_logger().exception("Error in on_close members broadcast")

        IOLoop.current().add_callback(_broadcast_members)
        if (was_editor and not room.has_editors) or room.is_empty:
            schedule_room_close(app, room)

    # ------------------------------------------------------------------
    # Ownership: a uuid is identity, not a credential
    # ------------------------------------------------------------------

    def _owned_row(self, session) -> Optional[Session]:
        """Return this connection's Session row if the connection owns it.

        The ownership rule: the edit/cut lock and leadership recorded against a
        uuid may only be used by a connection authenticated as the row's owner.

        :param session: Active SQLAlchemy session.
        :returns: The row, or None if it is missing or owned by someone else (or
            this connection is not authenticated).
        """
        if self.current_user_id is None:
            return None
        entry = session.get(Session, self.__getattribute__("internal_id"))
        if entry is None or entry.user_id != self.current_user_id:
            return None
        return entry

    def _is_leader(self, session, show_session: Optional[ShowSession]) -> bool:
        """Return True if this connection may act as the live-show leader.

        Requires the uuid to hold leadership, the connection to be authenticated
        as the show session's user, and the row to be owned by that user.

        :param session: Active SQLAlchemy session.
        :param show_session: The running show session, or None.
        """
        return (
            show_session is not None
            and show_session.client_internal_id == self.__getattribute__("internal_id")
            and show_session.user_id is not None
            and show_session.user_id == self.current_user_id
            and self._owned_row(session) is not None
        )

    def _reconcile_after_auth(self, user_id: int) -> None:
        """Settle who owns this connection's uuid once it has authenticated.

        A different user never inherits another user's client uuid:

        * No row, a row with no owner (a placeholder that never authenticated),
          or a row owned by *user_id*: this user owns it. Its grace deadline (if
          any) is cancelled and its lock and leadership carry on.
        * A row owned by another user: this connection is moved to a fresh uuid
          of its own (:meth:`_move_to_fresh_uuid`), and the client is told to
          store it. The other user's row is left alone, and if its owner is not
          connected on it, its normal grace deadline runs.
        * Finally, a departed leader coming back after its deadline reclaims
          leadership (see :meth:`_reclaim_leadership`).

        :param user_id: The authenticated user.
        """
        internal_id = self.__getattribute__("internal_id")
        exists, owner_id = row_owner(self.application, internal_id)

        if exists and owner_id is not None and owner_id != user_id:
            self._move_to_fresh_uuid(
                user_id, f"client {internal_id} belongs to user {owner_id}"
            )
            if not owner_is_connected(self.application, internal_id, owner_id):
                schedule_disconnect_deadline(self.application, internal_id)
        else:
            self.update_session(user_id=user_id)
            if self.application.pending_disconnects.cancel(disconnect_key(internal_id)):
                get_logger().info(
                    f"Client {internal_id} is back as its owner; grace deadline "
                    f"cancelled"
                )
        self._reclaim_leadership(user_id)

    def _move_to_fresh_uuid(self, user_id: int, reason: str) -> None:
        """Give this connection a new client uuid of its own, owned by *user_id*.

        Used when the uuid it holds belongs to another user, so that a tab is
        never stuck on a uuid it cannot use. The client is sent
        ``REASSIGN_UUID`` with the new uuid and stores it in place of the old
        one, without trying to resume anything.

        :param user_id: The authenticated user who will own the new uuid.
        :param reason: Why, for the log.
        """
        old_uuid = self.__getattribute__("internal_id")
        new_uuid = str(uuid4())
        with self.make_session() as session:
            session.add(
                Session(
                    internal_id=new_uuid,
                    remote_ip=self.request.remote_ip,
                    last_ping=self._last_ping,
                    last_pong=self._last_pong,
                    user_id=user_id,
                )
            )
            session.commit()
        self.__setattr__("internal_id", new_uuid)
        get_logger().info(
            f"Moved a connection of user {user_id} from client {old_uuid} to a fresh "
            f"client {new_uuid}: {reason}"
        )
        safe_write(self, {"OP": "REASSIGN_UUID", "DATA": new_uuid})

    def _reclaim_leadership(self, user_id: int) -> None:
        """Give leadership back to a departed leader that authenticated again.

        The departed leader is recognised by ``last_client_internal_id``: either
        this connection holds that uuid, or it presented it with REFRESH_CLIENT
        but was kept on a fresh uuid because that client's row had gone. Only
        the show session's user can reclaim.

        :param user_id: The authenticated user.
        """
        internal_id = self.__getattribute__("internal_id")
        with self.make_session() as session:
            live_session = get_live_session(self.application, session)
            if (
                live_session is None
                or live_session.client_internal_id is not None
                or live_session.last_client_internal_id
                not in (internal_id, self._presented_uuid)
                or live_session.user_id != user_id
                # Defence in depth: reconcile only reaches here once the row is
                # owned by user_id, so this check cannot fail today.
                or self._owned_row(session) is None
            ):
                return
            live_session.client_internal_id = internal_id
            live_session.last_client_internal_id = None
            latest_line_ref = live_session.latest_line_ref
            session.commit()
        get_logger().info(f"Client {internal_id} reclaimed live-show leadership")
        safe_write(
            self,
            {
                "OP": "NOOP",
                "ACTION": "ELECTED_LEADER",
                "DATA": {"latest_line_ref": latest_line_ref},
            },
        )
        broadcast(self.application, "GET_SHOW_SESSION_DATA")

    async def authenticate_with_token(self, token):
        """Authenticate using a JWT token.

        A failed authentication changes nothing on the row: the connection simply
        stays unauthenticated and so cannot use any privilege recorded against
        its uuid. If settling ownership fails (for example a database error),
        the connection is left unauthenticated and told so, never half
        authenticated.

        :param token: The JWT access token.
        :returns: True on success.
        """
        user = await self._user_for_token(token)
        if user is None:
            return False

        previous = (self.current_user_id, self.current_username)
        self.current_user_id = user.id
        self.current_username = user.username
        try:
            self._reconcile_after_auth(user.id)
        except Exception:
            self.current_user_id, self.current_username = previous
            get_logger().exception(
                f"Could not settle client {getattr(self, 'internal_id', '?')} for "
                f"user {user.id} ({self.request.remote_ip}); not authenticated"
            )
            await self.write_message(
                {"OP": "WS_AUTH_ERROR", "DATA": "Authentication failed"}
            )
            return False
        get_logger().info(
            f"WebSocket authenticated: {user.username} from {self.request.remote_ip}"
        )

        await self.write_message(
            {
                "OP": "WS_AUTH_SUCCESS",
                "DATA": {"user_id": user.id, "username": user.username},
            }
        )
        return True

    async def _user_for_token(self, token) -> Optional[User]:
        """Validate *token*, sending ``WS_AUTH_ERROR`` on failure.

        :param token: The JWT access token.
        :returns: The (detached) User, or None if the token is not acceptable.
        """
        payload, reason = await self.application.jwt_service.validate_access_token(
            token
        )
        error = {
            None: None,
            TOKEN_REVOKED: "Revoked token",
            TOKEN_EXPIRED: "Token expired (lifetime exceeded)",
            TOKEN_VERSION_INVALID: "Token no longer valid",
        }.get(reason, "Invalid or expired token")
        user = None
        if error is None:
            with self.make_session() as session:
                user = session.get(User, int(payload["user_id"]))
                if user is None:
                    error = "User not found"
                else:
                    session.expunge(user)
        if error is not None:
            await self.write_message({"OP": "WS_AUTH_ERROR", "DATA": error})
            return None
        return user

    async def on_message(self, message: Union[str, bytes]):
        """Parse and dispatch an incoming WebSocket frame.

        Malformed frames (not JSON, no ``OP`` key, or a non-string ``OP``) are
        logged as a warning and dropped. Otherwise the op is routed to the auth,
        script-room or session handler. An exception raised by a handler is logged
        and swallowed so the connection stays open.

        Two debug lines are logged per well-formed frame: one *before* dispatch
        carrying the payload (so a hung op or dropped connection still leaves a
        record), and one in a ``finally`` after it with the elapsed time, which is
        emitted even when the handler raises. When the ``log_redaction`` setting is
        on, the payload is replaced by ``<op> (<n> bytes)`` since
        ``AUTHENTICATE`` / ``REFRESH_TOKEN`` frames carry live JWTs.

        :param message: The raw frame as received from the client.
        :type message: Union[str, bytes]
        """
        user_part = (
            f"{self.current_username} ({self.request.remote_ip})"
            if self.current_username
            else self.request.remote_ip
        )
        raw = message
        size = len(message)

        try:
            message = json.loads(message)
            ws_op = message["OP"]
            if not isinstance(ws_op, str):
                raise TypeError("OP must be a string")
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            if self.application.digi_settings.get_sync("log_redaction"):
                content = f"<{size} bytes>"
            else:
                content = raw
            app_metrics.ws_messages_total.labels(app_metrics.OTHER_OP).inc()
            get_logger().warning(
                f"Malformed WS message from {self.request.remote_ip}: "
                f"{type(e).__name__}: {e} {content}"
            )
            return

        app_metrics.ws_messages_total.labels(
            app_metrics.bounded_op(ws_op, self._KNOWN_OPS)
        ).inc()

        # Connection boundary: an exception escaping on_message ends Tornado's
        # read loop without calling on_close, leaving a handler that no longer
        # reads frames but still counts as a connected owner. Each op keeps its
        # own state consistent (authentication rolls itself back), so a failed
        # op is logged and the connection carries on.
        # Logged before dispatch so a hung op or a dropped connection still leaves
        # a record of what arrived. With redaction on never log the payload:
        # AUTHENTICATE / REFRESH_TOKEN carry live JWTs.
        if self.application.digi_settings.get_sync("log_redaction"):
            summary = f"{ws_op} ({size} bytes)"
        else:
            summary = raw
        get_logger().debug(f"WebSocket message from {user_part}: {summary}")

        start_time = time.monotonic()
        try:
            if ws_op in ("AUTHENTICATE", "REFRESH_TOKEN"):
                await self._handle_auth_op(ws_op, message)
            elif ws_op == "EVENTS_REPLAY":
                await self._handle_events_replay(message)
            elif ws_op in self._SCRIPT_ROOM_OP_HANDLERS:
                await self._handle_script_room_op(ws_op, message)
            else:
                await self._handle_session_op(ws_op, message)
        except Exception:
            get_logger().exception(
                f"Unhandled error in WS op {ws_op} from client "
                f"{getattr(self, 'internal_id', '?')} ({self.request.remote_ip})"
            )
        finally:
            elapsed_ms = 1000.0 * (time.monotonic() - start_time)
            get_logger().debug(
                f"WebSocket message from {user_part}: {ws_op} (took {elapsed_ms:.2f}ms)"
            )

    async def _handle_auth_op(self, ws_op: str, message: dict) -> None:
        """Handle ``AUTHENTICATE`` / ``REFRESH_TOKEN``.

        :param ws_op: The operation code.
        :param message: The full parsed message dict.
        """
        data = message.get("DATA")
        token = data.get("token") if isinstance(data, dict) else None
        if not token:
            await self.write_message(
                {"OP": "WS_AUTH_ERROR", "DATA": "No token provided"}
            )
            return
        success = await self.authenticate_with_token(token)
        if success and ws_op == "REFRESH_TOKEN":
            await self.write_message({"OP": "WS_TOKEN_REFRESH_SUCCESS", "DATA": {}})

    async def _handle_events_replay(self, message: dict) -> None:
        """Handle ``EVENTS_REPLAY``: replay buffered events to this socket only.

        Touches only the in-memory event log. Authorization comes from the audience
        stored in the log, never from the channel string. The reply is ``reset``
        (with no events) for an unknown channel, a different epoch, an aged-out
        range, an audience mismatch, an unauthenticated socket on a per-user
        channel, or an oversized reply.

        A malformed request (``DATA`` not an object, ``channel`` not a string, or
        ``since`` not an integer) gets a ``reset`` reply only when ``channel`` and
        ``request_id`` are both strings, since without them the client could not
        route or match it. The op needs no authentication, so what a client sends
        is logged at debug level unless the socket is authenticated, the channel is
        one it may read and ``since`` is between 0 and ``REPLAY_MAX_SINCE``; a
        ``since`` outside that is logged as "out of range", and logged channel names
        are truncated.

        :param message: The full parsed message dict.
        """
        data = message.get("DATA")
        if not isinstance(data, dict):
            get_logger().debug("Ignored EVENTS_REPLAY: DATA must be an object")
            return
        channel = data.get("channel")
        since = data.get("since")
        request_id = data.get("request_id")
        if (
            not isinstance(channel, str)
            or not isinstance(since, int)
            or isinstance(since, bool)
        ):
            get_logger().debug("Ignored EVENTS_REPLAY: invalid channel or since")
            # With a channel and request_id the client can be told, not left to time out.
            if isinstance(channel, str) and isinstance(request_id, str):
                await self._send_events_replay(channel, request_id, 0, None)
            return

        allowed, version, events, reason = self._collect_replay(
            channel, data.get("epoch"), since
        )
        if events is None:
            # ``since`` may be from an earlier epoch, so it is not compared with ``version``.
            in_range = 0 <= since <= self.REPLAY_MAX_SINCE
            trusted = allowed and self.current_user_id is not None and in_range
            log = get_logger().info if trusted else get_logger().debug
            shown_since = since if in_range else "out of range"
            log(
                f"EVENTS_REPLAY reset for channel {channel[:64]!r} "
                f"since {shown_since}: {reason}"
            )
        await self._send_events_replay(channel, request_id, version, events)

    def _collect_replay(
        self, channel: str, epoch, since: int
    ) -> Tuple[bool, int, Optional[list], str]:
        """Work out an ``EVENTS_REPLAY`` reply.

        :param channel: Channel as the client named it.
        :param epoch: Epoch the client holds.
        :param since: Last version the client received.
        :return: ``(allowed, version, events, reason)``; ``events`` is ``None`` for a
            reset, and ``version`` is 0 when not disclosed.
        """
        event_log = self.application.event_log
        known, audience_user = event_log.audience(channel)
        if not known or audience_user not in (None, self.current_user_id):
            return False, 0, None, "unknown channel or not permitted"
        _, version = event_log.current(channel)
        if epoch != event_log.epoch:
            return True, version, None, "different epoch"
        found = event_log.since(channel, since)
        if found is None:
            return True, version, None, "events aged out"
        events = [
            {"version": e.version, "action": e.action, "data": e.data, "scope": e.scope}
            for e in found
        ]
        if len(json.dumps(events)) > self.REPLAY_MAX_BYTES:
            return True, version, None, "reply too large"
        return True, version, events, ""

    async def _send_events_replay(
        self, channel: str, request_id, version: int, events: Optional[list]
    ) -> None:
        """Send an ``EVENTS_REPLAY`` reply to this socket.

        :param channel: Channel as the client named it.
        :param request_id: Echoed so the client can match the reply.
        :param version: The channel's current version (0 when not disclosed).
        :param events: Serialised events, or ``None`` to tell the client to reset.
        """
        await self.write_message(
            {
                "OP": "EVENTS_REPLAY",
                "ACTION": "NOOP",
                "DATA": {
                    "channel": channel,
                    "epoch": self.application.event_log.epoch,
                    "version": version,
                    "request_id": request_id,
                    "reset": events is None,
                    "events": events or [],
                },
            }
        )

    async def _handle_session_op(self, ws_op: str, message: dict) -> None:
        """Handle client-session and live-show operations.

        :param ws_op: The operation code.
        :param message: The full parsed message dict.
        """
        with self.make_session() as session:
            entry: Session = session.get(Session, self.__getattribute__("internal_id"))
            current_show = await self.application.digi_settings.get("current_show")
            show = session.get(Show, current_show) if current_show else None

            if ws_op == "NEW_CLIENT":
                await self._claim_vacant_leadership(session, show)
            elif ws_op == "REFRESH_CLIENT":
                self._resume_client(message.get("DATA"))
            elif ws_op in self._LEADER_OP_HANDLERS:
                await self._handle_leader_op(session, show, entry, ws_op, message)
            elif ws_op == "LIVE_SHOW_JUMP_TO_PAGE":
                await self._handle_jump_op(session, show, entry, ws_op, message)
            else:
                get_logger().warning(
                    f"Unknown OP {ws_op} received from "
                    f"WebSocket connection {self.request.remote_ip}"
                )

    @staticmethod
    def _live_show_session(session, show: Optional[Show]) -> Optional[ShowSession]:
        """Return the show's current live ShowSession, or None."""
        if show and show.current_session_id:
            return session.get(ShowSession, show.current_session_id)
        return None

    async def _handle_leader_op(
        self, session, show: Optional[Show], entry, ws_op: str, message: dict
    ) -> None:
        """Run a leader-only live-show op if this connection is the leader."""
        show_session = self._live_show_session(session, show)
        # Ownership rule: only the authenticated show user on its own row.
        if not self._is_leader(session, show_session):
            get_logger().debug(
                f"Ignored {ws_op} from client "
                f"{self.__getattribute__('internal_id')} (user "
                f"{self.current_user_id}): not the live-show leader"
            )
            return
        data = message.get("DATA")
        if not isinstance(data, dict):
            get_logger().warning(f"Ignored {ws_op}: DATA must be an object")
            return
        handler = getattr(self, self._LEADER_OP_HANDLERS[ws_op])
        await handler(session, show_session, entry, data)

    async def _handle_jump_op(
        self, session, show: Optional[Show], entry, ws_op: str, message: dict
    ) -> None:
        """Run ``LIVE_SHOW_JUMP_TO_PAGE`` if the user has show EXECUTE access."""
        show_session = self._live_show_session(session, show)
        if show_session and self._user_has_show_execute_access(session, show):
            await self._op_jump_to_page(
                session, show_session, entry, message.get("DATA")
            )
            return
        get_logger().debug(
            f"Ignored {ws_op} from client "
            f"{self.__getattribute__('internal_id')} (user "
            f"{self.current_user_id}): no show execute access"
        )

    def _resume_client(self, new_uuid: Any) -> None:
        """Handle ``REFRESH_CLIENT``: a reconnecting page resumes its old uuid.

        This restores *identity only*. If *new_uuid* still has a Session row
        (inside its grace window, or still held by another connection), the
        placeholder row that :meth:`open` created is deleted and this connection
        switches to *new_uuid*. It does **not** cancel the uuid's grace deadline
        and grants nothing: uuids are not secret, so the lock and leadership
        recorded against the uuid can only be used once this connection
        authenticates as the row's owner (see :meth:`_owned_row`), and only that
        authentication cancels the deadline (:meth:`_reconcile_after_auth`).

        If the row has gone (its deadline passed), it is **not** recreated: an
        unowned recreated row could be claimed by whoever authenticates first.
        The connection keeps its own fresh uuid, the client is told to store it
        (``REASSIGN_UUID``), and the presented uuid is remembered so the show's
        user can still reclaim leadership it held under it
        (:meth:`_reclaim_leadership`).

        A connection can resume at most once, and invalid payloads are ignored.

        :param new_uuid: The uuid the client asks to resume.
        """
        if not isinstance(new_uuid, str) or not new_uuid:
            get_logger().warning(
                f"REFRESH_CLIENT with invalid uuid from {self.request.remote_ip}"
            )
            return
        if self._resumed:
            get_logger().warning(
                f"Ignoring repeated REFRESH_CLIENT from {self.request.remote_ip}; "
                f"this connection already resumed a client"
            )
            return
        if new_uuid == self.__getattribute__("internal_id"):
            return

        with self.make_session() as session:
            entry = session.get(Session, new_uuid)
            if entry is not None:
                placeholder = session.get(Session, self._placeholder_id)
                if placeholder is not None:
                    session.delete(placeholder)
                    self.application.repair_clients.discard(self._placeholder_id)
                entry.remote_ip = self.request.remote_ip
                entry.last_ping = self._last_ping
                entry.last_pong = self._last_pong
                session.commit()
        # Only change in-memory state once the database agrees.
        self._resumed = True
        self._presented_uuid = new_uuid

        if entry is None:
            placeholder_id = self.__getattribute__("internal_id")
            get_logger().info(
                f"WebSocket from {self.request.remote_ip} asked to resume client "
                f"{new_uuid}, which no longer exists; keeping {placeholder_id}"
            )
            safe_write(self, {"OP": "REASSIGN_UUID", "DATA": placeholder_id})
            if self.current_user_id is not None:
                self._reclaim_leadership(self.current_user_id)
            return

        self.__setattr__("internal_id", new_uuid)
        get_logger().info(
            f"WebSocket from {self.request.remote_ip} resumed client {new_uuid}"
        )
        if self.current_user_id is not None:
            # Already authenticated on this socket: settle ownership now.
            self._reconcile_after_auth(self.current_user_id)

    async def _op_script_scroll(self, session, show_session, entry, data) -> None:
        """Leader op ``SCRIPT_SCROLL``: record and broadcast the leader's line."""
        line_ref = data.get("current_line")
        if not isinstance(line_ref, str):
            get_logger().warning("Ignored SCRIPT_SCROLL: invalid current_line")
            return
        show_session.latest_line_ref = line_ref
        session.commit()
        await self.application.ws_send_to_all("NOOP", "SCRIPT_SCROLL", data)

    async def _op_begin_interval(self, session, show_session, entry, data) -> None:
        """Leader op ``BEGIN_INTERVAL``: start an interval after the given act."""
        act_id = data.get("actId")
        length = data.get("length")
        if not entry:
            get_logger().warning(
                "Ignored BEGIN_INTERVAL: no session entry for this connection"
            )
            return
        if (
            isinstance(act_id, bool)
            or not isinstance(act_id, int)
            or isinstance(length, bool)
            or not isinstance(length, (int, float))
        ):
            get_logger().warning("Ignored BEGIN_INTERVAL: invalid actId or length")
            return
        act: Optional[Act] = session.get(Act, act_id)
        if act is None:
            get_logger().warning("Ignored BEGIN_INTERVAL: unknown act")
            return
        show_interval = Interval(
            session_id=show_session.id,
            act_id=act.id,
            initial_length=length,
        )
        session.add(show_interval)
        session.flush()
        show_session.current_interval_id = show_interval.id
        session.commit()
        await self.application.ws_send_to_all("NOOP", "GET_SHOW_SESSION_DATA", {})

    async def _op_end_interval(self, session, show_session, entry, data) -> None:
        """Leader op ``END_INTERVAL``: end the current interval."""
        current_interval: Interval = session.get(
            Interval, show_session.current_interval_id
        )
        if current_interval:
            current_interval.end_datetime = datetime.datetime.now(
                tz=datetime.timezone.utc
            )
        show_session.current_interval_id = None
        session.commit()
        await self.application.ws_send_to_all("NOOP", "GET_SHOW_SESSION_DATA", {})

    async def _op_reload_clients(self, session, show_session, entry, data) -> None:
        """Leader op ``RELOAD_CLIENTS``: tell every client to reload."""
        await self.application.ws_send_to_all("RELOAD_CLIENT", "NOOP", {})

    async def _op_jump_to_page(self, session, show_session, entry, data) -> None:
        """Handle ``LIVE_SHOW_JUMP_TO_PAGE``: move the live position and reload all.

        Gated on show EXECUTE access (or admin), not leadership. The page must be
        a positive integer; anything else is ignored.
        """
        page = data.get("page") if isinstance(data, dict) else None
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            get_logger().warning(
                f"Ignored LIVE_SHOW_JUMP_TO_PAGE: invalid page {page!r}"
            )
            return
        show_session.latest_line_ref = f"page_{page}_line_0"
        session.commit()
        await self.application.ws_send_to_all("RELOAD_CLIENT", "NOOP", {})

    async def _claim_vacant_leadership(self, session, show: Optional[Show]) -> None:
        """Handle ``NEW_CLIENT``: take live-show leadership if nobody holds it.

        Only a connection authenticated as the show session's user, on a row it
        owns, can claim it.

        :param session: Active SQLAlchemy session.
        :param show: The currently loaded Show, or None.
        """
        if not (self.current_user_id and show and show.current_session_id):
            return
        show_session = session.get(ShowSession, show.current_session_id)
        if (
            show_session is None
            or show_session.client_internal_id
            or show_session.user_id != self.current_user_id
            or self._owned_row(session) is None
        ):
            return
        show_session.client_internal_id = self.__getattribute__("internal_id")
        # A fresh leader supersedes any earlier leader's claim to reclaim on
        # reconnect (same as election does).
        show_session.last_client_internal_id = None
        session.commit()
        await self.write_message(
            {
                "OP": "NOOP",
                "ACTION": "ELECTED_LEADER",
                "DATA": {"latest_line_ref": show_session.latest_line_ref},
            }
        )
        await self.application.ws_send_to_all("NOOP", "GET_SHOW_SESSION_DATA", {})

    async def _is_live_session_active(self) -> bool:
        """Return True if a show session is currently running.

        :returns: True if the current show has an active session, False otherwise.
        """
        current_show_id = await self.application.digi_settings.get("current_show")
        if not current_show_id:
            return False
        with self.make_session() as session:
            show = session.get(Show, current_show_id)
            return bool(show and show.current_session_id)

    def _is_collab_editing_enabled(self) -> bool:
        """Return True if the server is in collaborative script editing mode.

        :returns: The collaborative script editing setting.
        """
        return bool(self.application.digi_settings.get_sync(COLLAB_EDITING_SETTING))

    async def _get_current_show(self, session) -> Optional[Show]:
        """Look up the currently-loaded Show, if any.

        :param session: Active SQLAlchemy session.
        :returns: The current Show, or None if no show is loaded.
        """
        current_show_id = await self.application.digi_settings.get("current_show")
        return session.get(Show, current_show_id) if current_show_id else None

    def _user_has_script_write_access(self, session, show: Optional[Show]) -> bool:
        """Return True if the connected user is an admin or has WRITE on *show*.

        :param session: Active SQLAlchemy session.
        :param show: The current Show, or None.
        :returns: True if the user may request script edit/cuts access.
        """
        user = session.get(User, self.current_user_id) if self.current_user_id else None
        if not user:
            return False
        return user.is_admin or bool(
            show and self.application.rbac.has_role(user, show, Role.WRITE)
        )

    def _user_has_show_execute_access(self, session, show: Optional[Show]) -> bool:
        """Return True if the connected user is an admin or has EXECUTE on *show*.

        :param session: Active SQLAlchemy session.
        :param show: The current Show, or None.
        :returns: True if the user may run live-show controls such as jump to page.
        """
        user = session.get(User, self.current_user_id) if self.current_user_id else None
        if not user:
            return False
        return user.is_admin or bool(
            show and self.application.rbac.has_role(user, show, Role.EXECUTE)
        )

    async def _reject_script_room_op(self, action: str, key: str, reason: str) -> None:
        """Send a one-line ``NOOP`` notice about a script-room op to this client.

        Despite the name, not always a failure: ``_warn_of_repaired_pages`` also
        uses this for an informational ``COLLAB_WARNING``, not a rejection.

        :param action: The ACTION value to send (e.g. ``REQUEST_EDIT_FAILURE``,
            ``COLLAB_ERROR``, ``COLLAB_WARNING``).
        :param key: The DATA key to carry *reason* (``"reason"``, ``"error"`` or
            ``"warning"``).
        :param reason: The human-readable message.
        """
        await self.write_message(
            {"OP": "NOOP", "ACTION": action, "DATA": {key: reason}}
        )

    async def _warn_of_repaired_pages(self, repaired_pages: list[int]) -> None:
        """Tell this client (not broadcast) that its own update corrupted a page.

        ``ensure_trailing_page``'s repair already fixes the shared Y.Doc for
        everyone via the broadcast update — this is purely about explaining it to
        whoever caused it, who would otherwise just see their content vanish with
        no indication why. A dedicated ``COLLAB_WARNING`` action, not
        ``COLLAB_ERROR``: the client's ``collabWarning()`` handler for this one
        does nothing but show a toast, deliberately staying clear of
        ``ownSaveInFlight``/``isDraftSaving`` so an unrelated, informational
        notice can never be mistaken for a save's own rejection.
        """
        if not repaired_pages:
            return
        plural = "s" if len(repaired_pages) > 1 else ""
        pages = ", ".join(str(p) for p in sorted(repaired_pages))
        await self._reject_script_room_op(
            "COLLAB_WARNING",
            "warning",
            f"Your last change left page{plural} {pages} corrupted; it has been "
            "reset to empty and any content there was lost.",
        )

    async def _require_editor_write_access(
        self, session, entry, *, error_action: str = "COLLAB_ERROR"
    ) -> bool:
        """Verify the session is an active editor with WRITE permission.

        Used by ``SAVE_SCRIPT_DRAFT`` / ``DISCARD_SCRIPT_DRAFT``, which both require
        the requester to already hold editor status on top of RBAC WRITE. Sends
        *error_action* and returns False on failure.

        :param session: Active SQLAlchemy session.
        :param entry: The requester's Session row, or None.
        :param error_action: The ACTION to send on failure — ``SAVE_SCRIPT_DRAFT``
            passes ``"SAVE_ERROR"`` so the client can tell its own save being
            rejected apart from an unrelated ``COLLAB_ERROR`` arriving while a
            save happens to be in flight (issue #1483); other callers default to
            ``COLLAB_ERROR``.
        :returns: True if the requester may proceed.
        """
        if (
            entry is None
            or not entry.is_editor
            or holds_repair_lock(self.application, entry)
            or self._owned_row(session) is None
        ):
            await self._reject_script_room_op(
                error_action, "error", ERROR_INSUFFICIENT_PERMISSIONS
            )
            return False
        show = await self._get_current_show(session)
        if not self._user_has_script_write_access(session, show):
            await self._reject_script_room_op(
                error_action, "error", ERROR_INSUFFICIENT_PERMISSIONS
            )
            return False
        return True

    async def _handle_script_room_op(self, ws_op: str, message: dict):
        """Handle script room and collaborative editing WebSocket operations.

        :param ws_op: The operation code.
        :param message: The full parsed message dict.
        """
        room_manager = getattr(self.application, "room_manager", None)
        if not room_manager:
            get_logger().warning("RoomManager not available, ignoring collab OP")
            return

        data = message.get("DATA")
        if not isinstance(data, dict):
            get_logger().warning(f"{ws_op}: DATA is not an object; treating as empty")
            data = {}

        # Everything that touches the shared draft only exists in collaborative mode;
        # in classic mode a stray client must not be able to open a room.
        # LEAVE_SCRIPT_ROOM stays allowed (harmless, and lets a client tidy up after
        # the mode is switched underneath it).
        if ws_op in _COLLAB_ONLY_OPS and not self._is_collab_editing_enabled():
            # SAVE_SCRIPT_DRAFT gets SAVE_ERROR here too (#1483), not just from its
            # own handler below: this check runs before that handler ever sees the
            # message, and nothing here requires the sender to be an editor —
            # _require_editor_write_access is what actually enforces that, further
            # down. A client whose own save is still in flight when the mode flips
            # off (e.g. it was the room's last editor and just left, unblocking the
            # admin's change) must not have that save's SAVE_ERROR arrive as a
            # COLLAB_ERROR instead, which collabError() no longer resolves.
            await self._reject_script_room_op(
                "SAVE_ERROR" if ws_op == "SAVE_SCRIPT_DRAFT" else "COLLAB_ERROR",
                "error",
                ERROR_COLLAB_EDITING_DISABLED,
            )
            return

        handler = getattr(self, self._SCRIPT_ROOM_OP_HANDLERS[ws_op])
        await handler(room_manager, data)

    async def _op_request_script_edit(self, room_manager, data: dict) -> None:
        """Handle ``REQUEST_SCRIPT_EDIT`` (see :meth:`_handle_script_room_op`)."""
        with self.make_session() as session:
            entry = session.get(Session, self.__getattribute__("internal_id"))
            if entry is None:
                get_logger().warning(
                    "REQUEST_SCRIPT_EDIT: session entry not found (race with on_close?)"
                )
                return
            show = await self._get_current_show(session)

            if show and show.current_session_id:
                await self._reject_script_room_op(
                    "REQUEST_EDIT_FAILURE",
                    "reason",
                    ERROR_EDIT_BLOCKED_BY_LIVE_SESSION,
                )
                return

            # Ownership rule: the lock is recorded against this uuid's row,
            # so only a connection authenticated as the row's owner may take it.
            if (
                not self._user_has_script_write_access(session, show)
                or self._owned_row(session) is None
            ):
                await self._reject_script_room_op(
                    "REQUEST_EDIT_FAILURE",
                    "reason",
                    ERROR_INSUFFICIENT_PERMISSIONS,
                )
                return

            client_id = self.__getattribute__("internal_id")
            # A repair is not a way of editing, so it is allowed in either mode
            repair = data.get("repair") is True

            # The collaborative editor announces itself with `collab: true`.
            # Requiring the announcement to match the server's mode means an
            # old-UI client is refused up front in collaborative mode, instead of
            # letting it edit and then fail (and lose its work) at save time.
            collab_enabled = self._is_collab_editing_enabled()
            # An explicit boolean is required so a client that omits the flag
            # (a stale UI, or cut mode) is never mistaken for a collab request.
            if not repair and data.get("collab", False) is not collab_enabled:
                await self._reject_script_room_op(
                    "REQUEST_EDIT_FAILURE",
                    "reason",
                    ERROR_COLLAB_EDITING_ENABLED
                    if collab_enabled
                    else ERROR_COLLAB_EDITING_DISABLED,
                )
                return

            cutters = session.scalars(select(Session).where(Session.is_cutting)).all()
            if cutters:
                await self.write_message(
                    {
                        "OP": "NOOP",
                        "ACTION": "REQUEST_EDIT_FAILURE",
                        "DATA": {"reason": ERROR_EDIT_BLOCKED_BY_CUTTER},
                    }
                )
                return

            other_editors = session.scalars(
                select(Session.internal_id).where(
                    Session.is_editor, Session.internal_id != client_id
                )
            ).all()
            # Classic (REST) editing has no way to reconcile concurrent writers,
            # so it stays single-editor; only collaborative mode allows several.
            # Neither mode allows anyone to edit alongside a repair.
            if other_editors and (
                repair
                or not collab_enabled
                or self.application.repair_clients.intersection(other_editors)
            ):
                await self._reject_script_room_op(
                    "REQUEST_EDIT_FAILURE",
                    "reason",
                    ERROR_EDIT_BLOCKED_BY_EDITOR,
                )
                return

            if (
                repair
                and entry.is_editor
                and not holds_repair_lock(self.application, entry)
            ):
                await self._reject_script_room_op(
                    "REQUEST_EDIT_FAILURE",
                    "reason",
                    ERROR_REPAIR_BLOCKED_BY_OWN_EDIT,
                )
                return

            entry.is_editor = True
            session.commit()
            if repair:
                self.application.repair_clients.add(client_id)
            else:
                self.application.repair_clients.discard(client_id)

        room = room_manager.get_room_for_client(self)
        if room and not repair:
            room.add_client(self, "editor")
            with self.make_session() as session:
                await room.broadcast_members(session)

        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_CONFIG_STATUS", {})

    async def _op_request_script_cuts(self, room_manager, data: dict) -> None:
        """Handle ``REQUEST_SCRIPT_CUTS`` (see :meth:`_handle_script_room_op`)."""
        with self.make_session() as session:
            entry = session.get(Session, self.__getattribute__("internal_id"))
            if entry is None:
                get_logger().warning(
                    "REQUEST_SCRIPT_CUTS: session entry not found (race with on_close?)"
                )
                return
            show = await self._get_current_show(session)

            if show and show.current_session_id:
                await self._reject_script_room_op(
                    "REQUEST_EDIT_FAILURE",
                    "reason",
                    ERROR_EDIT_BLOCKED_BY_LIVE_SESSION,
                )
                return

            # Ownership rule: the lock is recorded against this uuid's row,
            # so only a connection authenticated as the row's owner may take it.
            if (
                not self._user_has_script_write_access(session, show)
                or self._owned_row(session) is None
            ):
                await self._reject_script_room_op(
                    "REQUEST_EDIT_FAILURE",
                    "reason",
                    ERROR_INSUFFICIENT_PERMISSIONS,
                )
                return

            cutters = session.scalars(
                select(Session).where(
                    Session.is_cutting,
                    Session.internal_id != self.__getattribute__("internal_id"),
                )
            ).all()
            if cutters:
                await self.write_message(
                    {
                        "OP": "NOOP",
                        "ACTION": "REQUEST_EDIT_FAILURE",
                        "DATA": {"reason": ERROR_CUTS_BLOCKED_BY_CUTTER},
                    }
                )
                return

            editors = session.scalars(select(Session).where(Session.is_editor)).all()
            if editors:
                await self.write_message(
                    {
                        "OP": "NOOP",
                        "ACTION": "REQUEST_EDIT_FAILURE",
                        "DATA": {"reason": ERROR_CUTS_BLOCKED_BY_EDITOR},
                    }
                )
                return

            if show:
                script = session.scalar(select(Script).where(Script.show_id == show.id))
                if script and script.current_revision:
                    if await room_manager.has_unsaved_changes():
                        await self.write_message(
                            {
                                "OP": "NOOP",
                                "ACTION": "REQUEST_EDIT_FAILURE",
                                "DATA": {"reason": ERROR_CUTS_BLOCKED_BY_DRAFT},
                            }
                        )
                        return

            entry.is_cutting = True
            session.commit()

        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_CONFIG_STATUS", {})

    async def _op_stop_script_edit(self, room_manager, data: dict) -> None:
        """Handle ``STOP_SCRIPT_EDIT`` (see :meth:`_handle_script_room_op`)."""
        with self.make_session() as session:
            # Only the owner can give up the lock; a socket that merely
            # presented the uuid must not be able to strip it.
            entry = self._owned_row(session)
            if entry and (entry.is_editor or entry.is_cutting):
                entry.is_editor = False
                entry.is_cutting = False
                session.commit()
                self.application.repair_clients.discard(entry.internal_id)

        room = room_manager.get_room_for_client(self)
        if room:
            room.add_client(self, "viewer")
            with self.make_session() as session:
                await room.broadcast_members(session)
            if not room.has_editors:
                # checkpoint_if_dirty takes the room lock itself (unlike a direct
                # `if room._dirty: await room_manager._checkpoint_room(room)`,
                # which would race a concurrent save/discard of this same room).
                if await room_manager.checkpoint_if_dirty(room):
                    await self.application.ws_send_to_all(
                        "NOOP", "GET_SCRIPT_REVISIONS", {}
                    )
                # Phase 4 Step A: no close check here — this caller was just
                # added back to `room.clients` as a viewer above (`add_client`
                # a few lines up), so `room.is_empty` can never be true at this
                # point. The room only actually empties out, and gets closed,
                # when that viewer (or any other) later sends LEAVE_SCRIPT_ROOM
                # or disconnects — both already handle the close themselves.

        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_CONFIG_STATUS", {})

    async def _op_join_script_room(self, room_manager, data: dict) -> None:
        """Handle ``JOIN_SCRIPT_ROOM`` (see :meth:`_handle_script_room_op`)."""
        # Server-side revision lookup: the client never needs to tell us which
        # revision to join — there is only ever one active revision.
        current_show_id = await self.application.digi_settings.get("current_show")
        if not current_show_id:
            await self.write_message(
                {
                    "OP": "NOOP",
                    "ACTION": "COLLAB_ERROR",
                    "DATA": {"error": "No show loaded"},
                }
            )
            return
        with self.make_session() as lookup_session:
            show_obj = lookup_session.get(Show, current_show_id)
            script_obj = (
                lookup_session.scalar(
                    select(Script).where(Script.show_id == show_obj.id)
                )
                if show_obj
                else None
            )
            revision_id = script_obj.current_revision if script_obj else None
        if not revision_id:
            await self.write_message(
                {
                    "OP": "NOOP",
                    "ACTION": "COLLAB_ERROR",
                    "DATA": {"error": "No active revision"},
                }
            )
            return

        # Guard: block joining a room during a live show session
        if await self._is_live_session_active():
            await self.write_message(
                {
                    "OP": "NOOP",
                    "ACTION": "COLLAB_ERROR",
                    "DATA": {"error": ERROR_EDIT_BLOCKED_BY_LIVE_SESSION},
                }
            )
            return

        # Determine role from the session's is_editor flag (set authoritatively
        # by REQUEST_SCRIPT_EDIT which runs full RBAC enforcement).
        role = "viewer"
        if self.current_user_id:
            with self.make_session() as role_session:
                ws_session = self._owned_row(role_session)
                if (
                    ws_session
                    and ws_session.is_editor
                    and not holds_repair_lock(self.application, ws_session)
                ):
                    role = "editor"

        try:
            room = await room_manager.get_or_create_room(revision_id)
        except BrokenScriptError as exc:
            get_logger().error(
                f"Not opening revision {revision_id}: {exc} ({exc.problem})"
            )
            await self.write_message(
                {
                    "OP": "NOOP",
                    "ACTION": "COLLAB_ERROR",
                    "DATA": {"error": str(exc), "broken_script": True},
                }
            )
            return
        except Exception:
            get_logger().exception(
                f"Failed to build/load Y.Doc for revision {revision_id}"
            )
            await self.write_message(
                {
                    "OP": "NOOP",
                    "ACTION": "COLLAB_ERROR",
                    "DATA": {"error": "Failed to open script for editing"},
                }
            )
            return
        room.add_client(self, role)

        # Send initial sync: full document state
        sync_state = room.get_sync_state()
        await self.write_message(
            {
                "OP": "NOOP",
                "ACTION": "YJS_SYNC",
                "DATA": {
                    "step": 0,
                    "payload": base64.b64encode(sync_state).decode("ascii"),
                },
            }
        )

        await room.send_checkpoint_status(self)

        # Broadcast updated member list to all room clients
        with self.make_session() as session:
            await room.broadcast_members(session)

        # Notify all clients about the new collaborator
        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_CONFIG_STATUS", {})

    async def _op_leave_script_room(self, room_manager, data: dict) -> None:
        """Handle ``LEAVE_SCRIPT_ROOM`` (see :meth:`_handle_script_room_op`)."""
        room = room_manager.get_room_for_client(self)
        if room:
            room.remove_client(self)
            # Broadcast updated member list to remaining clients
            with self.make_session() as session:
                await room.broadcast_members(session)
            await self.application.ws_send_to_all(
                "NOOP", "GET_SCRIPT_CONFIG_STATUS", {}
            )
            # Phase 4 Step A: before this step, only an editor ever joined the
            # room, and STOP_SCRIPT_EDIT was the only way to stop being one — it
            # already checkpointed and closed an editorless room directly. Now a
            # plain viewer can be the one actually leaving (unlike stopping
            # editing, this removes them from `room.clients` entirely, not just
            # downgrades their role), so this op needs the same checkpoint/close
            # responsibility: nothing else closes the room when the last viewer
            # of an already-editorless room leaves.
            #
            # Same try/except/finally isolation as close_room_if_editorless
            # (ws_session_lifecycle.py): a checkpoint failure must not prevent
            # the close attempt below, and this caller is already removed from
            # `room.clients` with no grace-window fallback scheduled on this
            # path — an unhandled exception here would otherwise leave the room
            # registered as active indefinitely with nobody left in it.
            if not room.has_editors:
                try:
                    if await room_manager.checkpoint_if_dirty(room):
                        await self.application.ws_send_to_all(
                            "NOOP", "GET_SCRIPT_REVISIONS", {}
                        )
                except Exception:
                    get_logger().exception(
                        "Error checkpointing room after a viewer left"
                    )
                finally:
                    try:
                        await room_manager.close_room_if_empty(room)
                    except Exception:
                        get_logger().exception(
                            "Error closing active room after a viewer left "
                            "— room may be left in a stale state"
                        )

    async def _op_yjs_sync(self, room_manager, data: dict) -> None:
        """Handle ``YJS_SYNC`` (see :meth:`_handle_script_room_op`)."""
        room = room_manager.get_room_for_client(self)
        if not room:
            return

        payload = data.get("payload", "")
        step = data.get("step", 1)

        try:
            decoded = base64.b64decode(payload)
        except Exception:
            get_logger().warning(
                f"Invalid base64 in YJS_SYNC message for revision "
                f"{room.revision_id} from {self._who()} "
                f"(payload {len(str(payload))} chars)"
            )
            return

        if step == 1:
            # Client sends its state vector; server responds with diff
            get_logger().trace(
                f"YJS_SYNC step=1 rev={room.revision_id} "
                f"state-vector {len(decoded)}B from {self.request.remote_ip}"
            )
            diff = room.get_update_for(decoded)
            get_logger().trace(
                f"YJS_SYNC step=2 rev={room.revision_id} "
                f"sending diff {len(diff)}B to {self.request.remote_ip}"
            )
            await self.write_message(
                {
                    "OP": "NOOP",
                    "ACTION": "YJS_SYNC",
                    "DATA": {
                        "step": 2,
                        "payload": base64.b64encode(diff).decode("ascii"),
                    },
                }
            )
        elif step == 2:
            # Client sends its diff; server applies it
            if room.clients.get(self) != "editor":
                await self._reject_script_room_op(
                    "COLLAB_ERROR", "error", ERROR_INSUFFICIENT_PERMISSIONS
                )
                return
            if await self._is_live_session_active():
                await self.write_message(
                    {
                        "OP": "NOOP",
                        "ACTION": "COLLAB_ERROR",
                        "DATA": {"error": ERROR_EDIT_BLOCKED_BY_LIVE_SESSION},
                    }
                )
                return
            get_logger().trace(
                f"YJS_SYNC step=2 rev={room.revision_id} "
                f"applying {len(decoded)}B update from {self.request.remote_ip}"
            )
            # Read now, as a logout can land while the update waits to be applied
            author = self.current_user_id
            try:
                follow_up, repaired_pages = await room.apply_update(decoded)
                room.note_unsaved_edit(author)
            except Exception:
                get_logger().exception(
                    f"YJS_SYNC step=2: Failed to apply update for "
                    f"revision {room.revision_id}"
                )
                await self.write_message(
                    {
                        "OP": "NOOP",
                        "ACTION": "COLLAB_ERROR",
                        "DATA": {"error": "Failed to apply document sync update"},
                    }
                )
                return
            await room.broadcast_update(decoded, sender=self)
            if follow_up:
                await room.broadcast_update(follow_up)
            await self._warn_of_repaired_pages(repaired_pages)

    async def _op_yjs_update(self, room_manager, data: dict) -> None:
        """Handle ``YJS_UPDATE`` (see :meth:`_handle_script_room_op`)."""
        room = room_manager.get_room_for_client(self)
        if not room:
            return

        if room.clients.get(self) != "editor":
            await self._reject_script_room_op(
                "COLLAB_ERROR", "error", ERROR_INSUFFICIENT_PERMISSIONS
            )
            return

        payload = data.get("payload", "")
        try:
            decoded = base64.b64decode(payload)
        except Exception:
            get_logger().warning(
                f"Invalid base64 in YJS_UPDATE message for revision "
                f"{room.revision_id} from {self._who()} "
                f"(payload {len(str(payload))} chars)"
            )
            return

        if await self._is_live_session_active():
            await self.write_message(
                {
                    "OP": "NOOP",
                    "ACTION": "COLLAB_ERROR",
                    "DATA": {"error": ERROR_EDIT_BLOCKED_BY_LIVE_SESSION},
                }
            )
            return

        get_logger().trace(
            f"YJS_UPDATE rev={room.revision_id} "
            f"applying {len(decoded)}B update from {self.request.remote_ip}"
        )
        # Read now, as a logout can land while the update waits to be applied
        author = self.current_user_id
        try:
            follow_up, repaired_pages = await room.apply_update(decoded)
            room.note_unsaved_edit(author)
        except Exception:
            get_logger().exception(
                f"YJS_UPDATE: Failed to apply update for revision "
                f"{room.revision_id} from {self._who()}"
            )
            await self.write_message(
                {
                    "OP": "NOOP",
                    "ACTION": "COLLAB_ERROR",
                    "DATA": {"error": "Failed to apply document update"},
                }
            )
            return
        await room.broadcast_update(decoded, sender=self)
        if follow_up:
            # The server-made trailing page goes to everyone, sender included.
            await room.broadcast_update(follow_up)
        await self._warn_of_repaired_pages(repaired_pages)

    async def _op_yjs_awareness(self, room_manager, data: dict) -> None:
        """Handle ``YJS_AWARENESS`` (see :meth:`_handle_script_room_op`)."""
        room = room_manager.get_room_for_client(self)
        if not room:
            return

        payload = data.get("payload", "")
        try:
            decoded = base64.b64decode(payload)
        except Exception:
            get_logger().debug(
                f"Invalid base64 in YJS_AWARENESS message for revision "
                f"{room.revision_id} from {self._who()} "
                f"(payload {len(str(payload))} chars)"
            )
            return

        await room.broadcast_awareness(decoded, sender=self)

    async def _op_save_script_draft(self, room_manager, data: dict) -> None:
        """Handle ``SAVE_SCRIPT_DRAFT`` (see :meth:`_handle_script_room_op`)."""
        # Every rejection path for this op uses SAVE_ERROR, not COLLAB_ERROR
        # (issue #1483) — including _handle_script_room_op's own pre-dispatch
        # collab-mode-disabled check, which special-cases this op the same way.
        # Without that, the client couldn't tell "my save was rejected" apart
        # from an unrelated COLLAB_ERROR arriving while a save it sent is still
        # in flight; collabError() no longer resolves ownSaveInFlight at all.
        if await self._is_live_session_active():
            await self.write_message(
                {
                    "OP": "NOOP",
                    "ACTION": "SAVE_ERROR",
                    "DATA": {"error": ERROR_EDIT_BLOCKED_BY_LIVE_SESSION},
                }
            )
            return
        with self.make_session() as session:
            entry = session.get(Session, self.__getattribute__("internal_id"))
            if not await self._require_editor_write_access(
                session, entry, error_action="SAVE_ERROR"
            ):
                return
        await room_manager.save_room(self)
        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_CONFIG_STATUS", {})
        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_REVISIONS", {})

    async def _op_discard_script_draft(self, room_manager, data: dict) -> None:
        """Handle ``DISCARD_SCRIPT_DRAFT`` (see :meth:`_handle_script_room_op`)."""
        # Not blocked by a live session: discarding is the only recovery path if a
        # live session starts while a draft is open, so it must stay reachable.
        with self.make_session() as session:
            entry = session.get(Session, self.__getattribute__("internal_id"))
            if not await self._require_editor_write_access(session, entry):
                return
        await room_manager.discard_room(self)
        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_CONFIG_STATUS", {})
        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_REVISIONS", {})

    def on_pong(self, data: bytes) -> None:
        self._last_pong = IOLoop.current().time()
        self.update_session()
        get_logger().trace(
            f"Ping response from {self.request.remote_ip} : {data.hex()}"
        )

    def on_ping(self, data: bytes) -> None:
        self._last_ping = IOLoop.current().time()
        self.update_session()
        get_logger().trace(f"Ping from {self.request.remote_ip} : {data.hex()}")

    @gen.coroutine
    def write_message(
        self, message: Union[bytes, str, Dict[str, Any]], binary: bool = False
    ) -> Future[None]:
        try:
            return super().write_message(message, binary)
        except WebSocketClosedError:
            get_logger().error(
                f"Trying to send message to closed websocket "
                f"{self.__getattribute__('internal_id')} at IP address "
                f"{self.request.remote_ip}, closing."
            )
            self.on_close()
            return None
