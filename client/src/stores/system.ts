import { forceLeave } from '@/js/forcedLeave';
import { defineStore } from 'pinia';
import log from 'loglevel';
import { makeURL } from '@/js/utils';
import { toast } from '@/js/toast';
import { sendWrite } from '@/js/sendWrite';
import type { Show } from '@/types/api/show';
import type { SystemSettings } from '@/types/api/settings';
import { useUserStore } from '@/stores/user';
import router from '@/router';

interface ConnectedSession {
  internal_id: string;
  remote_ip: string;
  is_editor: boolean;
  last_ping: string | null;
  last_pong: string | null;
}

interface VersionStatus {
  current_version: string | null;
  latest_version: string | null;
  update_available: boolean;
  release_url: string | null;
  last_checked: string | null;
  check_error: string | null;
}

interface ServerInfo {
  hostname: string;
  ip_address: string;
  port: number;
}

interface RbacRole {
  key: string;
  value: number;
}

type UserRbac = Record<string, [number, number][]> | null;

function getUserRbac(): UserRbac {
  return useUserStore().currentRbac;
}

function getRbacMask(roles: RbacRole[], key: string): number {
  return roles.find((x) => x.key === key)?.value ?? 0;
}

export const useSystemStore = defineStore('system', {
  state: () => ({
    settings: {} as SystemSettings | Record<string, never>,
    availableShows: [] as Show[],
    rawSettings: {} as Record<string, unknown>,
    rbacRoles: [] as RbacRole[],
    settingsCategories: {} as Record<string, unknown>,
    currentShow: null as Show | null,
    connectedSessions: [] as ConnectedSession[],
    versionStatus: null as VersionStatus | null,
    serverInfo: null as ServerInfo | null,
  }),
  getters: {
    isAdminUser(): boolean {
      return useUserStore().currentUser?.is_admin === true;
    },
    isShowEditor(): boolean {
      if (this.isAdminUser) return true;
      if (this.rbacRoles.length === 0) return false;
      const userRbac = getUserRbac();
      if (!userRbac?.shows) return false;
      return (userRbac.shows[0][1] & getRbacMask(this.rbacRoles, 'WRITE')) !== 0;
    },
    isShowReader(): boolean {
      if (this.isAdminUser) return true;
      if (this.rbacRoles.length === 0) return false;
      const userRbac = getUserRbac();
      if (!userRbac?.shows) return false;
      return (userRbac.shows[0][1] & getRbacMask(this.rbacRoles, 'READ')) !== 0;
    },
    isShowExecutor(): boolean {
      if (this.isAdminUser) return true;
      if (this.rbacRoles.length === 0) return false;
      const userRbac = getUserRbac();
      if (!userRbac?.shows) return false;
      return (userRbac.shows[0][1] & getRbacMask(this.rbacRoles, 'EXECUTE')) !== 0;
    },
    /** True when the server is in collaborative script editing mode (see `CollabScriptEditor`). */
    isCollabScriptEditing(): boolean {
      return this.settings.collaborative_script_editing === true;
    },
    isScriptEditor(): boolean {
      if (this.isAdminUser) return true;
      if (this.rbacRoles.length === 0) return false;
      const userRbac = getUserRbac();
      if (!userRbac?.script) return false;
      return (userRbac.script[0][1] & getRbacMask(this.rbacRoles, 'WRITE')) !== 0;
    },
    isScriptReader(): boolean {
      if (this.isAdminUser) return true;
      if (this.rbacRoles.length === 0) return false;
      const userRbac = getUserRbac();
      if (!userRbac?.script) return false;
      return (userRbac.script[0][1] & getRbacMask(this.rbacRoles, 'READ')) !== 0;
    },
    isCueEditor(): boolean {
      if (this.isAdminUser) return true;
      if (this.rbacRoles.length === 0) return false;
      const userRbac = getUserRbac();
      if (!userRbac?.cuetypes) return false;
      const writeMask = getRbacMask(this.rbacRoles, 'WRITE');
      return userRbac.cuetypes.some((x) => (x[1] & writeMask) !== 0);
    },
    isCueReader(): boolean {
      if (this.isAdminUser) return true;
      if (this.rbacRoles.length === 0) return false;
      const userRbac = getUserRbac();
      if (!userRbac?.cuetypes) return false;
      const readMask = getRbacMask(this.rbacRoles, 'READ');
      return userRbac.cuetypes.some((x) => (x[1] & readMask) !== 0);
    },
    isAllowedShowConfig(): boolean {
      return (
        this.isAdminUser ||
        this.isShowEditor ||
        this.isShowReader ||
        this.isShowExecutor ||
        this.isScriptReader ||
        this.isScriptEditor ||
        this.isCueReader ||
        this.isCueEditor
      );
    },
    hasShowAccess(): boolean {
      if (!this.currentShow) return false;
      if (this.isAdminUser) return true;
      const userRbac = getUserRbac();
      if (!userRbac) return false;

      const writeMask = getRbacMask(this.rbacRoles, 'WRITE');
      const readMask = getRbacMask(this.rbacRoles, 'READ');
      const execMask = getRbacMask(this.rbacRoles, 'EXECUTE');

      const showAllowed =
        userRbac.shows?.[0] && (userRbac.shows[0][1] & (writeMask | execMask | readMask)) !== 0;
      const scriptAllowed =
        userRbac.script?.[0] && (userRbac.script[0][1] & (writeMask | readMask)) !== 0;
      const cueTypesAllowed =
        userRbac.cuetypes && userRbac.cuetypes.some((x) => (x[1] & (writeMask | readMask)) !== 0);

      return !!(showAllowed || scriptAllowed || cueTypesAllowed);
    },
  },
  actions: {
    // WS-triggered. Handled here as this store always exists, and whoever made the edits
    // may have left the script editor
    async draftEditsLost(data: { error: string }): Promise<void> {
      toast.error(data.error, { duration: 0, dismissible: true });
    },

    async getAvailableShows(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/shows'));
      if (response.ok) {
        const data = await response.json();
        this.availableShows = data.shows;
        return true;
      }
      log.error('Unable to get available shows');
      return false;
    },
    async getRawSettings() {
      const response = await fetch(makeURL('/api/v1/settings/raw'));
      if (response.ok) {
        this.rawSettings = await response.json();
      } else {
        log.error('Unable to get raw settings');
      }
    },
    async getSettings(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/settings'));
      if (response.ok) {
        const data = await response.json();
        await this.updateSettings(data);
        return true;
      } else {
        log.error('Unable to fetch settings');
        return response.status < 500;
      }
    },
    async updateSettings(payload: SystemSettings) {
      this.settings = payload;
      await this.settingsChanged();
    },
    async settingsChanged() {
      await this.getRawSettings();

      if (this.settings.current_show) {
        const currShowId = this.settings.current_show;
        if (!this.currentShow || this.currentShow.id !== currShowId) {
          const response = await fetch(makeURL('/api/v1/show'));
          if (response.ok) {
            this.currentShow = await response.json();
          } else {
            log.error('Unable to fetch current show');
          }
        }
      } else {
        this.currentShow = null;
        const currentPath = router.currentRoute.value.path;
        if (currentPath.startsWith('/show-config') || currentPath.startsWith('/live')) {
          void forceLeave(() => router.push('/'));
        }
      }
    },
    /** Resolves to whether the server answered; a failure to reach it still rejects. */
    async getShowDetails(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show'));
      if (!response.ok) {
        log.error('Unable to get show details');
        return false;
      }
      this.currentShow = await response.json();
      return true;
    },
    async updateShow(showDetails: Partial<Show>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show'),
          method: 'PATCH',
          body: showDetails,
          success: 'Updated show!',
          failure: 'Unable to edit show',
        },
        () => this.getShowDetails()
      );
    },
    async getRbacRoles(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/rbac/roles'));
      if (response.ok) {
        const data = await response.json();
        this.rbacRoles = data.roles;
        return true;
      } else {
        log.error('Unable to fetch RBAC roles');
        return response.status < 500;
      }
    },
    async getSettingsCategories() {
      const response = await fetch(makeURL('/api/v1/settings/categories'));
      if (response.ok) {
        const data = await response.json();
        this.settingsCategories = data.categories;
      } else {
        log.error('Unable to fetch settings categories');
      }
    },
    async getConnectedSessions() {
      const response = await fetch(makeURL('/api/v1/ws/sessions'));
      if (response.ok) {
        const data = await response.json();
        this.connectedSessions = data.sessions ?? [];
      } else {
        log.error('Unable to fetch connected sessions');
      }
    },
    async getVersionStatus() {
      const response = await fetch(makeURL('/api/v1/version/status'));
      if (response.ok) {
        this.versionStatus = await response.json();
      } else {
        log.error('Unable to fetch version status');
      }
    },
    async getServerInfo() {
      const response = await fetch(makeURL('/api/v1/system/info'));
      if (response.ok) {
        this.serverInfo = await response.json();
      } else {
        log.error('Unable to fetch server info');
      }
    },
    async checkForUpdates() {
      const response = await fetch(makeURL('/api/v1/version/check'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      });
      if (response.ok) {
        this.versionStatus = await response.json();
      } else {
        log.error('Unable to check for updates');
        // The caller reports this, and must not go on to read an older result
        throw new Error(`Unable to check for updates (${response.status})`);
      }
    },
  },
});
