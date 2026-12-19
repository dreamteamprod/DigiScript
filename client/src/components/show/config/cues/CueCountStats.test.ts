import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import CueCountStats from './CueCountStats.vue';
import { buttonByText, LX, SND, setCueTypes } from './cueTypeTestUtils';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { useUserStore } from '@/stores/user';
import type { CueCounts } from '@/js/cueCounts';
import type { Cue, CueGroup, LinePosition } from '@/types/api/cues';
import type { Act, Scene } from '@/types/api/show';

enableAutoUnmount(afterEach);

const act = (id: number, name: string, first: number, next: number | null): Act => ({
  id,
  show_id: 1,
  name,
  interval_after: false,
  first_scene: first,
  next_act: next,
  previous_act: null,
});
const scene = (id: number, actId: number, name: string, next: number | null): Scene => ({
  id,
  show_id: 1,
  act: actId,
  name,
  next_scene: next,
  previous_scene: null,
});

const ACTS = [act(1, 'Act 1', 11, 2), act(2, 'Act 2', 13, null)];
const SCENES = [
  scene(11, 1, 'Scene 1', 12),
  scene(12, 1, 'Scene 2', null),
  scene(13, 2, 'Scene 1', null),
];

// LX has 3 cues in act 1 scene 1, 14 in act 1 scene 2, 1 in act 2 scene 1; SND has 2 in scene 1.
const COUNTS: CueCounts = {
  '1': { '1': { '11': 3, '12': 14 }, '2': { '13': 1 } },
  '2': { '1': { '11': 2 } },
};

function cue(id: number, typeId: number, over: Partial<Cue> = {}): Cue {
  return {
    id,
    cue_type_id: typeId,
    ident: String(id),
    group_id: null,
    sort_order: null,
    line_position: 0,
    ...over,
  };
}
const at = (page: number | null, index: number, actId: number, sceneId: number): LinePosition => ({
  page,
  index,
  act_id: actId,
  scene_id: sceneId,
});

// Act 1 scene 2 (14 LX cues): one cue, then a group of 12, then one more, on three lines.
const GROUPS: CueGroup[] = [{ id: 9, cue_type_id: 1, label_override: null }];
const GROUP_MEMBERS = Array.from({ length: 12 }, (_, i) =>
  cue(100 + i, 1, { group_id: 9, sort_order: i, line_position: 2, ident: String(15 + i) })
);
const CUES: Record<string, Cue[]> = {
  '1': [cue(1, 1, { ident: '1' }), cue(2, 1, { ident: '2' }), cue(3, 1, { ident: '3' })],
  '2': [cue(13, 1, { ident: '13' })],
  '3': [cue(14, 1, { ident: '14' }), ...GROUP_MEMBERS],
  '4': [cue(40, 1, { ident: '4' })],
  '5': [cue(50, 2, { ident: '1' }), cue(51, 2, { ident: '2' })],
};
const POSITIONS: Record<string, LinePosition> = {
  '1': at(1, 0, 1, 11),
  '2': at(2, 0, 1, 12),
  '3': at(2, 1, 1, 12),
  '4': at(5, 0, 2, 13),
  '5': at(1, 1, 1, 11),
};

const ok = (body: unknown) => ({ ok: true, json: async () => body }) as Response;

let fetchMock: ReturnType<typeof vi.fn>;

function setup(over: { counts?: CueCounts; scenes?: Scene[]; types?: boolean } = {}) {
  const showStore = useShowStore();
  const scriptStore = useScriptStore();
  const systemStore = useSystemStore();
  systemStore.currentShow = { id: 1, first_act_id: 1 } as never;
  showStore.actList = ACTS;
  showStore.sceneList = over.scenes ?? SCENES;
  setCueTypes(over.types === false ? [] : [LX, SND]);
  scriptStore.cues = CUES;
  scriptStore.cueGroups = GROUPS;
  scriptStore.linePositions = POSITIONS;
  scriptStore.cuesLoaded = true;
  vi.spyOn(systemStore, 'getShowDetails').mockResolvedValue(true);
  vi.spyOn(showStore, 'getActList').mockResolvedValue(true);
  vi.spyOn(showStore, 'getSceneList').mockResolvedValue(true);
  vi.spyOn(showStore, 'getCueTypes').mockResolvedValue(true);
  fetchMock.mockImplementation(async () => ok({ cue_counts: over.counts ?? COUNTS }));
  return { showStore, scriptStore, systemStore };
}

