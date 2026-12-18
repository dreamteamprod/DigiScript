import { beforeEach, describe, expect, it } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useShowStore } from '@/stores/show';
import { useUserStore } from '@/stores/user';
import { useCueDisplay } from './useCueDisplay';

describe('useCueDisplay', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    useShowStore().cueTypes = [
      { id: 1, prefix: 'LX', description: 'Lighting', colour: '#ff0000' },
    ] as never;
  });

  it('uses the newest override when a cue type has more than one', () => {
    useUserStore().cueColourOverrides = [
      { id: 9, settings: { id: 1, colour: '#00ff00' } },
      { id: 4, settings: { id: 1, colour: '#0000ff' } },
    ];

    expect(useCueDisplay().typeColour(1)).toBe('#00ff00');
  });
});
