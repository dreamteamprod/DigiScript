import { describe, it, expect } from 'vitest';
import ScriptLineViewerCompact from './ScriptLineViewerCompact.vue';
import {
  ACTS_WITHOUT_INTERVAL,
  makeAct,
  makeLine,
  useLiveViewerMount,
} from './liveViewerTestUtils';
import { useScriptStore } from '@/stores/script';

describe('ScriptLineViewerCompact interval banner', () => {
  const mountViewer = useLiveViewerMount(ScriptLineViewerCompact);

  it('renders a full-width solid amber banner naming the act just ended', () => {
    const wrapper = mountViewer();
    expect(wrapper.find('.interval-banner .interval-banner-block h3').text()).toBe(
      'Act 1 - Interval'
    );
    expect(wrapper.find('.alert').exists()).toBe(false);
  });

  it('does not render a banner when the previous act has no interval', () => {
    const wrapper = mountViewer({ acts: ACTS_WITHOUT_INTERVAL });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('Start Interval');
  });

  it('shows no banner without a previous line, or when the previous act is missing', () => {
    expect(mountViewer({ previousLine: null }).find('.interval-banner-block').exists()).toBe(false);
    const missing = mountViewer({ acts: [makeAct(2, false)] });
    expect(missing.find('.interval-banner-block').exists()).toBe(false);
  });

  it('places Start Interval below the banner, for the script leader only', () => {
    const leader = mountViewer();
    expect(leader.find('.interval-banner + div button').text()).toBe('Start Interval');
    const follower = mountViewer({ isScriptLeader: false });
    expect(follower.find('.interval-banner-block').exists()).toBe(true);
    expect(follower.find('.interval-header button').exists()).toBe(false);
  });

  it('emits start-interval with the id of the act just ended', async () => {
    const wrapper = mountViewer();
    await wrapper.find('.interval-header button').trigger('click');
    expect(wrapper.emitted('start-interval')).toEqual([[1]]);
  });

  it('names the act of the last line that is not fully cut', async () => {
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
