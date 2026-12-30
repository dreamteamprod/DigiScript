import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, h } from 'vue';
import { mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import ScriptViewPane from './ScriptViewPane.vue';
import { makeLine } from './liveViewerTestUtils';
import { AlertStub, ModalStub, layoutStubs } from '../config/script/testStubs';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import { useUserStore } from '@/stores/user';

const sendObj = vi.hoisted(() => vi.fn());
vi.mock('@/composables/useWebSocket', () => ({ useWebSocket: () => ({ sendObj }) }));

/** Just enough of a line viewer: the pane finds lines by id and class, and listens to them. */
const LineStub = defineComponent({
  props: { line: { type: Object, required: true } },
  emits: ['last-line-change', 'first-line-change'],
  render() {
    return h('div', this.line.line_parts[0].line_text);
  },
});

const page = (number: number) => [
  makeLine(number * 10, 1, `Page ${number} first`, number),
  makeLine(number * 10 + 1, 1, `Page ${number} second`, number),
];

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

describe('ScriptViewPane page loading', () => {
  let wrapper: VueWrapper;
  let errors: unknown[];
  /** How many more times each page is to fail. */
  let failures: Record<number, number>;
  let requests: number[];
  let partial: (string | null)[];
  let compiled: Record<string, unknown> | null;

  beforeEach(() => {
    vi.useFakeTimers();
    setActivePinia(createPinia());
    errors = [];
    failures = {};
    requests = [];
    partial = [];
    compiled = null;
    sendObj.mockClear();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = new URL(String(input), 'http://localhost');
      if (url.pathname.endsWith('/compiled')) {
        return compiled ? json(compiled) : json({}, 404);
      }
      const number = Number(url.searchParams.get('page'));
      requests.push(number);
      partial.push(url.searchParams.get('partial'));
      if (failures[number]) {
        failures[number] -= 1;
        return json({}, 500);
      }
      return json({ page: number, lines: page(number) });
    });
  });

  afterEach(() => {
    wrapper.unmount();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  async function mountPane(maxPage: number, props: Record<string, unknown> = {}) {
    const scriptStore = useScriptStore();
    const showStore = useShowStore();
    const userStore = useUserStore();
    vi.spyOn(userStore, 'getCurrentUser').mockResolvedValue(undefined as never);
    for (const action of [
      'getSceneList',
      'getCharacterList',
      'getCharacterGroupList',
      'getCueTypes',
    ] as const) {
      vi.spyOn(showStore, action).mockResolvedValue(undefined as never);
    }
    vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(true);
    vi.spyOn(scriptStore, 'getCuts').mockResolvedValue(true);
    vi.spyOn(scriptStore, 'getStageDirectionStyles').mockResolvedValue(true);
    vi.spyOn(scriptStore, 'getMaxPage').mockImplementation(async () => {
      scriptStore.maxPage = maxPage;
      return true;
    });

    wrapper = mount(ScriptViewPane, {
      attachTo: document.body,
      props: {
        isScriptFollowing: false,
        isScriptLeader: true,
        sessionFollowData: {},
        initialLineRef: null,
        intervalActive: false,
        scriptMode: 1,
        stageManagerMode: false,
        showCurrentCueFooter: false,
        ...props,
      },
      global: {
        config: { errorHandler: (error) => errors.push(error) },
        stubs: {
          ...layoutStubs,
          BAlert: AlertStub,
          BModal: ModalStub,
          ScriptLineViewer: LineStub,
          ScriptLineViewerCompact: LineStub,
          BSpinner: true,
          BForm: true,
          BFormGroup: true,
          BFormInput: true,
          BFormSelect: true,
          BFormInvalidFeedback: true,
          BFormText: true,
          BTabs: true,
          BTab: true,
          CueGroupForm: true,
        },
      },
    });
    await settle();
  }

  /** Let requests resolve and the pane's short scroll timers run. */
  const settle = () => vi.advanceTimersByTimeAsync(100);

  const notices = () => wrapper.findAll('.failed-page-notice').map((n) => n.text());
  const currentLine = () => wrapper.find('.current-line').attributes('id');

  async function press(key: string) {
    window.dispatchEvent(new KeyboardEvent('keydown', { key }));
    await settle();
  }

  it('stops loading when every page is held, even if the script fits on screen', async () => {
    compiled = { 1: page(1) };
    // Everything is above the bottom of the view, so no line is ever the last one on screen
    vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(1000);
    let reads = 0;
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(() => {
      reads += 1;
      if (reads > 500) throw new Error('Still loading pages');
      return new DOMRect();
    });
    await mountPane(5);

    wrapper.findAllComponents(LineStub)[0].vm.$emit('last-line-change', 1, 0);
    await settle();

    expect(errors).toEqual([]);
    expect(requests).toEqual([2, 3, 4, 5]);
  });

  it('says where a page failed to load, and asks for it until it arrives', async () => {
    failures = { 2: 2 };
    await mountPane(3);

    expect(notices()).toEqual(['Page 2 could not be loaded. Retrying…']);
    expect(wrapper.text()).toMatch(/Page 1 second.*Page 2 could not.*Page 3 first/s);

    await vi.advanceTimersByTimeAsync(2000);
    expect(requests).toEqual([1, 2, 3, 2]);
    expect(notices()).toHaveLength(1);

    // The wait grows after each failure
    await vi.advanceTimersByTimeAsync(2000);
    expect(requests).toEqual([1, 2, 3, 2]);
    await vi.advanceTimersByTimeAsync(2000);
    expect(requests).toEqual([1, 2, 3, 2, 2]);
    expect(notices()).toEqual([]);
    expect(wrapper.text()).toContain('Page 2 first');
  });

  it('retries a page which failed when scrolling back', async () => {
    compiled = { 3: page(3) };
    failures = { 2: 1 };
    await mountPane(3);

    wrapper.findAllComponents(LineStub)[0].vm.$emit('first-line-change', 3, 0, null);
    await settle();
    expect(notices()).toEqual(['Page 2 could not be loaded. Retrying…']);

    await vi.advanceTimersByTimeAsync(2000);
    expect(notices()).toEqual([]);
    expect(wrapper.text()).toContain('Page 2 first');
  });

  it('forgets where it was waiting to be once it has followed the leader elsewhere', async () => {
    failures = { 2: 1 };
    const following = { isScriptFollowing: true, isScriptLeader: false };
    await mountPane(3, { ...following, initialLineRef: 'page_2_line_1' });
    await wrapper.setProps({ sessionFollowData: { current_line: 'page_3_line_1' } });
    await wrapper.setProps({ isScriptFollowing: false, isScriptLeader: true });
    sendObj.mockClear();

    await vi.advanceTimersByTimeAsync(2000);

    expect(currentLine()).toBe('page_3_line_1');
    expect(sendObj).not.toHaveBeenCalled();
  });

  // From a page which loaded, only taking up the leader's position stops the arrow key sending
  it.each(['page_1_line_0', 'page_2_line_0'])(
    "waits for the leader's line on a missing page, having started at %s",
    async (initialLineRef) => {
      failures = { 2: 2, 3: 2 };
      const following = { isScriptFollowing: true, isScriptLeader: false };
      await mountPane(3, { ...following, initialLineRef });
      await wrapper.setProps({ sessionFollowData: { current_line: 'page_3_line_1' } });
      await wrapper.setProps({ isScriptFollowing: false, isScriptLeader: true });
      sendObj.mockClear();

      // Nothing is sent from where this client was before
      await press('ArrowDown');
      expect(sendObj).not.toHaveBeenCalled();

      await vi.advanceTimersByTimeAsync((2 + 4) * 1000);
      expect(currentLine()).toBe('page_3_line_1');
      for (const [message] of sendObj.mock.calls) {
        expect(message.DATA.current_line).toBe('page_3_line_1');
      }
      expect(sendObj).toHaveBeenCalled();
    }
  );

  it('waits no longer than 15 seconds between attempts', async () => {
    failures = { 2: 6 };
    await mountPane(2);

    await vi.advanceTimersByTimeAsync((2 + 4 + 8 + 15 + 15) * 1000);

    expect(requests.filter((number) => number === 2)).toHaveLength(6);
    expect(partial).toEqual(Array(7).fill('true'));
  });

  it('starts again from a short wait once every page has arrived', async () => {
    compiled = { 1: page(1) };
    failures = { 2: 2, 5: 1 };
    await mountPane(8);
    const scrollTo = async (number: number) => {
      wrapper.findAllComponents(LineStub)[0].vm.$emit('last-line-change', number, 0);
      await settle();
    };
    await scrollTo(1);
    await vi.advanceTimersByTimeAsync((2 + 4) * 1000);
    expect(notices()).toEqual([]);

    await scrollTo(4);
    expect(notices()).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(2000);

    expect(notices()).toEqual([]);
  });

  it('says where a page failed to load in the compact view', async () => {
    failures = { 2: 1 };
    await mountPane(2, { scriptMode: 2 });

    expect(notices()).toEqual(['Page 2 could not be loaded. Retrying…']);
  });

  it('asks no more if the view goes while it is asking', async () => {
    failures = { 2: 1 };
    await mountPane(2);
    let answer: (response: Response) => void = () => {};
    vi.mocked(globalThis.fetch).mockImplementationOnce(
      () => new Promise((resolve) => (answer = resolve))
    );
    await vi.advanceTimersByTimeAsync(2000);
    const asked = vi.mocked(globalThis.fetch).mock.calls.length;

    wrapper.unmount();
    answer(json({}, 500));
    await vi.advanceTimersByTimeAsync(60_000);

    expect(globalThis.fetch).toHaveBeenCalledTimes(asked);
  });

  it('stops asking once the view has gone', async () => {
    failures = { 2: 99 };
    await mountPane(2);

    wrapper.unmount();
    await vi.advanceTimersByTimeAsync(60_000);

    expect(requests).toEqual([1, 2]);
  });

  it('does not let the leader move past a page which has not arrived', async () => {
    failures = { 2: 1 };
    await mountPane(3);

    await press('ArrowDown');
    await press('ArrowDown');
    await press('PageDown');
    expect(currentLine()).toBe('page_1_line_1');

    await vi.advanceTimersByTimeAsync(2000);
    expect(currentLine()).toBe('page_1_line_1');
    await press('ArrowDown');
    expect(currentLine()).toBe('page_2_line_0');
  });

  it('moves the leader to where the show is once that page arrives', async () => {
    failures = { 2: 1 };
    await mountPane(3, { initialLineRef: 'page_2_line_1' });
    sendObj.mockClear();

    await vi.advanceTimersByTimeAsync(2000);

    expect(currentLine()).toBe('page_2_line_1');
    expect(sendObj).toHaveBeenCalledWith(expect.objectContaining({ OP: 'SCRIPT_SCROLL' }));
  });

  it('holds the leader on a failed first page', async () => {
    failures = { 1: 1 };
    await mountPane(2);

    await press('ArrowDown');
    await press('PageDown');
    expect(wrapper.find('.current-line').exists()).toBe(false);

    await vi.advanceTimersByTimeAsync(2000);
    expect(currentLine()).toBe('page_1_line_0');
  });

  it("takes a follower to the leader's line once its page arrives", async () => {
    failures = { 2: 1 };
    await mountPane(2, { isScriptFollowing: true, isScriptLeader: false });
    await wrapper.setProps({ sessionFollowData: { current_line: 'page_2_line_1' } });
    sendObj.mockClear();

    await vi.advanceTimersByTimeAsync(2000);

    expect(currentLine()).toBe('page_2_line_1');
    expect(sendObj).not.toHaveBeenCalled();
  });

  it('does not let the leader move forward by going back from a missing page', async () => {
    failures = { 2: 1 };
    await mountPane(3, { initialLineRef: 'page_2_line_1' });

    await press('ArrowUp');
    expect(currentLine()).toBe('page_1_line_1');

    // Having moved, the leader is not pulled forward when the page arrives
    await vi.advanceTimersByTimeAsync(2000);
    expect(currentLine()).toBe('page_1_line_1');
  });

  /** Lay each line and notice out as 100px tall, in document order. */
  function fakeLayout(): HTMLElement {
    const container = document.getElementById('script-container')!;
    let scrollTop = 0;
    Object.defineProperty(container, 'scrollTop', {
      configurable: true,
      get: () => scrollTop,
      set: (value: number) => (scrollTop = value),
    });
    Object.defineProperty(container, 'clientHeight', { configurable: true, get: () => 800 });
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (
      this: Element
    ) {
      if (this === container) return new DOMRect();
      const rows = [...container.querySelectorAll('.script-item, .failed-page-notice')];
      return new DOMRect(0, Math.max(rows.indexOf(this), 0) * 100 - scrollTop);
    });
    return container;
  }

  it('keeps the current line still when a page arrives above it', async () => {
    failures = { 1: 1 };
    await mountPane(2, { initialLineRef: 'page_2_line_0' });
    const container = fakeLayout();

    await vi.advanceTimersByTimeAsync(2000);

    // The notice (one row) became page 1's two lines
    expect(container.scrollTop).toBe(100);
  });

  it('keeps the current line still when the first line shown is above the arriving page', async () => {
    failures = { 2: 1 };
    await mountPane(3);
    await wrapper.setProps({ isScriptFollowing: true, isScriptLeader: false });
    await wrapper.setProps({ sessionFollowData: { current_line: 'page_3_line_0' } });
    const container = fakeLayout();
    container.querySelector('.first-script-element')?.classList.remove('first-script-element');
    document.getElementById('page_1_line_0')!.classList.add('first-script-element');
    // Stop following, so that only the anchoring can move the view
    await wrapper.setProps({ isScriptFollowing: false });

    await vi.advanceTimersByTimeAsync(2000);

    expect(container.scrollTop).toBe(100);
  });
});
