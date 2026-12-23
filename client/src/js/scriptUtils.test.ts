import { describe, it, expect } from 'vitest';
import { sameCuts } from './scriptUtils';

describe('sameCuts', () => {
  it('ignores the order of the cuts', () => {
    expect(sameCuts([1, 2], [2, 1])).toBe(true);
    expect(sameCuts([], [])).toBe(true);
  });

  it('sees an added, removed or swapped cut', () => {
    expect(sameCuts([1], [1, 2])).toBe(false);
    expect(sameCuts([1, 2], [1])).toBe(false);
    expect(sameCuts([1, 2], [1, 3])).toBe(false);
  });
});
