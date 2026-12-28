import { defineStore } from 'pinia';
import log from 'loglevel';
import { makeURL } from '@/js/utils';
import { toast } from '@/js/toast';
import { errorMessage, sendWrite } from '@/js/sendWrite';
import { useScriptConfigStore } from '@/stores/scriptConfig';
import { useWebSocketStore } from '@/stores/websocket';
import { saveFailureFallback } from '@/js/scriptSaveFailure';
import type {
  ScriptLine,
  StageDirectionStyle,
  StageDirectionStylePayload,
  CompiledScript,
  ScriptCut,
} from '@/types/api/script';
import type {
  Cue,
  CueGroup,
  CueReplacements,
  LinePosition,
  CueChangeResponse,
  CuesResponse,
} from '@/types/api/cues';
import type { ChannelEvent, EventPosition } from '@/types/api/events';
import { getEventChannel } from '@/js/eventChannel';

/**
 * Read `{ old_id: new_id }` pairs from a server payload. Anything malformed is dropped, and
 * logged, since a dropped pair means a forked record will look deleted.
 */
function readIdMap(raw: unknown): Record<number, number> {
  const result: Record<number, number> = {};
  if (raw == null) return result;
  if (typeof raw !== 'object' || Array.isArray(raw)) {
    log.warn('Ignoring malformed cue replacements', raw);
    return result;
  }
  for (const [key, value] of Object.entries(raw)) {
    const oldId = Number(key);
    if (Number.isInteger(oldId) && Number.isInteger(value)) {
      result[oldId] = value as number;
    } else {
      log.warn('Ignoring malformed cue replacement', key, value);
    }
  }
  return result;
}

/** Follow `id` through `map` to the last record that replaced it (itself if none did). */
function followIdMap(map: Record<number, number>, id: number): number {
  const seen = new Set<number>();
  let current = id;
  while (Object.hasOwn(map, current) && !seen.has(current)) {
    seen.add(current);
    current = map[current];
  }
  return current;
}

export type SavePageResult = { ok: true } | { ok: false; status: number; message: string };

async function savePageResult(response: Response): Promise<SavePageResult> {
  if (response.ok) return { ok: true };
  const { status } = response;
  return { ok: false, status, message: await errorMessage(response, saveFailureFallback(status)) };
}

/** Name of the numbered-event channel the cue endpoints and `LOAD_CUES` messages belong to. */
const CUES_CHANNEL = 'cues';

// One subscription to the cue channel, owned by whichever store instance used it last. The
// channel is a module-level singleton, so a store must not leave a listener behind when a
// different Pinia (a test, say) takes over.
let cueSubscription: { owner: unknown; off: () => void } | null = null;

/** Order in which `loadCues` requests were issued, and that of the snapshot shown. */
let cueLoadsIssued = 0;
let cueLoadApplied = 0;

// Outlives the editor which started the save. Not state: nothing renders from it.
let pendingCutSave: { promise: Promise<unknown> } | null = null;

// Numbers the cuts requests, so that a slow one cannot overwrite the result of a later one
let cutsRequest = 0;
let appliedCutsRequest = 0;

