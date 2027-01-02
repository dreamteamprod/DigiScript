import { describe, it, expect, vi, afterEach } from 'vitest';
import log from 'loglevel';
import { walkChain } from './chainUtils';

describe('walkChain', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  const entries = [{ id: 1 }, { id: 2 }];

  it('warns when the chain loops', () => {
    const warn = vi.spyOn(log, 'warn').mockImplementation(() => {});

    walkChain(entries[0], (entry) => entries[entry.id % 2]);

    expect(warn).toHaveBeenCalledWith('Loop in act/scene chain at id 1');
  });

  it('says nothing about a chain which ends', () => {
    const warn = vi.spyOn(log, 'warn').mockImplementation(() => {});

    walkChain(entries[0], (entry) => entries[entry.id]);

    expect(warn).not.toHaveBeenCalled();
  });
});
