import { beforeEach, describe, expect, it } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { usePreviousAct } from './usePreviousAct';
import {
  ACTS_WITH_INTERVAL,
  baseProps,
  cutWalkProps,
  makeAct,
  makeLine,
} from '@/components/show/live/liveViewerTestUtils';

describe('usePreviousAct', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('names the act just ended and needs a banner when it has an interval', () => {
    const { previousAct, previousActLabel, needsIntervalBanner } = usePreviousAct(baseProps());
    expect(previousAct.value?.id).toBe(1);
    expect(previousActLabel.value).toBe('Act 1');
    expect(needsIntervalBanner.value).toBe(true);
  });

  it('skips fully cut lines across a page boundary', () => {
    const props = baseProps(
      cutWalkProps(
        [
          makeLine(1, 1, 'Act 1 line', 1),
          makeLine(2, 2, 'Cut line', 2),
          makeLine(3, 2, 'Current line', 2),
        ],
        [2]
      )
    );
    const { previousAct, needsIntervalBanner } = usePreviousAct(props);
    expect(previousAct.value?.id).toBe(1);
    expect(needsIntervalBanner.value).toBe(true);
  });

  it('needs no banner when the cut lines reach the start of the script', () => {
    const props = baseProps(
      cutWalkProps([makeLine(1, 1, 'Cut line'), makeLine(2, 2, 'Current line')], [1])
    );
    const { previousAct, needsIntervalBanner } = usePreviousAct(props);
    expect(previousAct.value).toBeNull();
    expect(needsIntervalBanner.value).toBe(false);
  });

  it('needs no banner when the walk lands back in the current act', () => {
    // Both acts have an interval, so only the same-act check can rule the banner out.
    const props = baseProps({
      ...cutWalkProps(
        [makeLine(1, 2, 'Act 2 line'), makeLine(2, 2, 'Cut line'), makeLine(3, 2, 'Current line')],
        [2]
      ),
      acts: [makeAct(1, true), makeAct(2, true)],
    });
    expect(usePreviousAct(props).needsIntervalBanner.value).toBe(false);
  });

  it('needs no banner when there is no previous line', () => {
    const props = baseProps({ previousLine: null });
    expect(usePreviousAct(props).needsIntervalBanner.value).toBe(false);
  });

  it('needs no banner when the previous act is missing from acts', () => {
    const props = baseProps({ acts: ACTS_WITH_INTERVAL.filter((a) => a.id !== 1) });
    const { previousAct, previousActLabel, needsIntervalBanner } = usePreviousAct(props);
    expect(previousAct.value).toBeNull();
    expect(previousActLabel.value).toBeNull();
    expect(needsIntervalBanner.value).toBe(false);
  });
});
