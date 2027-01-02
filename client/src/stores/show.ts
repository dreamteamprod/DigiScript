import { defineStore } from 'pinia';
import log from 'loglevel';
import { walkChain } from '@/js/chainUtils';
import { makeURL } from '@/js/utils';
import { toast } from '@/js/toast';
import { sendWrite } from '@/js/sendWrite';
import { reloadAfterSave } from '@/js/reloadAfterSave';
import { useScriptStore } from '@/stores/script';
import type { ActiveToast } from 'vue-toast-notification';

let noLeaderToast: ActiveToast | null = null;
import { detectMicConflicts } from '@/js/micConflictUtils';
import type { MicConflict, MicConflictResult } from '@/js/micConflictUtils';
import type {
  Cast,
  Character,
  CharacterGroup,
  Act,
  Scene,
  ActPayload,
  CastPayload,
  CharacterPayload,
  CharacterGroupPayload,
  ScenePayload,
  FirstScenePayload,
  SessionTagPayload,
} from '@/types/api/show';
import type { CueType } from '@/types/api/cues';
import type { ShowSession, Interval, SessionTag } from '@/types/api/session';
import type { ScriptRevision } from '@/types/api/script';
import type { Microphone } from '@/types/api/microphones';
import { useSystemStore } from '@/stores/system';

interface ScriptMode {
  key: string;
  value: number;
}

