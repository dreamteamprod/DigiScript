import { forceLeave, forceReload } from '@/js/forcedLeave';
import log from 'loglevel';
import { debounce } from 'lodash';
import { getActivePinia } from 'pinia';
import { toast } from '@/js/toast';
import { useWebSocketStore } from '@/stores/websocket';
import { useSystemStore } from '@/stores/system';
import { useUserStore } from '@/stores/user';
import { useShowStore } from '@/stores/show';
import router from '@/router';
import { getWebSocketURL } from '@/js/utils';
import {
  getEventChannel,
  setEventChannelSender,
  markEventChannelsStale,
  markEventChannelsConnected,
  markEventChannelsDisconnected,
} from '@/js/eventChannel';
import type { EventsReplayReply } from '@/types/api/events';
import type { WsMessage } from '@/types/api/websocket';

const INITIAL_RECONNECT_DELAY_MS = 1000;
const MAX_RECONNECT_DELAY_MS = 30000;
/** RFC 6455 close code sent by the server when a message exceeds its size limit. */
const WS_CLOSE_MESSAGE_TOO_BIG = 1009;
const STABLE_CONNECTION_MS = 30000;
const SESSION_RETRY_MS = 5000;
const SESSION_RETRY_MAX_MS = 60000;

let ws: WebSocket | null = null;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
// Whether any socket has opened yet: every later open is a reconnect.
let hasConnected = false;
let errorCount = 0;
// Consecutive 1009 closes. Kept apart from errorCount, which a successful authentication resets,
// so a client that keeps tripping the limit still backs off. Cleared once a connection has stayed
// up for STABLE_CONNECTION_MS.
let tooBigCount = 0;
let stableTimer: ReturnType<typeof setTimeout> | null = null;
let sessionRetryTimer: ReturnType<typeof setTimeout> | null = null;
// Numbers the reconnects, so that only the latest one keeps retrying.
let sessionReload = 0;

function getReconnectDelay(): number {
  return Math.min(
    INITIAL_RECONNECT_DELAY_MS * 2 ** Math.max(errorCount, tooBigCount),
    MAX_RECONNECT_DELAY_MS
  );
}

/** Returns false (after logging) if the socket isn't open, so callers can react to a dropped frame. */
function sendObj(data: object): boolean {
  if (ws?.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(data));
    return true;
  }
  log.warn('Attempted to send WS message but socket is not open');
  return false;
}

// Replay requests go out over this socket; sendObj returns false when it is not open.
setEventChannelSender(sendObj);

const settingsChangedToast = debounce(() => toast.info('Settings synced from server'), 1000, {
  leading: true,
  trailing: false,
});

async function handleMessage(msg: WsMessage): Promise<void> {
  const wsStore = useWebSocketStore();
  const systemStore = useSystemStore();
  const userStore = useUserStore();
  switch (msg.OP) {
    case 'SET_UUID': {
      const newUUID = msg.DATA as unknown as string;
      if (wsStore.internalUUID == null) {
        log.debug('New connection, received UUID:', newUUID);
        wsStore.$patch({ internalUUID: newUUID });
      } else {
        log.debug('Reconnecting with existing UUID:', wsStore.internalUUID);
        sendObj({ OP: 'REFRESH_CLIENT', DATA: wsStore.internalUUID });
      }
      wsStore.$patch({ pendingAuthentication: true });
      // Authenticate immediately if we have a token
      const token = userStore.authToken;
      if (token) {
        sendObj({ OP: 'AUTHENTICATE', DATA: { token } });
      }
      break;
    }
    case 'REASSIGN_UUID': {
      // The server moved this tab to a different client id: the one it had
      // belongs to another user (or no longer exists). Store the new id as-is;
      // unlike SET_UUID this must not trigger a REFRESH_CLIENT.
      const assigned = msg.DATA as unknown as string;
      log.info('Server assigned this tab a new client id:', assigned);
      wsStore.$patch({ internalUUID: assigned });
      break;
    }
    case 'WS_AUTH_SUCCESS':
      wsStore.$patch({ authenticated: true, authSucceeded: true, pendingAuthentication: false });
      errorCount = 0;
      log.info('WebSocket authenticated successfully');
      // Announce as new client if applicable
      sendObj({ OP: 'NEW_CLIENT', DATA: {} });
      break;
    case 'WS_AUTH_ERROR':
      wsStore.$patch({ authenticated: false, pendingAuthentication: false });
      log.error('WebSocket authentication error:', msg.DATA);
      toast.error('WebSocket authentication failed. Please log in again.');
      await userStore.logout();
      break;
    case 'WS_TOKEN_REFRESH_SUCCESS':
      log.info('WebSocket token refreshed successfully');
      break;
    case 'SETTINGS_CHANGED':
      await systemStore.updateSettings(
        msg.DATA as Parameters<typeof systemStore.updateSettings>[0]
      );
      settingsChangedToast();
      break;
    case 'START_SHOW':
      if (router.currentRoute.value.path !== '/live') {
        void forceLeave(() => router.push('/live'));
      }
      break;
    case 'STOP_SHOW':
      if (router.currentRoute.value.path !== '/') {
        void forceLeave(() => router.push('/'));
      }
      break;
    case 'RELOAD_CLIENT':
      forceReload();
      break;
    case 'EVENTS_REPLAY': {
      // The reply to a replay request: routed to its channel, never dispatched as an action.
      const reply = msg.DATA as unknown as EventsReplayReply;
      getEventChannel(reply.channel).handleReplay(reply);
      break;
    }
    case 'NOOP':
      break;
    default:
      log.warn(`Unknown OP received from WebSocket: ${msg.OP}`);
  }

  // Record the event's position before its action runs, so a reload the action triggers
  // already knows this event has been received.
  if (msg.EVENT) {
    getEventChannel(msg.EVENT.channel).ingest({
      epoch: msg.EVENT.epoch,
      version: msg.EVENT.version,
      action: msg.ACTION ?? '',
      data: msg.DATA,
      scope: msg.EVENT.scope,
    });
  }

  // Dispatch named Pinia action if ACTION key is present
  if (msg.ACTION) {
    await dispatchAction(msg.ACTION, msg.DATA);
  }
}

