import { defineStore } from 'pinia';
import { toRaw } from 'vue';
import log from 'loglevel';
import { isEmpty } from 'lodash';
import { makeURL } from '@/js/utils';
import { toast } from '@/js/toast';
import { reloadAfterSave } from '@/js/reloadAfterSave';
import { errorMessage, sendWrite } from '@/js/sendWrite';
import { useWebSocketStore } from '@/stores/websocket';
import { useSystemStore } from '@/stores/system';
import router from '@/router';
import type {
  User,
  UserSettings,
  CueColourOverride,
  StageDirectionStyleOverride,
  StageDirectionStyleOverrideCreate,
  StageDirectionStyleOverrideUpdate,
} from '@/types/api/user';

const TOKEN_KEY = 'digiscript_auth_token';
const REFRESH_INTERVAL_MS = 1000 * 60 * 30;
const REFRESH_RETRY_MS = 1000 * 60;
const SETTINGS_RETRY_MS = 1000 * 5;
const SETTINGS_RETRY_MAX_MS = 1000 * 60;

/**
 * Only `unauthorised` means the session is over. A `failed` refresh says nothing about the
 * token, and carries either the server's response or whatever the attempt threw.
 */
export type RefreshResult =
  | { status: 'refreshed' }
  | { status: 'unauthorised' }
  | { status: 'failed'; response: Response }
  | { status: 'failed'; error: unknown };

function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

/** The refresh in flight, so that callers holding the same token share one request. */
let pendingRefresh: { token: string; promise: Promise<RefreshResult> } | null = null;

