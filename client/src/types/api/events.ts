/** Position in a numbered event log, as stamped onto snapshot and mutating HTTP responses. */
export interface EventPosition {
  channel: string;
  epoch: string;
  version: number;
}

/** The `EVENT` key on a live WS message: the event's position plus its optional opaque scope. */
export interface EventEnvelope extends EventPosition {
  scope?: string | null;
}

/** One event as the client sees it, however it arrived (live, HTTP response or replay). */
export interface ChannelEvent {
  epoch: string;
  version: number;
  action: string;
  data: Record<string, unknown>;
  scope?: string | null;
}

/** One entry of an `EVENTS_REPLAY` reply. */
export interface ReplayedEvent {
  version: number;
  action: string;
  data: Record<string, unknown>;
  scope?: string | null;
}

/** The `DATA` of an `EVENTS_REPLAY` reply. */
export interface EventsReplayReply {
  channel: string;
  epoch: string;
  version: number;
  request_id: string;
  reset: boolean;
  events: ReplayedEvent[];
}

/** The part of a position a channel needs to adopt a snapshot. */
export type SnapshotPosition = Pick<EventPosition, 'epoch' | 'version'>;

/** A replay request. */
export interface EventsReplayRequest {
  OP: 'EVENTS_REPLAY';
  DATA: { channel: string; epoch: string; since: number; request_id: string };
}

/** The send function for a replay request. Returns false when the socket is not open. */
export type EventSender = (message: EventsReplayRequest) => boolean;