// Converts SCREAMING_SNAKE_CASE WS action names to camelCase Pinia action names.
// e.g. GET_CUE_TYPES → getCueTypes, ELECTED_LEADER → electedLeader
function screamingToCamel(s: string): string {
  return s.toLowerCase().replace(/_([a-z])/g, (_, c: string) => c.toUpperCase());
}

async function dispatchAction(action: string, data: Record<string, unknown>): Promise<void> {
  // Actions that can't be auto-routed by naming convention
  if (action === 'TOKEN_REFRESH') {
    await useUserStore().tokenRefreshFromServer((data as { access_token: string }).access_token);
    return;
  }
  if (action === 'SHOW_CHANGED') {
    const userStore = useUserStore();
    if (userStore.currentUser != null) {
      await userStore.getCurrentUser();
      await userStore.getCurrentRbac();
    }
    forceReload();
    return;
  }
  if (action === 'USER_LOGOUT') {
    await useUserStore().logout();
    return;
  }
  if (action === 'WS_SETTINGS_CHANGED') {
    await useSystemStore().settingsChanged();
    settingsChangedToast();
    return;
  }

  // Convention-based dispatch: searches all instantiated Pinia stores for a method whose
  // camelCase name matches the WS action. Adding a store action is sufficient to handle
  // the corresponding WS event — no registration required.
  const camelAction = screamingToCamel(action);
  const pinia = getActivePinia();
  if (pinia) {
    const storeMap = (pinia as unknown as { _s: Map<string, Record<string, unknown>> })._s;
    for (const store of storeMap.values()) {
      if (Object.hasOwn(store, camelAction) && typeof store[camelAction] === 'function') {
        await (store[camelAction] as (d: Record<string, unknown>) => Promise<void>)(data);
        return;
      }
    }
  }

  log.debug(`No handler for WS action: ${action}`);
}

/**
 * A live view loads its script and start time when it is mounted, so reloading the store is not
 * enough if its session has gone. Staying put to protect unsaved work does not apply here, as
 * there is no longer a session to work on.
 */
function leaveStaleLiveView(): void {
  if (router.currentRoute.value.path !== '/live') return;
  const { currentSession, liveViewSessionId } = useShowStore();
  if (currentSession == null) {
    void forceLeave(() => router.push('/'));
  } else if (liveViewSessionId !== null && currentSession.id !== liveViewSessionId) {
    forceReload();
  }
}