export const useUserStore = defineStore('user', {
  state: () => ({
    authToken: getToken(),
    currentUser: null as User | null,
    currentRbac: null as Record<string, [number, number][]> | null,
    users: [] as User[],
    tokenRefreshTimer: null as number | null,
    /** Changes at each login and logout, unlike the token, which each refresh replaces. */
    sessionNumber: 0,
    userSettings: {} as Partial<UserSettings>,
    settingsRetryTimer: null as number | null,
    settingsRetryDelay: SETTINGS_RETRY_MS,
    /** Numbers the settings fetches, as they need not be answered in order. */
    settingsRequest: 0,
    settingsFailedRequest: 0,
    settingsAppliedRequest: 0,
    stageDirectionStyleOverrides: [] as StageDirectionStyleOverride[],
    cueColourOverrides: [] as CueColourOverride[],
  }),
  getters: {
    isAuthenticated: (state): boolean => state.authToken !== null,
    userSettingsLoaded: (state): boolean => !isEmpty(state.userSettings),
    /**
     * The cue colour override which applies to each cue type. Older data can hold several
     * for one type, in which case the newest wins and the others are not shown.
     */
    effectiveCueColourOverrides: (state): CueColourOverride[] => {
      const newest = new Map<number, CueColourOverride>();
      for (const override of state.cueColourOverrides) {
        if (override.id > (newest.get(override.settings.id)?.id ?? 0)) {
          newest.set(override.settings.id, override);
        }
      }
      return [...newest.values()];
    },
  },
  actions: {
    _setToken(t: string): void {
      localStorage.setItem(TOKEN_KEY, t);
      this.authToken = t;
    },
    _clearToken(): void {
      localStorage.removeItem(TOKEN_KEY);
      this.authToken = null;
      this.sessionNumber += 1;
      this._stopSettingsRetry();
    },
    async login(username: string, password: string): Promise<boolean> {
      const wsStore = useWebSocketStore();

      let response: Response;
      try {
        response = await fetch(makeURL('/api/v1/auth/login'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            username,
            password,
            session_id: wsStore.internalUUID,
          }),
        });
      } catch (error) {
        log.error('Unable to log in:', error);
        toast.error('Unable to log in! The server could not be reached.');
        return false;
      }

      if (response.ok) {
        const data = await response.json();
        this.sessionNumber += 1;
        if (data.access_token) this._setToken(data.access_token);

        try {
          const answered = [await useSystemStore().getRbacRoles()];
          await useSystemStore().getRawSettings();
          answered.push(await this.getCurrentUser(), await this.getCurrentRbac());
          if (answered.includes(false)) throw new Error('The server failed to answer');
          await this.getUserSettings();
          this.setupTokenRefresh();
        } catch (e) {
          log.error('Error loading user data after login:', e);
          this._clearToken();
          this.currentUser = null;
          this.currentRbac = null;
          toast.error('Login failed — unable to load user data. Please try again.');
          return false;
        }

        // Trigger WS authentication if the connection is waiting
        wsStore.triggerAuthentication();

        toast.success('Successfully logged in!');
        return true;
      }

      log.error('Unable to log in');
      // A proxy can answer with a page rather than JSON
      const reason = await errorMessage(response, 'The server returned an error');
      toast.error(`Unable to log in! ${reason}.`);
      return false;
    },

    async logout(): Promise<void> {
      // A refused request and a refused socket can each end the same session
      if (!this.authToken && !this.currentUser) {
        // WS_AUTH_ERROR clears this just before calling here, and the next login needs it
        useWebSocketStore().$patch({ pendingAuthentication: true });
        return;
      }
      this._stopTokenRefresh();

      const token = this.authToken;
      this._clearToken();
      this.currentUser = null;
      this.currentRbac = null;
      this.userSettings = {};
      this.stageDirectionStyleOverrides = [];
      this.cueColourOverrides = [];
      void useSystemStore().getRawSettings(); // drop admin-only values from the cache

      // Mark the open WebSocket as waiting for authentication (as the legacy
      // client's CLEAR_WS_AUTHENTICATION does), so the next in-app login
      // re-authenticates it and the server can settle who owns this tab's client
      // id (a different user is moved to a fresh id).
      useWebSocketStore().$patch({
        authenticated: false,
        authSucceeded: false,
        pendingAuthentication: true,
      });

      // Leave the page now, not after the server replies: the UI already shows signed
      // out, so a late redirect would undo wherever the user clicked next (e.g. Login).
      if (router.currentRoute.value.path !== '/') {
        router.push('/');
      }

      if (token) {
        try {
          const response = await fetch(makeURL('/api/v1/auth/logout'), {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              Authorization: `Bearer ${token}`, // use captured value since store is already cleared
            },
            body: JSON.stringify({ session_id: useWebSocketStore().internalUUID }),
          });
          if (!response.ok) {
            log.error('Logout response was not OK, but local state was cleared');
          }
        } catch (error) {
          log.error('Error during logout API call:', error);
        }
      }

      toast.success('Successfully logged out!');
    },

    async refreshToken(): Promise<RefreshResult> {
      const token = this.authToken;
      if (!token) return { status: 'unauthorised' };
      if (pendingRefresh?.token === token) return pendingRefresh.promise;

      const refresh = { token, promise: this._requestRefresh(token) };
      pendingRefresh = refresh;
      try {
        return await refresh.promise;
      } finally {
        if (pendingRefresh === refresh) pendingRefresh = null;
      }
    },

    async _requestRefresh(token: string): Promise<RefreshResult> {
      const session = this.sessionNumber;
      // The answer can arrive after the token it was asked about has gone. It must then
      // neither replace the current token nor end the current session.
      const superseded = (): RefreshResult | null => {
        // Logged out or in again: whoever asked must not carry on under the new session
        if (this.sessionNumber !== session) return { status: 'unauthorised' };
        // The server pushed a newer token for this session
        if (this.authToken !== token) return { status: 'refreshed' };
        return null;
      };

      try {
        const response = await fetch(makeURL('/api/v1/auth/refresh-token'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
          body: JSON.stringify({}),
        });
        const data = response.ok ? await response.json() : null;
        const outdated = superseded();
        if (outdated) return outdated;

        if (response.ok) {
          this._setToken(data.access_token);
          useWebSocketStore().refreshWsToken();
          log.debug('Token refreshed successfully');
          return { status: 'refreshed' };
        }
        log.error(`Failed to refresh token (${response.status})`);
        if (response.status === 401) return { status: 'unauthorised' };
        return { status: 'failed', response };
      } catch (error) {
        log.error('Error during token refresh:', error);
        return superseded() ?? { status: 'failed', error };
      }
    },

    async tokenRefreshFromServer(newToken: string): Promise<void> {
      log.info('Received token refresh from server');
      if (newToken) {
        this._setToken(newToken);
        useWebSocketStore().refreshWsToken();
        log.info('Auth token updated from server');
      }
    },

    async getCurrentUser(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/auth'));
      if (response.ok) {
        const user = await response.json();
        this.currentUser = isEmpty(user) ? null : user;
        return true;
      } else {
        log.error('Unable to get current user');
        return response.status < 500;
      }
    },

    async getCurrentRbac(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/rbac/user/roles'));
      if (response.ok) {
        const data = await response.json();
        this.currentRbac = data.roles;
        return true;
      } else {
        log.error("Unable to get current user's RBAC roles");
        return response.status < 500;
      }
    },

    async getUsers(): Promise<boolean> {
      if (!this.currentUser?.is_admin) return true;
      const response = await fetch(makeURL('/api/v2/users'));
      if (response.ok) {
        const data = await response.json();
        this.users = data.users;
        return true;
      } else {
        log.error('Unable to get users');
        return false;
      }
    },

    async createUser(user: Record<string, unknown>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v2/users'),
          method: 'POST',
          body: user,
          success: 'User created!',
          failure: 'Unable to create user',
        },
        () => this.getUsers()
      );
    },

    async deleteUser(userId: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(userId) });
      return sendWrite(
        {
          url: makeURL(`/api/v2/users?${params}`),
          method: 'DELETE',
          success: 'User deleted!',
          failure: 'Unable to delete user',
        },
        () => this.getUsers()
      );
    },

    async changePassword(newPassword: string, oldPassword?: string): Promise<boolean> {
      const body: Record<string, string> = { new_password: newPassword };
      if (oldPassword) body.old_password = oldPassword;
      const session = this.sessionNumber;
      let response: Response;
      try {
        response = await fetch(makeURL('/api/v1/auth/change-password'), {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
      } catch (error) {
        log.error('Unable to change password:', error);
        toast.error('Failed to change password');
        return false;
      }
      if (!response.ok) {
        toast.error(await errorMessage(response, 'Failed to change password'));
        return false;
      }
      const data = await response.json();
      // Signed out or in again since: the new token belongs to a session which has ended
      if (this.sessionNumber !== session) {
        toast.success('Password changed successfully!');
        return true;
      }
      if (data.access_token) this._setToken(data.access_token);
      // The router sends a user who still has this flag back to the password form, so clear
      // it here in case the reload below fails
      if (this.currentUser) this.currentUser.requires_password_change = false;
      try {
        await this.getCurrentUser();
      } catch (error) {
        log.error('Unable to reload the current user:', error);
      }
      toast.success('Password changed successfully!');
      return true;
    },

    /**
     * Never rejects. While the user stays signed in, a failed fetch is retried in the
     * background until one succeeds.
     */
    async getUserSettings(): Promise<boolean> {
      const session = this.sessionNumber;
      const request = ++this.settingsRequest;
      try {
        const response = await fetch(makeURL('/api/v1/user/settings'));
        if (response.ok) {
          const settings = await response.json();
          // These belong to whoever was signed in when they were asked for
          if (this.sessionNumber !== session) return false;
          // What is held came from a later fetch
          if (request < this.settingsAppliedRequest) return true;
          this.settingsAppliedRequest = request;
          this.userSettings = settings;
          // A later fetch which failed still needs retrying, as these may be older
          if (request > this.settingsFailedRequest) this._stopSettingsRetry();
          return true;
        }
        log.error(`Unable to fetch user settings (${response.status})`);
      } catch (error) {
        log.error('Unable to fetch user settings:', error);
      }
      if (this.sessionNumber === session) {
        this.settingsFailedRequest = Math.max(this.settingsFailedRequest, request);
        this._scheduleSettingsRetry();
      }
      return false;
    },

    _scheduleSettingsRetry(): void {
      if (!this.authToken || this.settingsRetryTimer !== null) return;
      this.settingsRetryTimer = window.setTimeout(() => {
        this.settingsRetryTimer = null;
        void this.getUserSettings();
      }, this.settingsRetryDelay);
      this.settingsRetryDelay = Math.min(this.settingsRetryDelay * 2, SETTINGS_RETRY_MAX_MS);
    },

    _stopSettingsRetry(): void {
      if (this.settingsRetryTimer !== null) window.clearTimeout(this.settingsRetryTimer);
      this.settingsRetryTimer = null;
      this.settingsRetryDelay = SETTINGS_RETRY_MS;
    },

    async updateDefaultStageDirectionStyle(
      colours: Partial<
        Pick<UserSettings, 'default_sd_background_colour' | 'default_sd_text_colour'>
      >
    ): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/user/settings'), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(colours),
      });
      if (response.ok) return true;
      toast.error(await errorMessage(response, 'Unable to update default stage direction style'));
      return false;
    },

    /** Resolves to false if the size could not be saved. */
    async updateTablePageSize(tableKey: string, value: number): Promise<boolean> {
      const failure = "Couldn't remember your page size";
      // Never rejects, as the table has already changed size and nothing awaits this
      try {
        const response = await fetch(makeURL('/api/v1/user/settings'), {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          // Only the changed table: the server merges it, and our copy may be out of date
          body: JSON.stringify({ table_page_sizes: { [tableKey]: value } }),
        });
        if (response.ok) return true;
        await errorMessage(response, failure); // for its logging
      } catch (error) {
        log.error(`${failure}:`, error);
      }
      toast.warning(failure);
      return false;
    },

    /**
     * Keep the token fresh. Pass the result of a refresh which has just been attempted, so
     * that one which failed because the server was unreachable or returned a 5xx is retried
     * soon rather than a whole interval later.
     */
    setupTokenRefresh(lastResult?: RefreshResult): void {
      this._stopTokenRefresh();
      if (this.authToken) this._scheduleTokenRefresh(lastResult);
    },

    _scheduleTokenRefresh(lastResult?: RefreshResult): void {
      // Only an unreachable or failing server is likely to have recovered a minute later. A
      // refusal, such as while a password change is required, will just be repeated.
      const transient =
        lastResult?.status === 'failed' &&
        ('error' in lastResult || lastResult.response.status >= 500);
      const delay = transient ? REFRESH_RETRY_MS : REFRESH_INTERVAL_MS;
      const timer = window.setTimeout(async () => {
        const result = await this.refreshToken();
        // A logout or a new timer while the refresh was in flight replaces this one
        // toRaw, as the handle is not a plain number everywhere and state would proxy it
        if (toRaw(this.tokenRefreshTimer) !== timer) return;
        if (result.status === 'unauthorised') this.tokenRefreshTimer = null;
        else this._scheduleTokenRefresh(result);
      }, delay);
      this.tokenRefreshTimer = timer;
    },

    _stopTokenRefresh(): void {
      if (this.tokenRefreshTimer !== null) window.clearTimeout(this.tokenRefreshTimer);
      this.tokenRefreshTimer = null;
    },

    async generateApiToken(): Promise<Record<string, unknown> | null> {
      const response = await fetch(makeURL('/api/v2/users/token'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      if (response.ok) {
        toast.success('API token generated successfully!');
        return response.json();
      }
      const body = await response.json();
      toast.error(`Unable to generate API token: ${body.message || 'Unknown error'}`);
      return null;
    },

    async revokeApiToken(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v2/users/token'), {
        method: 'DELETE',
      });
      if (response.ok) {
        toast.success('API token revoked successfully!');
        return true;
      }
      const body = await response.json();
      toast.error(`Unable to revoke API token: ${body.message || 'Unknown error'}`);
      return false;
    },

    async getApiToken(): Promise<Record<string, unknown> | null> {
      const response = await fetch(makeURL('/api/v2/users/token'));
      if (response.ok) return response.json();
      toast.error('Unable to get API token!');
      return null;
    },

    async editUser(user: { id: number; [key: string]: unknown }): Promise<boolean> {
      const params = new URLSearchParams({ id: String(user.id) });
      return sendWrite(
        {
          url: makeURL(`/api/v2/users?${params}`),
          method: 'PATCH',
          body: user,
          success: 'User updated!',
          failure: 'Unable to update user',
        },
        () => this.getUsers()
      );
    },

    async getStageDirectionStyleOverrides(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/user/settings/stage_direction_overrides'));
      if (response.ok) {
        const data = await response.json();
        this.stageDirectionStyleOverrides = data.overrides;
        return true;
      }
      log.error('Unable to load stage direction style overrides');
      return false;
    },

    async addStageDirectionStyleOverride(
      style: StageDirectionStyleOverrideCreate
    ): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/user/settings/stage_direction_overrides'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(style),
      });
      if (response.ok) {
        await reloadAfterSave(() => this.getStageDirectionStyleOverrides());
        toast.success('Added new stage direction style override!');
        return true;
      } else {
        toast.error(
          await errorMessage(response, 'Unable to add new stage direction style override')
        );
        return false;
      }
    },

    async updateStageDirectionStyleOverride(
      style: StageDirectionStyleOverrideUpdate
    ): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/user/settings/stage_direction_overrides'), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(style),
      });
      if (response.ok) {
        await reloadAfterSave(() => this.getStageDirectionStyleOverrides());
        toast.success('Updated stage direction style override!');
        return true;
      } else {
        toast.error(await errorMessage(response, 'Unable to edit stage direction style override'));
        return false;
      }
    },

    async deleteStageDirectionStyleOverride(styleId: number): Promise<void> {
      const response = await fetch(
        makeURL(`/api/v1/user/settings/stage_direction_overrides?id=${styleId}`),
        { method: 'DELETE', headers: { 'Content-Type': 'application/json' } }
      );
      if (response.ok) {
        await reloadAfterSave(() => this.getStageDirectionStyleOverrides());
        toast.success('Deleted stage direction style override!');
      } else {
        toast.error(
          await errorMessage(response, 'Unable to delete stage direction style override')
        );
      }
    },

    async getCueColourOverrides(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/user/settings/cue_colour_overrides'));
      if (response.ok) {
        const data = await response.json();
        this.cueColourOverrides = data.overrides;
        return true;
      }
      log.error('Unable to load cue colour overrides');
      return false;
    },

    /** Resolves to false if the override could not be saved and is worth trying again. */
    async addCueColourOverride(override: Record<string, unknown>): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/user/settings/cue_colour_overrides'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(override),
      });
      if (response.ok) {
        await reloadAfterSave(() => this.getCueColourOverrides());
        toast.success('Added new cue colour override!');
        return true;
      }
      if (response.status === 409) {
        // Our list is out of date, so reload it to show the override which already exists
        toast.error(await errorMessage(response, 'Unable to add new cue colour override'));
        // Nothing was saved, so a failed reload is only worth logging
        try {
          await this.getCueColourOverrides();
        } catch (error) {
          log.error('Unable to reload cue colour overrides:', error);
        }
        return true;
      }
      toast.error(await errorMessage(response, 'Unable to add new cue colour override'));
      return false;
    },

    async updateCueColourOverride(override: Record<string, unknown>): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/user/settings/cue_colour_overrides'), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(override),
      });
      if (response.ok) {
        await reloadAfterSave(() => this.getCueColourOverrides());
        toast.success('Updated cue colour override!');
        return true;
      } else {
        toast.error(await errorMessage(response, 'Unable to edit cue colour override'));
        return false;
      }
    },

    async deleteCueColourOverride(overrideId: number): Promise<void> {
      const response = await fetch(
        makeURL(`/api/v1/user/settings/cue_colour_overrides?id=${overrideId}`),
        { method: 'DELETE', headers: { 'Content-Type': 'application/json' } }
      );
      if (response.ok) {
        await reloadAfterSave(() => this.getCueColourOverrides());
        toast.success('Deleted cue colour override!');
      } else {
        toast.error(await errorMessage(response, 'Unable to delete cue colour override'));
      }
    },
  },
});