export const useShowStore = defineStore('show', {
  state: () => ({
    castList: [] as Cast[],
    characterList: [] as Character[],
    characterGroupList: [] as CharacterGroup[],
    actList: [] as Act[],
    sceneList: [] as Scene[],
    cueTypes: [] as CueType[],
    /** Whether the cue types have been fetched at least once (none is still "loaded"). */
    cueTypesLoaded: false,
    sessions: [] as ShowSession[],
    currentSession: null as ShowSession | null,
    /** Numbers the session fetches, as they need not be answered in order. */
    sessionRequest: 0,
    sessionAppliedRequest: 0,
    /** The session the mounted live view loaded its script and timers for. */
    liveViewSessionId: null as number | null,
    currentInterval: null as Interval | null,
    sessionFollowData: {} as Record<string, unknown>,
    microphones: [] as Microphone[],
    // API returns a dict keyed by mic ID (not a flat array)
    micAllocations: {} as Record<string, { scene_id: number; character_id: number }[]>,
    scriptModes: [] as ScriptMode[],
    sessionTags: [] as SessionTag[],
    scriptRevisions: [] as ScriptRevision[],
    currentRevision: null as number | null,
    stageManagerMode: false,
  }),

  persist: {
    pick: ['stageManagerMode'],
  },

  getters: {
    castDict: (state): Record<number, Cast> =>
      Object.fromEntries(state.castList.map((c) => [c.id, c])),
    castById:
      (state): ((id: number | null) => Cast | null) =>
      (id) => {
        const dict: Record<number, Cast> = Object.fromEntries(state.castList.map((c) => [c.id, c]));
        return id == null ? null : (dict[id] ?? null);
      },

    characterDict: (state): Record<number, Character> =>
      Object.fromEntries(state.characterList.map((c) => [c.id, c])),
    characterById:
      (state): ((id: number | null) => Character | null) =>
      (id) => {
        const dict: Record<number, Character> = Object.fromEntries(
          state.characterList.map((c) => [c.id, c])
        );
        return id == null ? null : (dict[id] ?? null);
      },

    actDict: (state): Record<number, Act> =>
      Object.fromEntries(state.actList.map((a) => [a.id, a])),
    actById:
      (state): ((id: number | null) => Act | null) =>
      (id) => {
        const dict: Record<number, Act> = Object.fromEntries(state.actList.map((a) => [a.id, a]));
        return id == null ? null : (dict[id] ?? null);
      },

    sceneDict: (state): Record<number, Scene> =>
      Object.fromEntries(state.sceneList.map((s) => [s.id, s])),
    sceneById:
      (state): ((id: number | null) => Scene | null) =>
      (id) => {
        const dict: Record<number, Scene> = Object.fromEntries(
          state.sceneList.map((s) => [s.id, s])
        );
        return id == null ? null : (dict[id] ?? null);
      },

    cueTypesDict: (state): Record<number, CueType> =>
      Object.fromEntries(state.cueTypes.map((ct) => [ct.id, ct])),
    cueTypeById:
      (state): ((id: number | null) => CueType | null) =>
      (id) => {
        const dict: Record<number, CueType> = Object.fromEntries(
          state.cueTypes.map((ct) => [ct.id, ct])
        );
        return id == null ? null : (dict[id] ?? null);
      },

    microphoneDict: (state): Record<number, Microphone> =>
      Object.fromEntries(state.microphones.map((m) => [m.id, m])),
    microphoneById:
      (state): ((id: number | null) => Microphone | null) =>
      (id) => {
        const dict: Record<number, Microphone> = Object.fromEntries(
          state.microphones.map((m) => [m.id, m])
        );
        return id == null ? null : (dict[id] ?? null);
      },

    sessionTagsDict: (state): Record<number, SessionTag> =>
      Object.fromEntries(state.sessionTags.map((t) => [t.id, t])),
    sessionTagById:
      (state): ((id: number | null) => SessionTag | null) =>
      (id) => {
        const dict: Record<number, SessionTag> = Object.fromEntries(
          state.sessionTags.map((t) => [t.id, t])
        );
        return id == null ? null : (dict[id] ?? null);
      },

    scriptRevisionById:
      (state): ((id: number | null) => ScriptRevision | null) =>
      (id) => {
        return id == null ? null : (state.scriptRevisions.find((r) => r.id === id) ?? null);
      },

    orderedScenes(state): Scene[] {
      const currentShow = useSystemStore().currentShow;
      if (!currentShow?.first_act_id || !state.sceneList.length || !state.actList.length) {
        return [];
      }
      const actById: Record<number, Act> = Object.fromEntries(state.actList.map((a) => [a.id, a]));
      const sceneById: Record<number, Scene> = Object.fromEntries(
        state.sceneList.map((s) => [s.id, s])
      );
      const acts = walkChain(actById[currentShow.first_act_id], (act) =>
        act.next_act == null ? null : actById[act.next_act]
      );
      return acts.flatMap((act) =>
        walkChain(act.first_scene == null ? null : sceneById[act.first_scene], (scene) =>
          scene.next_scene == null ? null : sceneById[scene.next_scene]
        )
      );
    },

    micConflicts(state): MicConflictResult {
      const allocationsObj: Record<string, Record<string, number | null>> = {};
      Object.keys(state.micAllocations).forEach((micId) => {
        const allocs = state.micAllocations[micId];
        const sceneData: Record<string, number | null> = {};
        if (Array.isArray(allocs)) {
          allocs.forEach((alloc) => {
            sceneData[String(alloc.scene_id)] = alloc.character_id;
          });
        }
        allocationsObj[micId] = sceneData;
      });
      return detectMicConflicts(
        allocationsObj,
        state.sceneList,
        state.actList,
        useSystemStore().currentShow,
        state.characterList,
        state.castList
      );
    },

    conflictsByScene(): Record<number, MicConflict[]> {
      return this.micConflicts.conflictsByScene;
    },
    conflictsByMic(): Record<number, MicConflict[]> {
      return this.micConflicts.conflictsByMic;
    },
    micTimelineData(state): {
      scenes: Scene[];
      allocations: Record<string, { scene_id: number; character_id: number }[]>;
      conflicts: MicConflict[];
      microphones: Microphone[];
      characters: Character[];
    } {
      return {
        scenes: this.orderedScenes,
        allocations: state.micAllocations,
        conflicts: this.micConflicts.conflicts,
        microphones: state.microphones,
        characters: state.characterList,
      };
    },
  },

  actions: {
    // Cast
    async getCastList(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/cast'));
      if (response.ok) {
        const data = await response.json();
        this.castList = data.cast;
        return true;
      } else {
        log.error('Unable to get cast list');
        return false;
      }
    },
    async addCastMember(member: CastPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/cast'),
          method: 'POST',
          body: member,
          success: 'Added new cast member!',
          failure: 'Unable to add new cast member',
        },
        () => this.getCastList()
      );
    },
    async updateCastMember(member: CastPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/cast'),
          method: 'PATCH',
          body: member,
          success: 'Updated cast member!',
          failure: 'Unable to edit cast member',
        },
        () => this.getCastList()
      );
    },
    async deleteCastMember(id: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(id) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/cast')}?${params}`,
          method: 'DELETE',
          success: 'Deleted cast member!',
          failure: 'Unable to delete cast member',
        },
        () => this.getCastList()
      );
    },

    // Characters
    async getCharacterList(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/character'));
      if (response.ok) {
        const data = await response.json();
        this.characterList = data.characters;
        return true;
      } else {
        log.error('Unable to get characters list');
        return false;
      }
    },
    async addCharacter(character: CharacterPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/character'),
          method: 'POST',
          body: character,
          success: 'Added new character!',
          failure: 'Unable to add new character',
        },
        () => this.getCharacterList()
      );
    },
    async updateCharacter(character: CharacterPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/character'),
          method: 'PATCH',
          body: character,
          success: 'Updated character!',
          failure: 'Unable to edit character',
        },
        () => this.getCharacterList()
      );
    },
    async deleteCharacter(id: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(id) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/character')}?${params}`,
          method: 'DELETE',
          success: 'Deleted character!',
          failure: 'Unable to delete character',
        },
        () => this.getCharacterList()
      );
    },

    async mergeCharacter(sourceId: number, destinationId: number): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/character/merge'),
          method: 'POST',
          body: { source_id: sourceId, destination_id: destinationId },
          success: 'Merged character!',
          failure: 'Unable to merge characters',
        },
        () => this.getCharacterGroupList()
      );
    },

    // Character Groups
    async getCharacterGroupList(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/character/group'));
      if (response.ok) {
        const data = await response.json();
        this.characterGroupList = data.character_groups;
        return this.getCharacterList();
      } else {
        log.error('Unable to get character groups list');
        return false;
      }
    },
    async addCharacterGroup(group: CharacterGroupPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/character/group'),
          method: 'POST',
          body: group,
          success: 'Added new character group!',
          failure: 'Unable to add new character group',
        },
        () => this.getCharacterGroupList()
      );
    },
    async updateCharacterGroup(group: CharacterGroupPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/character/group'),
          method: 'PATCH',
          body: group,
          success: 'Updated character group!',
          failure: 'Unable to edit character group',
        },
        () => this.getCharacterGroupList()
      );
    },
    async deleteCharacterGroup(id: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(id) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/character/group')}?${params}`,
          method: 'DELETE',
          success: 'Deleted character group!',
          failure: 'Unable to delete character group',
        },
        () => this.getCharacterGroupList()
      );
    },

    // Acts
    /** Resolves to whether the server answered; a failure to reach it still rejects. */
    async getActList(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/act'));
      if (!response.ok) {
        log.error('Unable to get acts list');
        return false;
      }
      const data = await response.json();
      this.actList = data.acts;
      return true;
    },
    async addAct(act: ActPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/act'),
          method: 'POST',
          body: act,
          success: 'Added new act!',
          failure: 'Unable to add new act',
        },
        () => this.getActList()
      );
    },
    async updateAct(act: ActPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/act'),
          method: 'PATCH',
          body: act,
          success: 'Updated act!',
          failure: 'Unable to edit act',
        },
        () => this.getActList()
      );
    },
    async deleteAct(id: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(id) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/act')}?${params}`,
          method: 'DELETE',
          success: 'Deleted act!',
          failure: 'Unable to delete act',
        },
        () => this.getActList()
      );
    },
    async setActFirstScene(act: FirstScenePayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/act/first_scene'),
          method: 'POST',
          body: act,
          success: 'Updated act!',
          failure: 'Unable to edit act',
        },
        () => this.getActList()
      );
    },

    // Scenes
    /** Resolves to whether the server answered; a failure to reach it still rejects. */
    async getSceneList(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/scene'));
      if (!response.ok) {
        log.error('Unable to get scenes list');
        return false;
      }
      const data = await response.json();
      this.sceneList = data.scenes;
      return true;
    },
    async addScene(scene: ScenePayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/scene'),
          method: 'POST',
          body: scene,
          success: 'Added new scene!',
          failure: 'Unable to add new scene',
        },
        () => this.getSceneList(),
        () => this.getActList()
      );
    },
    async updateScene(scene: ScenePayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/scene'),
          method: 'PATCH',
          body: scene,
          success: 'Updated scene!',
          failure: 'Unable to edit scene',
        },
        () => this.getSceneList(),
        () => this.getActList()
      );
    },
    async deleteScene(id: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(id) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/scene')}?${params}`,
          method: 'DELETE',
          success: 'Deleted scene!',
          failure: 'Unable to delete scene',
        },
        () => this.getSceneList(),
        () => this.getActList()
      );
    },

    // Cue Types
    /** Fetch the cue types. Resolves to whether it worked (it never rejects). */
    async getCueTypes(): Promise<boolean> {
      try {
        const response = await fetch(makeURL('/api/v1/show/cues/types'));
        if (!response.ok) {
          log.error('Unable to get cue types');
          return false;
        }
        const data = await response.json();
        if (!Array.isArray(data?.cue_types)) {
          log.error('Unable to get cue types: unexpected response');
          return false;
        }
        const before = this.cueTypes.map((t) => t.id);
        this.cueTypes = data.cue_types;
        this.cueTypesLoaded = true;
        // Deleting a cue type deletes its cues too, and the server only announces the type
        // change, so cues that were loaded for it have to be fetched again.
        const kept = new Set(this.cueTypes.map((t) => t.id));
        if (before.some((id) => !kept.has(id))) {
          const scriptStore = useScriptStore();
          if (scriptStore.cuesLoaded && !(await scriptStore.loadCues())) {
            // The cues still held may include the deleted type's, so do not present them as
            // current.
            scriptStore.cuesLoaded = false;
            toast.error('The cue list could not be refreshed. Reload the page.');
          }
        }
        return true;
      } catch (error) {
        log.error('Unable to get cue types', error);
        return false;
      }
    },
    /**
     * Send a cue type change. Only the request itself decides the result: once the server has
     * accepted it, a failure to refresh the list afterwards is a warning, never a failure, so
     * that a saved change is not reported as unsaved (and then saved twice). `quiet` leaves the
     * toast and the refresh to the caller, for callers that make several changes at once.
     */
    async sendCueTypeChange(
      request: {
        method: 'POST' | 'PATCH' | 'DELETE';
        url: string;
        body?: Partial<CueType>;
        success: string;
        failure: string;
      },
      options: { quiet?: boolean } = {}
    ): Promise<boolean> {
      try {
        const response = await fetch(request.url, {
          method: request.method,
          headers: { 'Content-Type': 'application/json' },
          body: request.body ? JSON.stringify(request.body) : undefined,
        });
        if (!response.ok) {
          log.error(request.failure);
          toast.error(request.failure);
          return false;
        }
      } catch (error) {
        log.error(request.failure, error);
        toast.error(request.failure);
        return false;
      }
      if (!options.quiet) {
        const refreshed = await this.getCueTypes();
        toast.success(request.success);
        if (!refreshed) {
          toast.warning('Saved, but the cue types could not be refreshed. Reload the page.');
        }
      }
      return true;
    },
    /**
     * Add a cue type. Resolves to whether it worked (it never rejects). `quiet` skips the success
     * toast and the refresh, for callers that add several at once, report once and refresh once.
     */
    addCueType(cueType: Partial<CueType>, options: { quiet?: boolean } = {}): Promise<boolean> {
      return this.sendCueTypeChange(
        {
          method: 'POST',
          url: makeURL('/api/v1/show/cues/types'),
          body: cueType,
          success: 'Added new cue type!',
          failure: 'Unable to add new cue type',
        },
        options
      );
    },
    /** Change a cue type. Resolves to whether it worked (it never rejects). */
    updateCueType(cueType: Partial<CueType>): Promise<boolean> {
      return this.sendCueTypeChange({
        method: 'PATCH',
        url: makeURL('/api/v1/show/cues/types'),
        body: cueType,
        success: 'Updated cue type!',
        failure: 'Unable to edit cue type',
      });
    },
    /** Delete a cue type and its cues. Resolves to whether it worked (it never rejects). */
    deleteCueType(id: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(id) });
      return this.sendCueTypeChange({
        method: 'DELETE',
        url: `${makeURL('/api/v1/show/cues/types')}?${params}`,
        success: 'Deleted cue type!',
        failure: 'Unable to delete cue type',
      });
    },
    async getImportableCueTypes(): Promise<unknown> {
      const response = await fetch(makeURL('/api/v1/show/cues/types/import'));
      if (!response.ok) {
        log.error('Unable to fetch importable cue types');
        throw new Error('Failed to fetch importable cue types');
      }
      return response.json();
    },

    // Sessions
    async getShowSessionData(): Promise<boolean> {
      const request = ++this.sessionRequest;
      const response = await fetch(makeURL('/api/v1/show/sessions'));
      // The endpoint's 400 means that no show is loaded, so there are no sessions
      if (response.ok || response.status === 400) {
        const data = response.ok
          ? await response.json()
          : { sessions: [], current_session: null, current_interval: null };
        // What is held came from a later fetch
        if (request < this.sessionAppliedRequest) return true;
        this.sessionAppliedRequest = request;
        this.sessions = data.sessions;
        this.currentSession = data.current_session;
        this.currentInterval = data.current_interval;
        if (this.currentSession?.client_internal_id != null) {
          noLeaderToast?.dismiss();
          noLeaderToast = null;
        }
        return true;
      } else {
        log.error('Unable to get show sessions');
        return false;
      }
    },

    // Microphones
    async getMicrophoneList(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/microphones'));
      if (response.ok) {
        const data = await response.json();
        this.microphones = data.microphones;
        return true;
      } else {
        log.error('Unable to get microphone list');
        return false;
      }
    },
    async addMicrophone(microphone: Partial<Microphone>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/microphones'),
          method: 'POST',
          body: microphone,
          success: 'Added new microphone!',
          failure: 'Unable to add new microphone',
        },
        () => this.getMicrophoneList()
      );
    },
    async updateMicrophone(microphone: Partial<Microphone>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/microphones'),
          method: 'PATCH',
          body: microphone,
          success: 'Updated microphone!',
          failure: 'Unable to edit microphone',
        },
        () => this.getMicrophoneList()
      );
    },
    async deleteMicrophone(id: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(id) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/microphones')}?${params}`,
          method: 'DELETE',
          success: 'Deleted microphone!',
          failure: 'Unable to delete microphone',
        },
        () => this.getMicrophoneList()
      );
    },
    async getMicAllocations(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/microphones/allocations'));
      if (response.ok) {
        const data = await response.json();
        this.micAllocations = data.allocations;
        return true;
      } else {
        log.error('Unable to get microphone allocations');
        return false;
      }
    },
    async updateMicAllocations(allocations: unknown): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/microphones/allocations'),
          method: 'PATCH',
          body: allocations,
          success: 'Updated microphone allocations!',
          failure: 'Unable to edit microphone allocations',
        },
        () => this.getMicAllocations()
      );
    },

    // Script Modes
    async getScriptModes(): Promise<void> {
      const response = await fetch(makeURL('/api/v1/show/script_modes'));
      if (response.ok) {
        const data = await response.json();
        this.scriptModes = data.script_modes ?? [];
      } else {
        log.error('Unable to fetch script modes');
      }
    },

    // Session Tags
    async getSessionTags(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/session/tags'));
      if (response.ok) {
        const data = await response.json();
        this.sessionTags = data.tags;
        return true;
      } else {
        log.error('Unable to get session tags');
        return false;
      }
    },
    async addSessionTag(tag: SessionTagPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/session/tags'),
          method: 'POST',
          body: tag,
          success: 'Added new session tag!',
          failure: 'Unable to add session tag',
        },
        () => this.getSessionTags()
      );
    },
    async updateSessionTag(tag: SessionTagPayload): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/session/tags'),
          method: 'PATCH',
          body: tag,
          success: 'Updated session tag!',
          failure: 'Unable to edit session tag',
        },
        () => this.getSessionTags()
      );
    },
    async deleteSessionTag(id: number): Promise<boolean> {
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/session/tags')}?id=${id}`,
          method: 'DELETE',
          success: 'Deleted session tag!',
          failure: 'Unable to delete session tag',
        },
        () => this.getSessionTags()
      );
    },
    async getImportableSessionTags(): Promise<unknown> {
      const response = await fetch(makeURL('/api/v1/show/session/tags/import'));
      if (!response.ok) {
        log.error('Unable to fetch importable session tags');
        throw new Error('Failed to fetch importable session tags');
      }
      return response.json();
    },
    async updateSessionTags({
      sessionId,
      tagIds,
    }: {
      sessionId: number;
      tagIds: number[];
    }): Promise<void> {
      let response: Response;
      try {
        response = await fetch(makeURL('/api/v1/show/sessions/assign-tags'), {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ session_id: sessionId, tag_ids: tagIds }),
        });
      } catch (error) {
        toast.error('Unable to update session tags');
        throw error;
      }
      if (response.ok) {
        await reloadAfterSave(() => this.getShowSessionData());
        toast.success('Updated session tags!');
      } else {
        const errorData: { message?: string } = await response.json().catch(() => ({}));
        log.error('Unable to update session tags:', errorData);
        toast.error(errorData.message || 'Unable to update session tags');
        throw new Error('Failed to update session tags');
      }
    },

    async getScriptRevisions(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/script/revisions'));
      if (response.ok) {
        const data = await response.json();
        this.scriptRevisions = data.revisions ?? [];
        this.currentRevision = data.current_revision ?? null;
        return true;
      } else {
        log.error('Unable to get script revisions');
        return false;
      }
    },

    async addScriptRevision(payload: {
      description: string;
      parent_revision_id?: number | null;
      set_as_current?: boolean | null;
    }): Promise<boolean> {
      const body: Record<string, unknown> = { description: payload.description };
      if (payload.parent_revision_id != null) body.parent_revision_id = payload.parent_revision_id;
      if (payload.set_as_current != null) body.set_as_current = payload.set_as_current;
      return sendWrite(
        {
          url: makeURL('/api/v1/show/script/revisions'),
          method: 'POST',
          body: body,
          success: 'Added new script revision!',
          failure: 'Unable to add new script revision',
        },
        () => this.getScriptRevisions()
      );
    },

    async deleteScriptRevision(revisionId: number): Promise<boolean> {
      const params = new URLSearchParams({ rev_id: String(revisionId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/script/revisions')}?${params}`,
          method: 'DELETE',
          success: 'Deleted script revision!',
          failure: 'Unable to delete script revision',
        },
        () => this.getScriptRevisions()
      );
    },

    async loadScriptRevision(revisionId: number): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/script/revisions/current'),
          method: 'POST',
          body: { new_rev_id: revisionId },
          success: 'Loaded script revision!',
          failure: 'Unable to load script revision',
        },
        () => this.getScriptRevisions()
      );
    },

    async scriptRevisionChanged(): Promise<void> {
      try {
        await this.getScriptRevisions();
      } catch (error) {
        // The revision has changed whether or not its details could be fetched
        log.error('Unable to get script revisions', error);
      }
      await useScriptStore().reloadRevisionData();
    },

    clearCurrentShow(): void {
      this.castList = [];
      this.characterList = [];
      this.actList = [];
      this.sceneList = [];
      this.sessionTags = [];
      this.scriptRevisions = [];
      this.currentRevision = null;
    },

    // WS-triggered actions
    async electedLeader(): Promise<void> {
      noLeaderToast?.dismiss();
      noLeaderToast = null;
      toast.info('You are now leader of the script - other clients will follow your view');
    },
    async noLeader(): Promise<void> {
      await this.getShowSessionData();
      noLeaderToast?.dismiss();
      noLeaderToast = toast.warning('There is no script leader. Please scroll your own script!', {
        duration: 0,
        dismissible: true,
      });
    },
    scriptScroll(data: Record<string, unknown>): void {
      this.sessionFollowData = data;
    },
  },
});