function mountCounts(active = true) {
  return mount(CueCountStats, { props: { active }, attachTo: document.body });
}
type Wrapper = ReturnType<typeof mountCounts>;

const cell = (w: Wrapper, label: string) =>
  w.find<HTMLButtonElement>(`button[aria-label="${label}"]`);
const bodyRows = (w: Wrapper) => w.findAll('tbody tr');
const rowTexts = (w: Wrapper, i: number) =>
  bodyRows(w)
    [i].findAll('th, td')
    .map((c) => c.text().replace(/\s+/g, ' ').trim());
const drill = (w: Wrapper) => w.find('section.drill');

async function mountLoaded(active = true) {
  const w = mountCounts(active);
  await flushPromises();
  return w;
}

describe('CueCountStats', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  describe('the table', () => {
    it('shows each act over its scenes, a row per cue type, and totals', async () => {
      setup();
      const w = await mountLoaded();

      const heads = w.findAll('thead th').map((th) => th.text());
      expect(heads).toEqual([
        'Cue type',
        'Act 1',
        'Act 2',
        'Total',
        'Scene 1',
        'Scene 2',
        'Scene 1',
      ]);
      expect(w.find('th[colspan="2"]').text()).toBe('Act 1');
      expect(w.find('th[colspan="1"]').text()).toBe('Act 2');
      expect(rowTexts(w, 0)).toEqual(['LX Lighting', '3', '14', '1', '18']);
      expect(rowTexts(w, 1)).toEqual(['SND Sound', '2', '–', '–', '2']);
      expect(rowTexts(w, 2)).toEqual(['All cues', '5', '14', '1', '20']);
    });

    it('draws each type with its colour, honouring a person’s own override', async () => {
      setup();
      useUserStore().cueColourOverrides = [{ id: 7, settings: { id: 2, colour: '#123456' } }];
      const w = await mountLoaded();

      const swatch = (i: number) => bodyRows(w)[i].find('.swatch').attributes('style');
      expect(swatch(0)).toContain('rgb(255, 210, 63)');
      expect(swatch(1)).toContain('rgb(18, 52, 86)');
    });

    it('labels a number with its type, act, scene and the count, with the right plural', async () => {
      setup();
      const w = await mountLoaded();

      expect(cell(w, 'LX, Act 1 Scene 2: 14 cues').text()).toBe('14');
      expect(cell(w, 'LX, Act 2 Scene 1: 1 cue').exists()).toBe(true);
    });

    it('shows a dash, not a button, for none', async () => {
      setup();
      const w = await mountLoaded();

      expect(w.find('button[aria-label^="SND, Act 1 Scene 2"]').exists()).toBe(false);
      expect(w.find('button[aria-label^="SND, Act 2 Scene 1"]').exists()).toBe(false);
    });

    it('keeps the first column in place, with headings that say what they head', async () => {
      setup();
      const w = await mountLoaded();

      expect(w.findAll('tbody th[scope="row"]')).toHaveLength(3);
      expect(w.findAll('thead th[scope="col"]').length).toBeGreaterThan(0);
      expect(w.find('th[scope="colgroup"]').exists()).toBe(true);
      expect(w.findAll('.type-col')).toHaveLength(4);
    });

    it('says to select a number, once there are cues', async () => {
      setup();
      const w = await mountLoaded();

      expect(w.text()).toContain('Current script revision. Select a number to see those cues.');
    });

    it('skips an act with no scenes', async () => {
      setup({ scenes: SCENES.filter((s) => s.act === 1) });
      const w = await mountLoaded();

      expect(w.findAll('thead th[scope="colgroup"]').map((th) => th.text())).toEqual(['Act 1']);
    });
  });

  describe('the cues behind a number', () => {
    async function openCell(label = 'LX, Act 1 Scene 2: 14 cues') {
      setup();
      const w = await mountLoaded();
      await cell(w, label).trigger('click');
      return w;
    }

    it('lists them under the table, with a heading naming type, act, scene and count', async () => {
      const w = await openCell();

      expect(drill(w).find('h5').text()).toBe('LX in Act 1 · Scene 2: 14 cues');
      expect(cell(w, 'LX, Act 1 Scene 2: 14 cues').attributes('aria-pressed')).toBe('true');
      expect(cell(w, 'LX, Act 2 Scene 1: 1 cue').attributes('aria-pressed')).toBe('false');
    });

    it('shows a group as one chip, in script order, and the chips add up to the count', async () => {
      const w = await openCell();

      const chips = drill(w).findAll('.chip');
      expect(chips.map((c) => c.text())).toEqual(['LX 13', 'LX 14', 'LX 15 - LX 26']);
      expect(chips[2].classes()).toContain('chip-group');
      expect(chips[0].classes()).not.toContain('chip-group');
    });

    it('draws the chips in the type’s colour', async () => {
      const w = await openCell();

      expect(drill(w).find('.chip').attributes('style')).toContain('rgb(255, 210, 63)');
    });

    it('can be put away by selecting the number again', async () => {
      const w = await openCell();

      await cell(w, 'LX, Act 1 Scene 2: 14 cues').trigger('click');

      expect(drill(w).exists()).toBe(false);
    });

    it('moves to another number when it is selected', async () => {
      const w = await openCell();

      await cell(w, 'LX, Act 1 Scene 1: 3 cues').trigger('click');

      expect(drill(w).find('h5').text()).toBe('LX in Act 1 · Scene 1: 3 cues');
      expect(
        drill(w)
          .findAll('.chip')
          .map((c) => c.text())
      ).toEqual(['LX 1', 'LX 2', 'LX 3']);
    });

    it('lists the cues of the type only, in the scene only', async () => {
      const w = await openCell('SND, Act 1 Scene 1: 2 cues');

      expect(
        drill(w)
          .findAll('.chip')
          .map((c) => c.text())
      ).toEqual(['SND 1', 'SND 2']);
    });

    it('opens the first cue in the script, filtered to its type, from Show in Script', async () => {
      const w = await openCell();

      await buttonByText(drill(w) as never, 'Show in Script')!.trigger('click');

      const [chip, options] = w.emitted('open-cue')![0] as [
        { key: string; lineId: number; page: number },
        unknown,
      ];
      expect(chip).toMatchObject({ key: 'cue_13', lineId: 2, page: 2 });
      expect(options).toEqual({ setFilter: true });
    });

    it('opens a chosen cue’s line, without changing the filter', async () => {
      const w = await openCell();

      await drill(w).findAll('.chip')[2].trigger('click');

      const [chip, options] = w.emitted('open-cue')![0] as [
        { key: string; lineId: number },
        unknown,
      ];
      expect(chip).toMatchObject({ key: 'group_9', lineId: 3 });
      expect(options).toEqual({ setFilter: false });
    });

    it('drops the list when its cues are gone after a refresh', async () => {
      const { scriptStore } = setup();
      const w = await mountLoaded();
      await cell(w, 'LX, Act 2 Scene 1: 1 cue').trigger('click');
      expect(drill(w).exists()).toBe(true);

      fetchMock.mockImplementation(async () =>
        ok({ cue_counts: { '1': { '1': { '11': 3, '12': 14 } }, '2': { '1': { '11': 2 } } } })
      );
      scriptStore.cues = { ...CUES, '4': [] };
      await flushPromises();

      expect(drill(w).exists()).toBe(false);
    });

    it('drops the list when its cue type is deleted', async () => {
      setup();
      const w = await mountLoaded();
      await cell(w, 'SND, Act 1 Scene 1: 2 cues').trigger('click');

      fetchMock.mockImplementation(async () => ok({ cue_counts: { '1': COUNTS['1'] } }));
      setCueTypes([LX]);
      await flushPromises();

      expect(drill(w).exists()).toBe(false);
    });
  });

  describe('keeping up to date', () => {
    it('does nothing until the tab is shown, then fetches', async () => {
      setup();
      const w = await mountLoaded(false);
      expect(fetchMock).not.toHaveBeenCalled();

      await w.setProps({ active: true });
      await flushPromises();

      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(fetchMock.mock.calls[0][0]).toContain('/api/v1/show/cues/stats');
      expect(rowTexts(w, 0)[1]).toBe('3');
    });

    it('fetches again each time the tab is shown', async () => {
      setup();
      const w = await mountLoaded(false);
      await w.setProps({ active: true });
      await flushPromises();

      await w.setProps({ active: false });
      await w.setProps({ active: true });
      await flushPromises();

      expect(fetchMock).toHaveBeenCalledTimes(2);
    });

    it('refreshes the act and scene order, the cue types and the show when it loads', async () => {
      const { showStore, systemStore } = setup();
      await mountLoaded();

      expect(systemStore.getShowDetails).toHaveBeenCalled();
      expect(showStore.getActList).toHaveBeenCalled();
      expect(showStore.getSceneList).toHaveBeenCalled();
      expect(showStore.getCueTypes).toHaveBeenCalled();
    });

    it('fetches again when the cues change while it is showing, keeping the table up', async () => {
      const { scriptStore } = setup();
      const w = await mountLoaded();
      expect(rowTexts(w, 0)[2]).toBe('14');

      fetchMock.mockImplementation(async () =>
        ok({ cue_counts: { '1': { '1': { '11': 3, '12': 15 } } } })
      );
      scriptStore.cues = { ...CUES };
      await w.vm.$nextTick();
      // While the new counts are on their way the old ones stay, rather than a spinner.
      expect(w.find('.counts-spinner').exists()).toBe(false);
      await flushPromises();

      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect(rowTexts(w, 0)[2]).toBe('15');
    });

    it('asks only for the counts, not everything again, when the cues change', async () => {
      const { showStore, systemStore, scriptStore } = setup();
      await mountLoaded();
      vi.mocked(showStore.getActList).mockClear();
      vi.mocked(showStore.getSceneList).mockClear();
      vi.mocked(showStore.getCueTypes).mockClear();
      vi.mocked(systemStore.getShowDetails).mockClear();
      fetchMock.mockClear();

      scriptStore.cues = { ...CUES };
      await flushPromises();

      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(showStore.getActList).not.toHaveBeenCalled();
      expect(showStore.getSceneList).not.toHaveBeenCalled();
      expect(showStore.getCueTypes).not.toHaveBeenCalled();
      expect(systemStore.getShowDetails).not.toHaveBeenCalled();
    });

    it('hands the setup on to the load that replaces a full one, so a failed setup is reported', async () => {
      const { showStore, scriptStore } = setup();
      const resolvers: ((ok: boolean) => void)[] = [];
      vi.spyOn(showStore, 'getActList').mockImplementation(
        () => new Promise<boolean>((resolve) => resolvers.push(resolve))
      );
      const w = mountCounts();
      await flushPromises();
      expect(resolvers).toHaveLength(1);

      // The tab was ready once; a full load starts again (re-shown) and a cue change replaces it.
      // Make the first load finish so the table is ready, then start a second full one.
      resolvers[0](true);
      await flushPromises();
      expect(w.find('table').exists()).toBe(true);

      await w.setProps({ active: false });
      await w.setProps({ active: true });
      await flushPromises();
      expect(resolvers).toHaveLength(2);
      scriptStore.cues = { ...CUES };
      await flushPromises();
      // The replacing, counts-only load still asked for the acts, as the full one had not finished.
      expect(resolvers).toHaveLength(3);

      resolvers[2](false);
      await flushPromises();

      expect(w.find('[role="alert"]').exists()).toBe(true);
    });

    it('turns a ready table into the failed state when a refresh after a cue change fails', async () => {
      const { scriptStore } = setup();
      const w = await mountLoaded();
      expect(w.find('table').exists()).toBe(true);

      fetchMock.mockImplementation(async () => ({ ok: false, json: async () => ({}) }) as Response);
      scriptStore.cues = { ...CUES };
      await flushPromises();

      expect(w.find('[role="alert"]').text()).toBe('Unable to load cue counts.');
      expect(w.find('table').exists()).toBe(false);
    });

    it('does not fetch when the cues change while it is not showing', async () => {
      const { scriptStore } = setup();
      const w = await mountLoaded(false);
      await w.setProps({ active: true });
      await flushPromises();
      await w.setProps({ active: false });
      fetchMock.mockClear();

      scriptStore.cues = { ...CUES };
      await flushPromises();

      expect(fetchMock).not.toHaveBeenCalled();
    });

    it('fetches again when a cue type is added', async () => {
      setup();
      await mountLoaded();
      fetchMock.mockClear();

      setCueTypes([LX, SND, { ...SND, id: 3, prefix: 'FLY' }]);
      await flushPromises();

      expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it('uses only the newest answer when an older one comes back last', async () => {
      const { scriptStore } = setup();
      const resolvers: ((value: Response) => void)[] = [];
      fetchMock.mockImplementation(
        () => new Promise<Response>((resolve) => resolvers.push(resolve))
      );
      const w = mountCounts();
      await flushPromises();
      // The first request is still out when the cues change and a second goes.
      scriptStore.cues = { ...CUES };
      await flushPromises();
      expect(resolvers).toHaveLength(1);

      // Nothing was ready, so the change was not acted on; make it ready, then change again.
      resolvers[0](ok({ cue_counts: { '1': { '1': { '11': 1 } } } }));
      await flushPromises();
      scriptStore.cues = { ...CUES };
      await flushPromises();
      expect(resolvers).toHaveLength(2);
      scriptStore.cues = { ...CUES };
      await flushPromises();
      expect(resolvers).toHaveLength(3);

      resolvers[2](ok({ cue_counts: { '1': { '1': { '11': 7 } } } }));
      await flushPromises();
      resolvers[1](ok({ cue_counts: { '1': { '1': { '11': 99 } } } }));
      await flushPromises();

      expect(rowTexts(w, 0)[1]).toBe('7');
    });
  });

  describe('the states', () => {
    it('shows a loading panel while the counts come', async () => {
      setup();
      fetchMock.mockImplementation(() => new Promise(() => {}));
      const w = mountCounts();
      await flushPromises();

      expect(w.find('output').text()).toContain('Loading cue counts…');
      expect(w.find('table').exists()).toBe(false);
    });

    it.each([
      [
        'a refused request',
        () => fetchMock.mockResolvedValue({ ok: false, json: async () => ({}) }),
      ],
      ['a request that cannot be sent', () => fetchMock.mockRejectedValue(new Error('offline'))],
      ['an answer without counts', () => fetchMock.mockResolvedValue(ok({}))],
      ['an answer with no body', () => fetchMock.mockResolvedValue(ok(null))],
    ])(
      'says the counts could not be loaded after %s, and Try Again loads them',
      async (_n, fail) => {
        setup();
        fail();
        const w = await mountLoaded();

        expect(w.find('[role="alert"]').text()).toBe('Unable to load cue counts.');
        expect(w.find('table').exists()).toBe(false);

        fetchMock.mockReset();
        fetchMock.mockImplementation(async () => ok({ cue_counts: COUNTS }));
        await buttonByText(w, 'Try Again')!.trigger('click');
        await flushPromises();

        expect(w.find('[role="alert"]').exists()).toBe(false);
        expect(w.find('table').exists()).toBe(true);
      }
    );

    describe('when something the table is built from does not arrive', () => {
      const LOADERS: [string, (s: ReturnType<typeof setup>) => ReturnType<typeof vi.spyOn>][] = [
        ['the show', (s) => vi.spyOn(s.systemStore, 'getShowDetails') as never],
        ['the acts', (s) => vi.spyOn(s.showStore, 'getActList') as never],
        ['the scenes', (s) => vi.spyOn(s.showStore, 'getSceneList') as never],
      ];

      it.each(LOADERS)(
        'says the counts could not be loaded, not that they cannot be made, when %s cannot be reached',
        async (_what, spy) => {
          const spies = setup();
          spy(spies).mockRejectedValue(new Error('offline'));
          const w = await mountLoaded();

          expect(w.find('[role="alert"]').text()).toBe('Unable to load cue counts.');
          expect(w.find('output').exists()).toBe(false);
          expect(buttonByText(w, 'Try Again')).toBeDefined();

          spy(spies).mockResolvedValue(true);
          await buttonByText(w, 'Try Again')!.trigger('click');
          await flushPromises();

          expect(w.find('table').exists()).toBe(true);
        }
      );

      it.each(LOADERS)(
        'says so when the server refuses to give %s, rather than showing the table or an empty state',
        async (_what, spy) => {
          const spies = setup();
          spy(spies).mockResolvedValue(false);
          const w = await mountLoaded();

          expect(w.find('[role="alert"]').exists()).toBe(true);
          expect(w.text()).not.toContain('need an act and scene order');
          expect(w.text()).not.toContain('No cue types yet');
          expect(w.find('table').exists()).toBe(false);
        }
      );

      it('says so when the cue types cannot be reached, rather than that there are none', async () => {
        const { showStore } = setup({ types: false });
        vi.spyOn(showStore, 'getCueTypes').mockRejectedValue(new Error('offline'));
        const w = await mountLoaded();

        expect(w.find('[role="alert"]').exists()).toBe(true);
        expect(w.text()).not.toContain('No cue types yet');
      });

      it('says so when the cue types cannot be loaded, rather than that there are none', async () => {
        const { showStore } = setup({ types: false });
        vi.spyOn(showStore, 'getCueTypes').mockResolvedValue(false);
        const w = await mountLoaded();

        expect(w.find('[role="alert"]').exists()).toBe(true);
        expect(w.text()).not.toContain('No cue types yet');
      });

      it('does not stay on the loading panel when the cues cannot be loaded either', async () => {
        const { scriptStore } = setup();
        scriptStore.cuesLoaded = false;
        vi.spyOn(scriptStore, 'loadCues').mockRejectedValue(new Error('offline'));
        const w = await mountLoaded();

        expect(w.find('output').exists()).toBe(false);
        expect(w.find('[role="alert"]').exists()).toBe(true);
      });
    });

    it('says so when the cues behind the counts cannot be loaded', async () => {
      const { scriptStore } = setup();
      scriptStore.cuesLoaded = false;
      vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(false);
      const w = await mountLoaded();

      expect(w.find('[role="alert"]').exists()).toBe(true);
    });

    it('loads the cues itself when they have not been loaded', async () => {
      const { scriptStore } = setup();
      scriptStore.cuesLoaded = false;
      const load = vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(true);
      await mountLoaded();

      expect(load).toHaveBeenCalledTimes(1);
    });

    it('asks for an act and scene order, with a way to set one', async () => {
      setup({ scenes: [] });
      const w = await mountLoaded();

      expect(w.text()).toContain('Cue counts need an act and scene order');
      expect(w.text()).toContain('Set the first act, the order of acts and the order of scenes.');
      expect(w.find('table').exists()).toBe(false);

      await buttonByText(w, 'Go to Acts & Scenes')!.trigger('click');
      expect(w.emitted('go-to')).toEqual([['acts']]);
    });

    it('clears the missing order once the order has been set, without a reload', async () => {
      const { showStore, systemStore } = setup();
      systemStore.currentShow = { id: 1, first_act_id: null } as never;
      const w = await mountLoaded(false);
      await w.setProps({ active: true });
      await flushPromises();
      expect(w.text()).toContain('need an act and scene order');

      // On Acts & Scenes the order is set, which refreshes the show.
      vi.spyOn(systemStore, 'getShowDetails').mockImplementation(async () => {
        systemStore.currentShow = { id: 1, first_act_id: 1 } as never;
        return true;
      });
      showStore.sceneList = SCENES;
      await w.setProps({ active: false });
      await w.setProps({ active: true });
      await flushPromises();

      expect(w.find('table').exists()).toBe(true);
    });

    it('says there are no cue types, with a way to add some', async () => {
      setup({ types: false });
      const w = await mountLoaded();

      expect(w.text()).toContain('No cue types yet');
      expect(w.text()).toContain('Counts appear once the show has cue types and cues.');

      await buttonByText(w, 'Go to Cue Types')!.trigger('click');
      expect(w.emitted('go-to')).toEqual([['types']]);
    });

    it('shows the table with dashes and zero totals when there are no cues, and a way to add some', async () => {
      const { scriptStore } = setup({ counts: {} });
      scriptStore.cues = {};
      const w = await mountLoaded();

      expect(rowTexts(w, 0)).toEqual(['LX Lighting', '–', '–', '–', '0']);
      expect(rowTexts(w, 1)).toEqual(['SND Sound', '–', '–', '–', '0']);
      expect(rowTexts(w, 2)).toEqual(['All cues', '0', '0', '0', '0']);
      expect(w.text()).toContain('No cues in the script yet.');
      expect(w.text()).not.toContain('Select a number');
      expect(w.findAll('button.cell')).toHaveLength(0);

      await buttonByText(w, 'Go to Script Cues')!.trigger('click');
      expect(w.emitted('go-to')).toEqual([['script']]);
    });

    it('does not offer Go to Script Cues once there are cues', async () => {
      setup();
      const w = await mountLoaded();

      expect(buttonByText(w, 'Go to Script Cues')).toBeUndefined();
    });
  });
});
