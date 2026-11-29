import { afterEach, describe, it, expect } from 'vitest';
import { enableAutoUnmount, mount } from '@vue/test-utils';
import CueEmptyState from './CueEmptyState.vue';

enableAutoUnmount(afterEach);

function mountEmpty(props: { canEditShow: boolean; locked?: boolean }) {
  return mount(CueEmptyState, { props });
}

const buttons = (w: ReturnType<typeof mountEmpty>) => w.findAll('button');

describe('CueEmptyState', () => {
  it('offers the suggestions, New and Import to someone who can edit the show', () => {
    const w = mountEmpty({ canEditShow: true });

    expect(buttons(w).map((b) => b.text().replace(/\s+/g, ' ').trim())).toEqual([
      'LX Lighting',
      'SND Sound',
      'FLY Flys',
      'VID Video',
      'New Cue Type',
      'Import from Another Show',
    ]);
    for (const button of buttons(w)) expect(button.attributes('disabled')).toBeUndefined();
    expect(w.find('output').exists()).toBe(false);
  });

  it('switches every button off during a live show, and says why, rather than leaving dead buttons', () => {
    const w = mountEmpty({ canEditShow: true, locked: true });

    expect(buttons(w)).toHaveLength(6);
    for (const button of buttons(w)) expect(button.attributes('disabled')).toBeDefined();
    expect(w.find('output').text()).toContain('cannot be changed while a show is running');
  });

  it('emits nothing when a switched-off button is pressed', async () => {
    const w = mountEmpty({ canEditShow: true, locked: true });

    for (const button of buttons(w)) await button.trigger('click');

    expect(w.emitted('new-type')).toBeUndefined();
    expect(w.emitted('import')).toBeUndefined();
  });

  it('tells someone who cannot edit the show to ask, with no buttons', () => {
    const w = mountEmpty({ canEditShow: false });

    expect(w.text()).toContain('Ask someone who can edit this show');
    expect(buttons(w)).toHaveLength(0);
  });
});
