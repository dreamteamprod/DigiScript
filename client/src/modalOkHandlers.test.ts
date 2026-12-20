import { describe, it, expect } from 'vitest';

// A BModal closes as soon as OK is pressed unless the event is prevented synchronously. A handler
// that awaits a save and then calls hide() would by then be closing (and resetting) a modal the
// user may have reopened, so it must be bound with @ok.prevent.

const components = import.meta.glob<string>('./**/*.vue', {
  query: '?raw',
  import: 'default',
  eager: true,
});

/** Names of handlers bound with a plain @ok which hide a modal after awaiting something. */
function lateHidingHandlers(source: string): string[] {
  return [...source.matchAll(/@ok="(\w+)"/g)]
    .map(([, name]) => name)
    .filter((name) => {
      const body = new RegExp(`async function ${name}\\b[\\s\\S]*?\\n}`).exec(source)?.[0] ?? '';
      const firstAwait = body.indexOf('await ');
      return firstAwait !== -1 && body.indexOf('.hide()', firstAwait) !== -1;
    });
}

describe('modal OK handlers', () => {
  it('keeps the modal open while a handler that hides it later is still running', () => {
    const offenders = Object.entries(components).flatMap(([path, source]) =>
      lateHidingHandlers(source).map((name) => `${path}: ${name}`)
    );

    expect(Object.keys(components).length).toBeGreaterThan(0);
    expect(offenders).toEqual([]);
  });
});
