import { describe, it, expect } from 'vitest';
import ScriptLineViewer from './ScriptLineViewer.vue';
import { makeLine, registerSharedIntervalTests, useLiveViewerMount } from './liveViewerTestUtils';
import { useUserStore } from '@/stores/user';

describe('ScriptLineViewer interval banner', () => {
  const mountViewer = useLiveViewerMount(ScriptLineViewer);

  registerSharedIntervalTests(mountViewer);

  it('puts the banner before the cue column when the cue column is on the right', () => {
    useUserStore().userSettings = { cue_position_right: true };
    const wrapper = mountViewer();
    expect(wrapper.find('.interval-banner + .cue-column-right button').exists()).toBe(true);
  });

  it('puts the banner after the cue column when the cue column is on the left', () => {
    useUserStore().userSettings = { cue_position_right: false };
    const wrapper = mountViewer();
    expect(wrapper.find('.cue-column + .interval-banner').exists()).toBe(true);
    expect(wrapper.find('.cue-column button').exists()).toBe(true);
  });

  it('does not render a banner within the same act', () => {
    const wrapper = mountViewer({ line: makeLine(2, 1, 'Same act') });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
  });
});