export const useScriptStore = defineStore('script', {
  state: () => ({
    script: {} as Record<string, ScriptLine[]>,
    // Pages whose lines were loaded despite a broken line order
    incompletePages: [] as number[],
    // Pages the server refused to load because their line order is broken
    damagedPages: [] as number[],
    // Pages asked for, but not held because the load failed (damaged pages among them)
    failedPages: [] as number[],
    stageDirectionStyles: [] as StageDirectionStyle[],
    compiledScripts: [] as CompiledScript[],
    cuts: [] as ScriptCut[],
    maxPage: 1,
    cues: {} as Record<string, Cue[]>,
    cueGroups: [] as CueGroup[],
    linePositions: {} as Record<string, LinePosition>,
    /** Whether `loadCues` has succeeded at least once (an empty result is still "loaded"). */
    cuesLoaded: false,
    /**
     * Cues and groups that were forked when a revision-shared record was first edited, as
     * old id -> id of the record that now stands in for it. Recorded from the PATCH response
     * and the `LOAD_CUES` message, ahead of the reload that drops the old id.
     *
     * Entries can go stale: SQLite may reuse an id once its row is deleted, so an old entry
     * could point at an unrelated record that took the id. Followers also check the target is
     * on their line, and the maps are cleared whenever the cue editor opens or the current
     * revision changes (`clearCueReplacements`), which bounds how long an entry can live.
     */
    replacedCueIds: {} as Record<number, number>,
    replacedGroupIds: {} as Record<number, number>,
    /** The event-log position of the cues shown (null until a load reports one). */
    cuesPosition: null as EventPosition | null,
  }),

  getters: {
    /** Whether the cue snapshot is missing events (`waiting`), or may have lost some (`unknown`). */
    cueSyncState: () => getEventChannel(CUES_CHANNEL).state.value,
    getScriptPage:
      (state) =>
      (page: number | string): ScriptLine[] =>
        state.script[String(page)] ?? [],
    stageDirectionStyleById:
      (state) =>
      (id: number | null): StageDirectionStyle | null =>
        id == null ? null : (state.stageDirectionStyles.find((s) => s.id === id) ?? null),
    cuesForLine:
      (state) =>
      (lineId: number | null): Cue[] =>
        lineId == null ? [] : (state.cues[String(lineId)] ?? []),
    cueGroupById:
      (state) =>
      (id: number | null): CueGroup | null =>
        id == null ? null : (state.cueGroups.find((g) => g.id === id) ?? null),
    groupedCuesForLine:
      (state) =>
      (
        lineId: number | null
      ): {
        individual: Cue[];
        groups: { group: CueGroup; cues: Cue[] }[];
        merged: (
          | { type: 'individual'; cue: Cue; line_position: number | null }
          | { type: 'group'; group: CueGroup; cues: Cue[]; line_position: number | null }
        )[];
      } => {
        if (lineId == null) return { individual: [], groups: [], merged: [] };
        const allCues = state.cues[String(lineId)] ?? [];
        const individual = allCues.filter((c) => c.group_id == null);
        const groupMap = new Map<number, Cue[]>();
        for (const cue of allCues) {
          if (cue.group_id != null) {
            if (!groupMap.has(cue.group_id)) groupMap.set(cue.group_id, []);
            groupMap.get(cue.group_id)!.push(cue);
          }
        }
        const groups: { group: CueGroup; cues: Cue[] }[] = [];
        for (const [groupId, cues] of groupMap) {
          const group = state.cueGroups.find((g) => g.id === groupId);
          if (group) {
            const sorted = [...cues].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
            groups.push({ group, cues: sorted });
          }
        }
        const merged: (
          | { type: 'individual'; cue: Cue; line_position: number | null }
          | { type: 'group'; group: CueGroup; cues: Cue[]; line_position: number | null }
        )[] = [
          ...individual.map((c) => ({
            type: 'individual' as const,
            cue: c,
            line_position: c.line_position,
          })),
          ...groups.map((g) => ({
            type: 'group' as const,
            group: g.group,
            cues: g.cues,
            line_position: g.cues[0]?.line_position ?? null,
          })),
        ];
        merged.sort((a, b) => {
          if (a.line_position == null && b.line_position == null) return 0;
          if (a.line_position == null) return 1;
          if (b.line_position == null) return -1;
          return a.line_position - b.line_position;
        });
        return { individual, groups, merged };
      },
    lineOrderIndex(state): Map<number, { page: number; index: number }> {
      const index = new Map<number, { page: number; index: number }>();
      for (const [pageStr, lines] of Object.entries(state.script)) {
        const page = Number(pageStr);
        lines.forEach((line, lineIndex) => {
          if (line.id != null) index.set(line.id, { page, index: lineIndex });
        });
      }
      return index;
    },
    orderedCueEntries(state): { cue: Cue; page: number; index: number }[] {
      const order = this.lineOrderIndex;
      const entries: { cue: Cue; page: number; index: number }[] = [];
      for (const [lineIdStr, cuesForLine] of Object.entries(state.cues)) {
        const position = order.get(Number(lineIdStr));
        if (!position) continue;
        for (const cue of cuesForLine) {
          entries.push({ cue, page: position.page, index: position.index });
        }
      }
      entries.sort((a, b) => {
        if (a.page !== b.page) return a.page - b.page;
        if (a.index !== b.index) return a.index - b.index;
        return (a.cue.line_position ?? 0) - (b.cue.line_position ?? 0);
      });
      return entries;
    },
    lastCuePerTypeAt(): (page: number, lineIndex: number) => Record<number, Cue> {
      const entries = this.orderedCueEntries;
      return (page: number, lineIndex: number): Record<number, Cue> => {
        const result: Record<number, Cue> = {};
        for (const entry of entries) {
          if (entry.page > page || (entry.page === page && entry.index > lineIndex)) break;
          if (entry.cue.cue_type_id != null) {
            result[entry.cue.cue_type_id] = entry.cue;
          }
        }
        return result;
      };
    },
  },

  actions: {
    /**
     * Load one page of the script. Resolves `false` (never rejects) when it could not be loaded.
     *
     * A page with a broken line order is refused, unless `partial` is set: then whatever
     * lines it has are loaded, and it is listed in `incompletePages`. Only for showing a
     * running show: never edit or save a page loaded that way. A refused page is dropped, and
     * listed in `damagedPages` if its line order is why.
     */
    async loadScriptPage(
      page: number | string,
      { partial = false }: { partial?: boolean } = {}
    ): Promise<boolean> {
      const params = new URLSearchParams({ page: String(page) });
      if (partial) params.set('partial', 'true');
      // Lines loaded for the live view must not be left for an editor to show, however this fails
      if (!partial && this.incompletePages.includes(Number(page))) {
        delete this.script[String(page)];
        this.markPageComplete(Number(page));
      }
      try {
        const response = await fetch(`${makeURL('/api/v1/show/script')}?${params}`);
        if (!response.ok) {
          log.error('Unable to load script page');
          // A refusal means any lines held are out of date. Other failures say nothing
          if (response.status === 400) {
            delete this.script[String(page)];
            const body = await response.json();
            if (body.broken_page !== undefined && !this.damagedPages.includes(Number(page))) {
              this.damagedPages.push(Number(page));
            }
          }
          this.markPageIfNotHeld(Number(page));
          return false;
        }
        const data = await response.json();
        this.script[String(data.page)] = data.lines;
        this.markPageComplete(data.page);
        if (data.incomplete) this.incompletePages.push(data.page);
        return true;
      } catch (error) {
        log.error('Unable to load script page', error);
        this.markPageIfNotHeld(Number(page));
        return false;
      }
    },

    async scriptPageChanged(data: { page: number }): Promise<void> {
      // Lines moved, so the page/index of every cued line may have changed too.
      // Only once cues have been loaded, so views that never show cues don't pay for it.
      if (this.cuesLoaded) await this.loadCues();
      const pageStr = String(data.page);
      // A page which failed to load is asked for again too: it may have been repaired
      if (Object.hasOwn(this.script, pageStr) || this.failedPages.includes(data.page)) {
        const before = JSON.stringify(this.getScriptPage(data.page));
        const loaded = await this.loadScriptPage(data.page, {
          partial: this.incompletePages.includes(data.page),
        });
        const scriptConfigStore = useScriptConfigStore();
        if (!loaded) {
          // A failed load must not empty the editor's copy. Only a damaged page is dropped,
          // and never from under unsaved changes
          if (this.damagedPages.includes(data.page) && !this.isOwnEditSession()) {
            scriptConfigStore.removePage(data.page);
          }
          return;
        }
        if (Object.hasOwn(scriptConfigStore.tmpScript, pageStr)) {
          // The editor's own save sends this message too, and it can be handled after
          // the page has been edited again. Never replace the editor's unsaved changes
          const hasOwnChanges =
            this.isOwnEditSession() &&
            (scriptConfigStore.getDeletedLines(pageStr).length > 0 ||
              scriptConfigStore.getInsertedLines(pageStr).length > 0 ||
              JSON.stringify(scriptConfigStore.getTmpPage(pageStr)) !== before);
          if (!hasOwnChanges) {
            scriptConfigStore.addPage(data.page, this.getScriptPage(data.page));
          }
        }
      }
    },

    /** Rejects if the server cannot be reached, so the page may or may not have been saved. */
    async saveNewPage(page: number, lines: ScriptLine[]): Promise<SavePageResult> {
      const params = new URLSearchParams({ page: String(page) });
      const response = await fetch(`${makeURL('/api/v1/show/script')}?${params}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(lines),
      });
      return savePageResult(response);
    },

    async saveChangedPage(
      page: number,
      payload: { page: ScriptLine[]; status: unknown }
    ): Promise<SavePageResult> {
      const params = new URLSearchParams({ page: String(page) });
      const response = await fetch(`${makeURL('/api/v1/show/script')}?${params}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      return savePageResult(response);
    },

    async getMaxPage(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/script/max_page'));
      if (response.ok) {
        const data = await response.json();
        this.maxPage = data.max_page;
        return true;
      }
      log.error('Unable to fetch max page');
      return false;
    },

    async getStageDirectionStyles(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/script/stage_direction_styles'));
      if (response.ok) {
        const data = await response.json();
        this.stageDirectionStyles = data.styles;
        return true;
      }
      log.error('Unable to load stage direction styles');
      return false;
    },

    async addStageDirectionStyle(
      style: StageDirectionStylePayload,
      success = 'Added new stage direction style!'
    ): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/script/stage_direction_styles'),
          method: 'POST',
          body: style,
          success,
          failure: 'Unable to add new stage direction style',
        },
        () => this.getStageDirectionStyles()
      );
    },

    async updateStageDirectionStyle(
      style: StageDirectionStylePayload & { id: number }
    ): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/script/stage_direction_styles'),
          method: 'PATCH',
          body: style,
          success: 'Updated stage direction style!',
          failure: 'Unable to edit stage direction style',
        },
        () => this.getStageDirectionStyles()
      );
    },

    async deleteStageDirectionStyle(id: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(id) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/script/stage_direction_styles')}?${params}`,
          method: 'DELETE',
          success: 'Deleted stage direction style!',
          failure: 'Unable to delete stage direction style',
        },
        () => this.getStageDirectionStyles()
      );
    },

    async getImportableStyles(): Promise<unknown> {
      const response = await fetch(makeURL('/api/v1/show/script/stage_direction_styles/import'));
      if (!response.ok) throw new Error('Failed to fetch importable styles');
      return response.json();
    },

    async getCompiledScripts(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/script/compiled_scripts'));
      if (response.ok) {
        const data = await response.json();
        this.compiledScripts = data.scripts;
        return true;
      }
      log.error('Unable to load compiled scripts');
      return false;
    },

    async generateCompiledScript(revisionId: number): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/script/compiled_scripts'),
          method: 'POST',
          body: { revision_id: revisionId },
          success: 'Generated compiled script!',
          failure: 'Unable to generate compiled script',
        },
        () => this.getCompiledScripts()
      );
    },

    async deleteCompiledScript(revisionId: number): Promise<boolean> {
      const params = new URLSearchParams({ revision_id: String(revisionId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/script/compiled_scripts')}?${params}`,
          method: 'DELETE',
          success: 'Deleted compiled script!',
          failure: 'Unable to delete compiled script',
        },
        () => this.getCompiledScripts()
      );
    },

    async getCuts(): Promise<boolean> {
      cutsRequest += 1;
      const request = cutsRequest;
      const response = await fetch(makeURL('/api/v1/show/script/cuts'));
      if (response.ok) {
        const data = await response.json();
        if (request > appliedCutsRequest) {
          appliedCutsRequest = request;
          this.cuts = data.cuts;
        }
        return true;
      } else {
        log.error('Unable to load script cuts');
        return false;
      }
    },

    /**
     * Persist the given cuts. Never rejects: a non-OK response or a network failure is
     * toasted here, and callers learn the outcome from the return value.
     *
     * @returns true if the cuts were saved, false if the save failed.
     */
    async saveCuts(cuts: ScriptCut[]): Promise<boolean> {
      const save = { promise: this.sendCuts(cuts) };
      pendingCutSave = save;
      try {
        return await save.promise;
      } finally {
        if (pendingCutSave === save) pendingCutSave = null;
      }
    },

    // An action, as a getter would cache a value read from outside the state
    isCutSavePending(): boolean {
      return pendingCutSave !== null;
    },

    /** Resolves once any cut save in flight has finished, whether or not it succeeded. */
    async waitForCutSave(): Promise<void> {
      await pendingCutSave?.promise;
    },

    async sendCuts(cuts: ScriptCut[]): Promise<boolean> {
      // The caller's array can change while the save is in flight
      const sent = [...cuts];
      try {
        const response = await fetch(makeURL('/api/v1/show/script/cuts'), {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ cuts: sent }),
        });
        if (!response.ok) {
          toast.error('Unable to save script cuts');
          return false;
        }
      } catch (error) {
        log.error('Unable to save script cuts', error);
        toast.error('Unable to save script cuts');
        return false;
      }
      // The PUT alone decides success: a failed refresh below must not report a
      // saved save as failed, which would leave callers holding stale pending cuts.
      const refreshed = await this.getCuts().catch((error) => {
        log.error('Unable to load script cuts', error);
        return false;
      });
      if (!refreshed) {
        // The PUT replaces the whole list, so what was sent is what the server now has. Keeping
        // the old list would let the next save remove these cuts again.
        cutsRequest += 1;
        appliedCutsRequest = cutsRequest;
        this.cuts = sent;
        toast.warning('Script cuts saved, but could not be refreshed');
        return true;
      }
      toast.success('Saved script cuts!');
      return true;
    },

    markPageComplete(page: number): void {
      this.incompletePages = this.incompletePages.filter((p) => p !== page);
      this.damagedPages = this.damagedPages.filter((p) => p !== page);
      this.failedPages = this.failedPages.filter((p) => p !== page);
    },

    markPageIfNotHeld(page: number): void {
      if (!Object.hasOwn(this.script, String(page)) && !this.failedPages.includes(page)) {
        this.failedPages.push(page);
      }
    },

    /** Whether this tab holds the edit, so that its copy of a page may have unsaved changes. */
    isOwnEditSession(): boolean {
      const { currentEditor } = useScriptConfigStore().editStatus;
      return currentEditor !== null && currentEditor === useWebSocketStore().internalUUID;
    },

    /** Fetch again everything held which belongs to a revision, after the current one changed. */
    async reloadRevisionData(): Promise<void> {
      // Each on its own, so that one failing doesn't stop the rest. Pages say so themselves
      const [, ...refreshed] = await Promise.allSettled([
        this.reloadPages(),
        this.cuesLoaded ? this.loadCues() : Promise.resolve(true),
        this.getCuts(),
        this.getMaxPage(),
      ]);
      for (const result of refreshed) {
        if (result.status === 'rejected') log.error('Unable to refresh the script', result.reason);
      }
      if (refreshed.some((result) => result.status === 'rejected' || !result.value)) {
        toast.error(
          'The script revision changed, but not everything could be loaded. Please reload the page.'
        );
      }
    },

    /**
     * Fetch every page held again, after the current revision has changed. Pages are keyed by
     * number alone, so nothing from the old revision may be kept if its reload fails.
     */
    async reloadPages(): Promise<void> {
      const scriptConfigStore = useScriptConfigStore();
      // The editor's own unsaved pages are left alone
      const editorPages = this.isOwnEditSession() ? [] : Object.keys(scriptConfigStore.tmpScript);
      // Pages which failed before are asked for again, as they may load from this revision
      const pages = new Set([
        ...Object.keys(this.script),
        ...this.failedPages.map(String),
        ...editorPages,
      ]);
      this.clearScript();
      await Promise.all(
        [...pages].map(async (page) => {
          const loaded = await this.loadScriptPage(page);
          if (!editorPages.includes(page)) return;
          if (loaded) scriptConfigStore.addPage(Number(page), this.getScriptPage(Number(page)));
          else scriptConfigStore.removePage(Number(page));
        })
      );
    },

    clearScript(): void {
      this.script = {};
      this.incompletePages = [];
      this.damagedPages = [];
      this.failedPages = [];
    },

    /** Remember which cues and groups were replaced by a fork (see `replacedCueIds`). */
    recordCueReplacements(payload: unknown): void {
      const { replaced_cues, replaced_groups } = (payload ?? {}) as CueReplacements;
      Object.assign(this.replacedCueIds, readIdMap(replaced_cues));
      Object.assign(this.replacedGroupIds, readIdMap(replaced_groups));
    },

    /**
     * Feed the replacements of every cue event to `recordCueReplacements`, including replayed
     * ones, which never arrive as `LOAD_CUES` messages, and reload when the channel says the
     * cues may be out of date.
     *
     * Events for another revision are dropped here. Live `LOAD_CUES` messages and change
     * responses are also recorded directly, unfiltered: followers only accept a replacement
     * that is on their own line.
     */
    subscribeToCueEvents(): void {
      if (cueSubscription?.owner === this) return;
      cueSubscription?.off();
      const channel = getEventChannel(CUES_CHANNEL);
      const offEvent = channel.onEvent((event: ChannelEvent) => {
        if (event.action !== 'LOAD_CUES') return;
        if (event.scope != null && event.scope !== channel.scope) return;
        this.recordCueReplacements(event.data);
      });
      const offStale = channel.onStale(() => {
        if (this.cuesLoaded) void this.loadCues();
      });
      const off = () => {
        offEvent();
        offStale();
      };
      cueSubscription = { owner: this, off };
    },

    /**
     * Forget every recorded replacement (the revision changed, or the editor was reopened).
     * Deliberately leaves the event cursor alone: it tracks what has been received, which has
     * nothing to do with how long a mapping is kept.
     */
    clearCueReplacements(): void {
      this.replacedCueIds = {};
      this.replacedGroupIds = {};
    },

    /** The id of the cue now standing in for `cueId`: itself unless it was forked. */
    replacementCueId(cueId: number): number {
      return followIdMap(this.replacedCueIds, cueId);
    },

    /** The id of the group now standing in for `groupId`: itself unless it was forked. */
    replacementGroupId(groupId: number): number {
      return followIdMap(this.replacedGroupIds, groupId);
    },

    /**
     * Load the cues. Resolves `false` (never rejects) when they could not be loaded.
     *
     * Also the handler for the `LOAD_CUES` message, whose payload says which records an edit
     * replaced. That is recorded first, so it is known by the time the reload drops the old ids.
     */
    async loadCues(replacements?: unknown): Promise<boolean> {
      this.subscribeToCueEvents();
      this.recordCueReplacements(replacements);
      const seq = ++cueLoadsIssued;
      try {
        const response = await fetch(makeURL('/api/v1/show/cues'));
        if (!response.ok) {
          log.error('Unable to load cues');
          return false;
        }
        const data = (await response.json()) as CuesResponse;
        const { channel, epoch, version } = data;
        const position =
          channel != null && epoch != null && typeof version === 'number'
            ? { channel, epoch, version }
            : null;
        // Responses can arrive out of order. Within one epoch the version decides: never put
        // a lower one over a higher one, always take a higher one, even from a request issued
        // earlier. When versions cannot tell (equal, as either side of a revision switch, which
        // records no cue event, or a different epoch), the request issued later wins.
        const shown = this.cuesPosition;
        const sameEpoch = position != null && shown?.epoch === position.epoch;
        if (sameEpoch && position.version !== shown.version) {
          if (position.version < shown.version) return true;
        } else if (seq < cueLoadApplied) {
          return true;
        }
        // The issue order of the snapshot now shown, which a tie is judged against.
        cueLoadApplied = seq;
        this.cues = data.cues;
        this.cueGroups = data.cue_groups ?? [];
        // Missing entries mean "position unknown", never "first line".
        this.linePositions = data.line_positions ?? {};
        this.cuesLoaded = true;
        this.cuesPosition = position;
        // In the same tick as the assignment, so a watcher reacting to the new cues already
        // sees whether the snapshot is ahead of the events received.
        if (position) {
          getEventChannel(position.channel).adoptSnapshot(
            position,
            data.revision_id != null ? String(data.revision_id) : null
          );
        }
        return true;
      } catch (error) {
        log.error('Unable to load cues', error);
        return false;
      }
    },

    /**
     * Record the replacements and event position in a cue change's response. Never throws: the
     * change itself succeeded.
     */
    async recordReplacementsFrom(response: Response): Promise<void> {
      let body: CueChangeResponse | null;
      try {
        body = (await response.json()) as CueChangeResponse | null;
      } catch (error) {
        // The `LOAD_CUES` message normally carries the same mapping, but if that is late or
        // lost too, a forked record will look deleted: leave a trace of why.
        log.warn('Could not read cue replacements from response', error);
        return;
      }
      this.recordCueReplacements(body);
      const { channel, epoch, version, scope, replaced_cues, replaced_groups } = body ?? {};
      if (channel != null && epoch != null && typeof version === 'number') {
        this.subscribeToCueEvents();
        getEventChannel(channel).ingest({
          epoch,
          version,
          action: 'LOAD_CUES',
          data: { replaced_cues, replaced_groups },
          scope: scope ?? null,
        });
      }
    },

    /**
     * Send one cue change, then refresh the cues.
     *
     * Only the write decides the result. Once it has succeeded, a failed refresh must not
     * report the change as failed: the caller would offer a retry that creates a duplicate
     * (add) or fails on something already gone (delete). It is reported as a warning instead.
     */
    async sendCueChange(
      send: () => Promise<Response>,
      messages: { success: string; error: string }
    ): Promise<boolean> {
      let response: Response;
      try {
        response = await send();
      } catch (error) {
        log.error(messages.error, error);
        toast.error(messages.error);
        return false;
      }
      if (!response.ok) {
        toast.error(messages.error);
        return false;
      }
      await this.recordReplacementsFrom(response);
      if (await this.loadCues()) {
        toast.success(messages.success);
      } else {
        toast.warning(`${messages.success.replace(/!$/, '')}, but the cues could not be refreshed`);
      }
      return true;
    },

    async addNewCue(cue: { cueType: number; ident: string; lineId: number }): Promise<boolean> {
      return this.sendCueChange(
        () =>
          fetch(makeURL('/api/v1/show/cues'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(cue),
          }),
        { success: 'Added new cue!', error: 'Unable to add new cue' }
      );
    },

    async editCue(cue: {
      cueId: number;
      cueType: number;
      ident: string;
      lineId: number;
    }): Promise<boolean> {
      return this.sendCueChange(
        () =>
          fetch(makeURL('/api/v1/show/cues'), {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(cue),
          }),
        { success: 'Edited cue!', error: 'Unable to edit cue' }
      );
    },

    async deleteCue(cue: { cueId: number; lineId: number }): Promise<boolean> {
      const params = new URLSearchParams({
        cueId: String(cue.cueId),
        lineId: String(cue.lineId),
      });
      return this.sendCueChange(
        () =>
          fetch(`${makeURL('/api/v1/show/cues')}?${params}`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
          }),
        { success: 'Deleted cue!', error: 'Unable to delete cue' }
      );
    },

    async addCueGroup(payload: {
      cueTypeId: number;
      labelOverride?: string;
      lineId: number;
      cues: { ident: string; sortOrder: number }[];
    }): Promise<boolean> {
      return this.sendCueChange(
        () =>
          fetch(makeURL('/api/v1/show/cues/groups'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          }),
        { success: 'Added cue group!', error: 'Unable to add cue group' }
      );
    },

    async editCueGroup(payload: {
      groupId: number;
      labelOverride?: string;
      lineId: number;
      cues: { id?: number; ident: string; sortOrder: number }[];
    }): Promise<boolean> {
      return this.sendCueChange(
        () =>
          fetch(makeURL('/api/v1/show/cues/groups'), {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          }),
        { success: 'Edited cue group!', error: 'Unable to edit cue group' }
      );
    },

    async deleteCueGroup(payload: { groupId: number; lineId: number }): Promise<boolean> {
      const params = new URLSearchParams({
        groupId: String(payload.groupId),
        lineId: String(payload.lineId),
      });
      return this.sendCueChange(
        () => fetch(`${makeURL('/api/v1/show/cues/groups')}?${params}`, { method: 'DELETE' }),
        { success: 'Deleted cue group!', error: 'Unable to delete cue group' }
      );
    },

    async searchCues(payload: {
      identifier: string;
      cueTypeId: number;
    }): Promise<Record<string, unknown>> {
      const params = new URLSearchParams({
        identifier: payload.identifier,
        cue_type_id: String(payload.cueTypeId),
      });
      const response = await fetch(`${makeURL('/api/v1/show/cues/search')}?${params}`);
      if (response.ok) {
        return response.json() as Promise<Record<string, unknown>>;
      }
      log.error('Unable to search for cue');
      throw new Error('Cue search failed');
    },
  },
});
