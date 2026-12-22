import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { sendWrite, type Write } from './sendWrite';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

const write: Write = {
  url: '/thing',
  method: 'POST',
  body: { name: 'A' },
  success: 'Added!',
  failure: 'Unable to add',
};

describe('sendWrite', () => {
  const fetchMock = vi.fn();
  const loaded = () => Promise.resolve(true);
  const notLoaded = () => Promise.resolve(false);

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockResolvedValue(new Response('{}', { status: 200 }));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetAllMocks();
  });

  it('sends the body as JSON, reloads, and reports success', async () => {
    const reload = vi.fn(loaded);

    await expect(sendWrite(write, reload)).resolves.toBe(true);

    expect(fetchMock).toHaveBeenCalledWith('/thing', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{"name":"A"}',
    });
    expect(reload).toHaveBeenCalledOnce();
    expect(toast.success).toHaveBeenCalledWith('Added!');
    expect(toast.warning).not.toHaveBeenCalled();
  });

  it.each([
    ['{"message":"Name already taken"}', 'Name already taken'],
    ['<html>Bad gateway</html>', 'Unable to add'],
  ])('resolves false and does not reload for a rejected write (%s)', async (body, shown) => {
    fetchMock.mockResolvedValue(new Response(body, { status: 400 }));
    const reload = vi.fn(loaded);

    await expect(sendWrite(write, reload)).resolves.toBe(false);

    expect(toast.error).toHaveBeenCalledWith(shown);
    expect(toast.success).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
  });

  it.each([
    ['resolves false', notLoaded],
    ['rejects', () => Promise.reject(new TypeError('Failed to fetch'))],
  ])('still succeeds, with one warning, when a reload %s', async (_, reload) => {
    await expect(sendWrite(write, reload, notLoaded)).resolves.toBe(true);

    expect(toast.success).toHaveBeenCalledWith('Added!');
    expect(toast.warning).toHaveBeenCalledExactlyOnceWith(
      'Your change was saved, but the list could not be refreshed'
    );
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('rejects when the server cannot be reached', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));

    await expect(sendWrite(write)).rejects.toThrow('Failed to fetch');

    expect(toast.success).not.toHaveBeenCalled();
  });
});
