"""Generic per-channel numbered event log.

A channel is an opaque name. Every broadcast recorded on a channel gets the next
version number and is kept in a bounded ring buffer so a client that missed an event
can ask for a replay (``EVENTS_REPLAY`` websocket op). The log knows nothing about
what the events mean.

Ordering rule: :meth:`EventLog.record` is synchronous and must be called on the line
directly after ``session.commit()``, before any ``await``. Snapshot (GET) endpoints
must call the position helper *after* their database read, so a snapshot can never
contain a change whose event the client believes it already has.

A channel's version counter never resets within an epoch, even when its buffered
events are cleared or evicted.

Enabling numbered events for another broadcast (nothing in the framework changes):

1. Broadcast: ``event = self.application.event_log.record(channel, action, data,
   scope=..., audience_user=...)`` directly after ``session.commit()``, then
   ``await self.application.ws_send_event(event)`` where the broadcast was. Pass
   ``audience_user`` for per-user (``ws_send_to_user``) channels.
2. Snapshot endpoint: spread ``**self.event_position(channel)`` into the GET response
   (after the DB read; for a per-user channel pass ``audience_user=`` too) and
   ``**self.event_fields(event)`` into mutating responses. If you use a scope, the GET
   must return its value itself: ``event_position`` does not include it.
3. Client store (``client/src/js/eventChannel.ts``): subscribe with
   ``getEventChannel(name).onEvent(cb)`` (the only way replayed events are delivered)
   and ``onStale(cb)`` to reload, call ``adoptSnapshot(data, scope)`` after a
   successful load, and check ``channel.state`` before acting on a possibly incomplete
   snapshot.

Replay authorization comes from the audience stored here, never the channel string.
Only use this for messages carrying data a plain refetch cannot reconstruct; ordinary
"reload" signals stay plain ``ws_send_to_all``.
"""

from __future__ import annotations

import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional, Tuple


#: Maximum number of events retained per channel.
RETENTION = 200


@dataclass(frozen=True)
class Event:
    """A recorded, numbered event.

    :ivar channel: Full channel name (namespaced for per-user channels).
    :ivar epoch: Epoch of the log that produced the event.
    :ivar version: Per-channel monotonic version number.
    :ivar op: Websocket ``OP`` used when broadcasting.
    :ivar action: Websocket ``ACTION`` used when broadcasting.
    :ivar data: Event payload (sent as ``DATA``).
    :ivar scope: Optional opaque string the framework never interprets.
    :ivar audience_user_id: ``None`` for everyone, otherwise the only recipient.
    """

    channel: str
    epoch: str
    version: int
    op: str
    action: str
    data: Dict[str, Any]
    scope: Optional[str] = None
    audience_user_id: Optional[int] = None


class _Channel:
    __slots__ = ("version", "audience_user_id", "events")

    def __init__(self, audience_user_id: Optional[int], retention: int):
        self.version = 0
        self.audience_user_id = audience_user_id
        self.events: Deque[Event] = deque(maxlen=retention)


class EventLog:
    """In-memory numbered event log, owned by the application."""

    def __init__(self, retention: int = RETENTION):
        """
        :param retention: Events kept per channel.
        """
        self.epoch: str = uuid.uuid4().hex
        self._retention = retention
        self._channels: Dict[str, _Channel] = {}

    @staticmethod
    def user_channel(base: str, user_id: int) -> str:
        """Return the namespaced channel name for a per-user channel.

        :param base: Base channel name.
        :param user_id: The only recipient.
        :return: The full channel name.
        """
        return f"{base}@user:{user_id}"

    def record(
        self,
        channel: str,
        action: str,
        data: Dict[str, Any],
        scope: Optional[str] = None,
        audience_user: Optional[int] = None,
        op: str = "NOOP",
    ) -> Event:
        """Append an event to a channel and return it.

        Synchronous so it is atomic under asyncio. The first record fixes the
        channel's audience; recording with a different audience raises.

        :param channel: Base channel name.
        :param action: Websocket ``ACTION``.
        :param data: Payload.
        :param scope: Optional opaque scope string.
        :param audience_user: Restrict the channel to this user id.
        :param op: Websocket ``OP``.
        :return: The recorded event.
        :raises ValueError: If the audience differs from the channel's.
        """
        if audience_user is not None:
            channel = self.user_channel(channel, audience_user)
        state = self._channels.get(channel)
        if state is None:
            state = _Channel(audience_user, self._retention)
            self._channels[channel] = state
        elif state.audience_user_id != audience_user:
            raise ValueError(f"Channel {channel!r} already has a different audience")
        state.version += 1
        event = Event(
            channel=channel,
            epoch=self.epoch,
            version=state.version,
            op=op,
            action=action,
            data=data,
            scope=scope,
            audience_user_id=audience_user,
        )
        state.events.append(event)
        return event

    def audience(self, channel: str) -> Tuple[bool, Optional[int]]:
        """Look up who may read a channel.

        :param channel: Full channel name.
        :return: ``(known, audience_user_id)``.
        """
        state = self._channels.get(channel)
        if state is None:
            return False, None
        return True, state.audience_user_id

    def current(self, channel: str) -> Tuple[str, int]:
        """Return a channel's position.

        :param channel: Full channel name (namespaced for a per-user channel).
        :return: ``(epoch, version)``; version is 0 for an unused channel.
        """
        state = self._channels.get(channel)
        return self.epoch, state.version if state else 0

    def position(
        self, channel: str, audience_user: Optional[int] = None
    ) -> Dict[str, Any]:
        """Return a channel's position for a snapshot response.

        :param channel: Base channel name.
        :param audience_user: User id for a per-user channel.
        :return: ``{"channel", "epoch", "version"}``.
        """
        if audience_user is not None:
            channel = self.user_channel(channel, audience_user)
        epoch, version = self.current(channel)
        return {"channel": channel, "epoch": epoch, "version": version}

    def since(self, channel: str, version: int) -> Optional[List[Event]]:
        """Return the events after a version, in ascending order.

        :param channel: Full channel name.
        :param version: Return events with a higher version than this.
        :return: ``None`` if the channel is unknown or the range has aged out.
        """
        state = self._channels.get(channel)
        if state is None:
            return None
        if version >= state.version:
            return []
        if not state.events or state.events[0].version > version + 1:
            return None
        return [e for e in state.events if e.version > version]

    def clear_user_events(self, user_id: int) -> None:
        """Drop every buffered event for a user's channels, keeping the counters.

        :param user_id: The user whose channels are cleared.
        """
        for state in self._channels.values():
            if state.audience_user_id == user_id:
                state.events.clear()
