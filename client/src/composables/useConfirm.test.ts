import { describe, expect, it } from 'vitest';
import { useConfirm } from './useConfirm';

describe('useConfirm', () => {
  it('closes the dialog and answers no when dismissed', async () => {
    const { confirm, dismiss, visible } = useConfirm();
    const answer = confirm('Sure?');

    dismiss();

    await expect(answer).resolves.toBe(false);
    expect(visible.value).toBe(false);
  });
});
