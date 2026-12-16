import type { EventEnvelope } from '@/types/api/events';

export interface WsMessage {
  OP: string;
  DATA: Record<string, unknown>;
  ACTION?: string;
  /** Present on numbered events: the position of this message in its channel's event log. */
  EVENT?: EventEnvelope;
}
