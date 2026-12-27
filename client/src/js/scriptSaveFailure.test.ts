import { describe, expect, it } from 'vitest';
import { describeSaveFailure, isRejectedSave, saveFailureFallback } from './scriptSaveFailure';

describe('isRejectedSave', () => {
  it.each([400, 401, 403, 404, 409])('treats %i as a rejection', (status) => {
    expect(isRejectedSave(status)).toBe(true);
  });

  it.each([null, 408, 429, 500, 503])('treats %s as worth retrying', (status) => {
    expect(isRejectedSave(status)).toBe(false);
  });
});

describe('saveFailureFallback', () => {
  it('names the status it has no better explanation for', () => {
    expect(saveFailureFallback(502)).toBe('The server reported an error (502)');
  });
});

describe('describeSaveFailure', () => {
  it('lists several pages, with one full stop after the server message', () => {
    const text = describeSaveFailure({
      page: 3,
      status: 400,
      message: 'Line has no parts.',
      saved: [1, 2],
      unsaved: [4, 5, 7],
    });

    expect(text).toBe(
      'Page 3 was not saved: Line has no parts. Pages 1 and 2 were saved. ' +
        'Pages 4, 5 and 7 still have unsaved changes. Your changes are still in the editor, ' +
        'but saving will keep failing until this is resolved. Reloading would discard them.'
    );
  });

  it('asks for a check before saving again when the result is unknown', () => {
    const text = describeSaveFailure({ page: 1, status: null, saved: [], unsaved: [] });

    expect(text).toBe(
      'Could not reach the server while saving page 1, so it may or may not have been saved. ' +
        'Your changes are still in the editor. Check the saved script before saving again, ' +
        'for example in a new tab, or lines could be added twice.'
    );
  });

  it('suggests trying again when that can help', () => {
    const text = describeSaveFailure({
      page: 1,
      status: 500,
      message: 'The server reported an error (500)',
      saved: [],
      unsaved: [],
    });

    expect(text).toBe(
      'Page 1 was not saved: The server reported an error (500). ' +
        'Your changes are still in the editor, so try saving again.'
    );
  });
});
