import { describe, it, expect } from 'vitest';
import ScriptLineViewerCompact from './ScriptLineViewerCompact.vue';
import {
  registerSharedIntervalTests,
  START_INTERVAL,
  useLiveViewerMount,
} from './liveViewerTestUtils';

describe('ScriptLineViewerCompact interval banner', () => {
  const mountViewer = useLiveViewerMount(ScriptLineViewerCompact);

  registerSharedIntervalTests(mountViewer);

  it('spans the full width, with Start Interval below the banner', () => {
    const wrapper = mountViewer();
    expect(wrapper.find('.interval-banner .interval-banner-block').exists()).toBe(true);
    const banner = wrapper.get('.interval-banner-block').element;
    const button = wrapper.get(START_INTERVAL).element;
    // DOM order: the banner comes before the button.
    expect(banner.compareDocumentPosition(button)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });
});
