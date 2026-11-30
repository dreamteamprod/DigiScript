import { describe, it, expect } from 'vitest';
import ScriptLineViewer from './ScriptLineViewer.vue';
import {
  ACTS_WITH_INTERVAL,
  ACTS_WITHOUT_INTERVAL,
  makeAct,
  makeLine,
  useLiveViewerMount,
} from './liveViewerTestUtils';
import { useScriptStore } from '@/stores/script';
import { useUserStore } from '@/stores/user';
import type { UserSettings } from '@/types/api/user';

describe('ScriptLineViewer interval banner', () => {
  const mountViewer = useLiveViewerMount(ScriptLineViewer);

  function setCuePosition(settings: Partial<UserSettings>): void {
    useUserStore().userSettings = settings;
  }

  it('renders a solid amber banner naming the act just ended', () => {
    const wrapper = mountViewer();
    expect(wrapper.find('.interval-banner-block h3').text()).toBe('Act 1 - Interval');
    // A plain block, not a BAlert (which is hidden unless given a model-value).
    expect(wrapper.find('.alert').exists()).toBe(false);
  });

  it('does not render a banner within the same act', () => {
    const wrapper = mountViewer({ line: makeLine(2, 1, 'Same act') });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
  });

  it('shows neither banner nor Start Interval when the previous act has no interval', () => {
    const wrapper = mountViewer({ acts: ACTS_WITHOUT_INTERVAL });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('Start Interval');
  });

  it('shows no banner when there is no previous line', () => {
    const wrapper = mountViewer({ previousLine: null });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
  });

  it('shows no banner when the previous act is missing from acts', () => {
    const wrapper = mountViewer({ acts: [makeAct(2, false)] });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
  });

  it('shows Start Interval only to the script leader', () => {
    expect(mountViewer({ isScriptLeader: true }).find('.interval-header button').text()).toBe(
      'Start Interval'
    );
    const follower = mountViewer({ isScriptLeader: false });
    expect(follower.find('.interval-banner-block').exists()).toBe(true);
    expect(follower.find('.interval-header button').exists()).toBe(false);
  });

  it('emits start-interval with the id of the act just ended', async () => {
    const wrapper = mountViewer();
    await wrapper.find('.interval-header button').trigger('click');
    expect(wrapper.emitted('start-interval')).toEqual([[1]]);
  });

  it('puts the banner before the cue column when the cue column is on the right', () => {
    setCuePosition({ cue_position_right: true });
    const wrapper = mountViewer();
    expect(wrapper.find('.interval-banner + .cue-column-right button').exists()).toBe(true);
  });

  it('puts the banner after the cue column when the cue column is on the left', () => {
    setCuePosition({ cue_position_right: false });
    const wrapper = mountViewer();
    expect(wrapper.find('.cue-column + .interval-banner').exists()).toBe(true);
    expect(wrapper.find('.cue-column button').exists()).toBe(true);
  });

  it('shows the banner once acts arrive after the first render (v-once check)', async () => {
    const wrapper = mountViewer({ acts: [] });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
    await wrapper.setProps({ acts: ACTS_WITH_INTERVAL });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(true);
  });

  it('names the act of the last line that is not fully cut', async () => {
    // Act 1 line, then a fully cut Act 2 line, then the current Act 2 line. The raw previous
    // line is Act 2 (no interval), but the line that counts is Act 1, which has one.
    const first = makeLine(1, 1, 'First act line');
    const cutLine = makeLine(2, 2, 'Cut line');
    const current = makeLine(3, 2, 'Current line');
    useScriptStore().script = { '1': [first, cutLine, current] };
    const wrapper = mountViewer({
      line: current,
      previousLine: cutLine,
      previousLineIndex: 1,
      cuts: [cutLine.line_parts[0].id],
    });
    expect(wrapper.find('.interval-banner-block h3').text()).toBe('Act 1 - Interval');
    await wrapper.find('.interval-header button').trigger('click');
    expect(wrapper.emitted('start-interval')).toEqual([[1]]);
  });
});
