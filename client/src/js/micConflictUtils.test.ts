import { describe, it, expect } from 'vitest';
import { buildSceneGraph } from './micConflictUtils';
import { loopedActs, loopedScenes } from './chainTestUtils';

describe('buildSceneGraph', () => {
  it('lists each scene once when the act and scene chains loop', () => {
    const acts = loopedActs();
    acts[0].first_scene = 11;

    const graph = buildSceneGraph(loopedScenes(), acts, { first_act_id: 1 });

    expect(graph.map((node) => node.sceneId)).toEqual([11, 12, 13]);
  });
});
