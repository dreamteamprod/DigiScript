import { describe, it, expect } from 'vitest';
import ScriptLineViewerCompact from './ScriptLineViewerCompact.vue';
import {
  ACTS_WITH_INTERVAL,
  ACTS_WITHOUT_INTERVAL,
  cutLineBetweenActsProps,
  makeAct,
  useLiveViewerMount,
} from './liveViewerTestUtils';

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
    const button = leader.get('[data-testid="start-interval"]');
    expect(button.text()).toBe('Start Interval');
    // DOM order: the banner comes before the button.
    const banner = leader.get('.interval-banner-block').element;
    expect(banner.compareDocumentPosition(button.element)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    const follower = mountViewer({ isScriptLeader: false });
    expect(follower.find('.interval-banner-block').exists()).toBe(true);
    expect(follower.find('[data-testid="start-interval"]').exists()).toBe(false);
  });

  it('emits start-interval with the id of the act just ended', async () => {
    const wrapper = mountViewer();
    await wrapper.get('[data-testid="start-interval"]').trigger('click');
    expect(wrapper.emitted('start-interval')).toEqual([[1]]);
  });

  it('shows the banner once acts arrive after the first render (v-once check)', async () => {
    const wrapper = mountViewer({ acts: [] });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
    await wrapper.setProps({ acts: ACTS_WITH_INTERVAL });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(true);
  });

  it('names the act of the last line that is not fully cut', async () => {
    const wrapper = mountViewer(cutLineBetweenActsProps());
    expect(wrapper.find('.interval-banner-block h3').text()).toBe('Act 1 - Interval');
    await wrapper.get('[data-testid="start-interval"]').trigger('click');
    expect(wrapper.emitted('start-interval')).toEqual([[1]]);
  });
});
