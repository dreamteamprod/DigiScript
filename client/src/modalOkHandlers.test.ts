import { describe, it, expect } from 'vitest';

// A BModal closes as soon as OK is pressed unless the event is prevented synchronously. A handler
// that awaits a save and then calls hide() would by then be closing (and resetting) a modal the
// user may have reopened, so it must be bound with @ok.prevent.

const components = import.meta.glob<string>('./**/*.vue', {
  query: '?raw',
  import: 'default',
  eager: true,
});

function functionBody(source: string, name: string): string {
  return new RegExp(`function ${name}\\b[\\s\\S]*?\\n}`).exec(source)?.[0] ?? '';
}

/** Names of handlers bound with a plain @ok which hide a modal once a save has finished. */
function lateHidingHandlers(source: string): string[] {
  return [...source.matchAll(/@ok="(\w+)"/g)]
    .map(([, name]) => name)
    .filter((name) => {
      const body = functionBody(source, name);
      const saveStarts = body.search(/\bawait |\bsave[A-Z]\w*\(/);
      return saveStarts !== -1 && body.indexOf('.hide()', saveStarts) !== -1;
    });
}

/** @hide handlers of useModalSave modals which would reset the form as soon as OK is pressed. */
function unguardedResets(source: string): string[] {
  if (!source.includes('useModalSave(')) return [];
  return [...source.matchAll(/<BModal\b[\s\S]*?<\/BModal>/g)]
    .filter(([modal]) => modal.includes('@ok.prevent='))
    .flatMap(([modal]) => [...modal.matchAll(/@hide="(\w+)"/g)].map(([, name]) => name))
    .filter((name) => {
      // The guard only helps as the first thing the handler does.
      return !/\{\s*if \(isPreventedOk\(\w+\)\) return;/.test(functionBody(source, name));
    });
}

/** Fields of a useModalSave modal which stay editable after their data has been sent. */
function unlockedFields(source: string): string[] {
  if (!source.includes('useModalSave(')) return [];
  return [...source.matchAll(/<BModal\b[\s\S]*?<\/BModal>/g)]
    .filter(([modal]) => modal.includes('@ok.prevent='))
    .flatMap(([modal]) => {
      const outsideFieldsets = modal.replace(
        /<fieldset :disabled="locked\w+"[\s\S]*?<\/fieldset>/g,
        ''
      );
      return [
        ...(outsideFieldsets.match(/<BForm(Input|Select|Checkbox|Textarea)\b/g) ?? []),
        ...[...modal.matchAll(/<VueMultiselect\b[\s\S]*?\/>/g)]
          .filter(([select]) => !select.includes(':disabled="locked'))
          .map(() => '<VueMultiselect'),
      ];
    });
}

function offenders(find: (source: string) => string[]): string[] {
  return Object.entries(components).flatMap(([path, source]) =>
    find(source).map((name) => `${path}: ${name}`)
  );
}

describe('modal OK handlers', () => {
  it('keeps the modal open while a handler that hides it later is still running', () => {
    expect(Object.keys(components).length).toBeGreaterThan(0);
    expect(offenders(lateHidingHandlers)).toEqual([]);
  });

  it('does not reset a form on the hide that an OK press emits', () => {
    expect(offenders(unguardedResets)).toEqual([]);
  });

  it('locks every field while its data is being saved', () => {
    expect(offenders(unlockedFields)).toEqual([]);
  });

  // So that an edit to the scans can't leave them matching nothing.
  it('flags the mistakes it is looking for', () => {
    const fixture = [
      '<BModal @hide="resetForm" @ok.prevent="onOk"></BModal>',
      '<BModal @ok="onLate"></BModal>',
      '<BModal @hide="resetLate" @ok.prevent="onOk"><BFormInput /><VueMultiselect /></BModal>',
      'function resetLate(event) {',
      '  form.value = {};',
      '  if (isPreventedOk(event)) return;',
      '}',
      "const { save: saveThing } = useModalSave('thing');",
      'function resetForm(): void {',
      '  form.value = {};',
      '}',
      'async function onLate(): Promise<void> {',
      '  return saveThing(write, () => modal.value?.hide());',
      '}',
    ].join('\n');

    expect(lateHidingHandlers(fixture)).toEqual(['onLate']);
    expect(unguardedResets(fixture)).toEqual(['resetForm', 'resetLate']);
    expect(unlockedFields(fixture)).toEqual(['<BFormInput', '<VueMultiselect']);
  });
});