/** Retries until the server answers, as nothing else would prompt this client to ask again. */
async function reloadShowSession(reload: number, retryDelay = SESSION_RETRY_MS): Promise<void> {
  let loaded = false;
  // The server refuses a user who must change their password, so wait until they have
  if (!useUserStore().currentUser?.requires_password_change) {
    try {
      loaded = await useShowStore().getShowSessionData();
    } catch (e) {
      log.error('Unable to reload the show session after reconnecting:', e);
    }
  }
  if (reload !== sessionReload) return;
  if (loaded) {
    leaveStaleLiveView();
    return;
  }
  sessionRetryTimer = setTimeout(() => {
    void reloadShowSession(reload, Math.min(retryDelay * 2, SESSION_RETRY_MAX_MS));
  }, retryDelay);
}

function stopSessionReload(): void {
  if (sessionRetryTimer) clearTimeout(sessionRetryTimer);
  sessionRetryTimer = null;
  sessionReload++;
}

/**
 * Fetch again what the server only announces once, so a client which was disconnected at the
 * time has missed: a show session starting or stopping, and saved user settings.
 */
function reloadAfterReconnect(): void {
  const userStore = useUserStore();
  // Never rejects, and retries by itself
  if (userStore.authToken) void userStore.getUserSettings();
  stopSessionReload();
  void reloadShowSession(sessionReload);
}

function connect(): void {
  const wsStore = useWebSocketStore();

  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }

  const wsURL = getWebSocketURL();

  log.debug('Connecting to WebSocket:', wsURL);
  const socket = new WebSocket(wsURL);
  ws = socket;

  ws.onopen = () => {
    // First, and outside the try, so nothing below can leave the channels offline or skip the
    // reloads. Any reconnect, clean close included, may have lost messages. (`markStale` guards
    // each listener, so neither channel call throws.)
    markEventChannelsConnected();
    if (hasConnected) {
      markEventChannelsStale();
      reloadAfterReconnect();
    }
    hasConnected = true;
    try {
      const attempts = Math.max(errorCount, tooBigCount);
      const wasErrored = attempts > 0;
      wsStore.$patch({ isConnected: true });
      if (wasErrored) {
        toast.success(`WebSocket reconnected after ${attempts} attempt${attempts > 1 ? 's' : ''}`);
      }
      log.info('WebSocket connected');
      if (stableTimer) clearTimeout(stableTimer);
      stableTimer = setTimeout(() => {
        stableTimer = null;
        tooBigCount = 0;
      }, STABLE_CONNECTION_MS);
    } catch (e) {
      log.error('Error in WebSocket onopen handler:', e);
    }
  };

  ws.onmessage = (event: MessageEvent) => {
    try {
      const msg: WsMessage = JSON.parse(event.data as string);
      handleMessage(msg).catch((err) => log.error('Error handling WS message:', err));
    } catch (e) {
      log.error('Failed to parse WS message:', e);
    }
  };

  ws.onclose = (event?: CloseEvent) => {
    wsStore.$patch({ isConnected: false, authenticated: false });
    // A late close from a socket already replaced must not take the new one's channels offline.
    if (ws === socket) markEventChannelsDisconnected();
    if (stableTimer) {
      clearTimeout(stableTimer);
      stableTimer = null;
    }
    const tooBig = event?.code === WS_CLOSE_MESSAGE_TOO_BIG;
    if (tooBig) {
      // The server dropped us for sending an over-sized message. Back off (and tell the user)
      // rather than reconnecting at the minimum delay, which would loop if the oversized
      // message is re-sent on every connect.
      tooBigCount++;
      log.error('WebSocket closed by server: message exceeded the maximum size');
    }
    log.info('WebSocket closed, scheduling reconnect');
    // Schedule before notifying so a failing toast can never stop the reconnect.
    scheduleReconnect();
    if (tooBig && tooBigCount === 1) {
      try {
        toast.error('Server closed the connection: message too large');
      } catch (e) {
        log.error('Failed to show WebSocket close toast:', e);
      }
    }
  };

  ws.onerror = () => {
    log.error('WebSocket error');
    errorCount++;
    if (errorCount === 1) {
      toast.error('WebSocket connection lost');
    }
  };
}

function scheduleReconnect(): void {
  if (reconnectTimer) return;
  const delay = getReconnectDelay();
  log.debug(`Reconnecting WebSocket in ${delay}ms`);
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, delay);
}

/** Forget that a socket has opened before (tests), so the next open counts as the first. */
export function resetReconnectStateForTests(): void {
  hasConnected = false;
  stopSessionReload();
}

export function useWebSocket() {
  const wsStore = useWebSocketStore();

  // Register the send function in the store so other stores can call it
  wsStore.registerSend(sendObj);

  return { sendObj, connect };
}
