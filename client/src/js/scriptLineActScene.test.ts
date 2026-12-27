import { describe, it, expect } from 'vitest';
import { computeValidActs, computeValidScenes } from './scriptLineActScene';
import { loopedActs, loopedScenes } from './chainTestUtils';

const ids = (entries: { id: number }[]) => entries.map((e) => e.id);

describe('computeValidActs', () => {
  it('stops at the act of the next line', () => {
    const next = { act_id: 2, scene_id: null };

    expect(ids(computeValidActs(loopedActs(), null, next))).toEqual([1, 2]);
  });

  it('lists each act once when the chain loops', () => {
    expect(ids(computeValidActs(loopedActs(), null, null))).toEqual([1, 2, 3]);
  });
});

describe('computeValidScenes', () => {
  it('stops at the scene of the next line', () => {
    const next = { act_id: 1, scene_id: 12 };

    expect(ids(computeValidScenes(loopedScenes(), 1, null, next))).toEqual([11, 12]);
  });

  it('lists each scene once when the chain loops', () => {
    expect(ids(computeValidScenes(loopedScenes(), 1, null, null))).toEqual([11, 12, 13]);
  });
});
