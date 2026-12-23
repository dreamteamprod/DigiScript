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

/** Whether a handler says it saves nothing, and doesn't look as if it does. */
function savesNothing(source: string, name: string): boolean {
  const body = functionBody(source, name);
  return /\/\/ Saves nothing/.test(body) && !/Store\.|\bfetch\(|\bsave\w*\(/.test(body);
}

/**
 * The modals which bind @ok.prevent. One that only changes what is on screen has nothing to wait
 * for, so the rules for saving don't apply to it.
 */
function savingModals(source: string): string[] {
  return [...source.matchAll(/<BModal\b[\s\S]*?<\/BModal>/g)]
    .map(([modal]) => modal)
    .filter((modal) => {
      if (!modal.includes('@ok.prevent=')) return false;
      const ok = /@ok\.prevent="(\w+)"/.exec(modal)?.[1];
      return ok === undefined || !savesNothing(source, ok);
    });
}

function saveNames(source: string) {
  return [...source.matchAll(/const \{([^}]*)\} = useModalSave\(/g)].map(([, names]) => {
    const alias = (key: string) => new RegExp(`\\b${key}: (\\w+)`).exec(names)?.[1] ?? key;
    return { save: alias('save'), locked: alias('locked'), dismiss: alias('dismiss') };
  });
}

/** Modals with their own footer buttons save from @click instead: the names of those handlers. */
function clickSaves(source: string, modal: string): string[] {
  const saves = saveNames(source);
  return [...modal.matchAll(/@click="(\w+)"/g)]
    .map(([, name]) => name)
    .filter((name) => saves.some(({ save }) => functionBody(source, name).includes(`${save}(`)));
}

/** @hide handlers of useModalSave modals which would reset the form as soon as OK is pressed. */
function unguardedResets(source: string): string[] {
  if (!source.includes('useModalSave(')) return [];
  return savingModals(source)
    .flatMap((modal) => [...modal.matchAll(/@hide="(\w+)"/g)].map(([, name]) => name))
    .filter((name) => {
      // The guard only helps as the first thing the handler does.
      return !/^function \w+\([^)]*\)[^{]*\{\s*if \(isPreventedOk\(\w+\)\) return;/.test(
        functionBody(source, name)
      );
    });
}

/** Fields of a useModalSave modal which stay editable after their data has been sent. */
function unlockedFields(source: string): string[] {
  if (!source.includes('useModalSave(')) return [];
  const clickSaving = [...source.matchAll(/<BModal\b[\s\S]*?<\/BModal>/g)]
    .map(([modal]) => modal)
    .filter((modal) => clickSaves(source, modal).length > 0);
  return [...new Set([...savingModals(source), ...clickSaving])].flatMap((modal) => {
    const outsideFieldsets = modal.replace(
      /<fieldset :disabled="locked\w+"[\s\S]*?<\/fieldset>/g,
      ''
    );
    return [
      ...(outsideFieldsets.match(
        /<(BForm(?!Group\b|InvalidFeedback\b|ValidFeedback\b|Text\b|Row\b)\w+|input|select|textarea)\b/g
      ) ?? []),
      ...[...modal.matchAll(/<VueMultiselect\b[\s\S]*?\/>/g)]
        .filter(([select]) => !select.includes(':disabled="locked'))
        .map(() => '<VueMultiselect'),
    ];
  });
}

/**
 * Modals whose lock, OK handler and @hide handler don't all belong to the same useModalSave, or
 * which share one with another modal.
 */
function miswiredModals(source: string): string[] {
  const saves = saveNames(source);
  if (saves.length === 0) return [];
  const used: string[] = [];
  const owner = (handler: string) =>
    saves.find(({ save }) => functionBody(source, handler).includes(`${save}(`));
  const mistakes = [...source.matchAll(/<BModal\b[\s\S]*?<\/BModal>/g)].flatMap(([modal]) => {
    const ok = /@ok\.prevent="(\w+)"/.exec(modal)?.[1];
    const saving = savingModals(modal).length > 0 && !(ok && savesNothing(source, ok));
    const clicked = clickSaves(source, modal);
    const handlers = [...(saving ? [ok ?? 'an inline handler'] : []), ...clicked];
    if (handlers.length === 0) return [];
    const hide = /@hid(?:e|den)="(\w+)"/.exec(modal)?.[1] ?? 'noHideHandler';
    // Several handlers in one modal may share a save, which counts once for it
    const owners = new Map(handlers.map((handler) => [owner(handler), handler]));
    const locks = [...modal.matchAll(/:disabled="(locked\w*)/g)].map(([, flag]) => flag);
    return [...owners].flatMap(([own, handler]) => {
      if (!own) return [`${handler} saves through no useModalSave`];
      used.push(own.save);
      // The hide handler may reset the form through another function
      const hidden = functionBody(source, hide);
      const resets = [
        hidden,
        ...[...hidden.matchAll(/\b(reset\w+)\(/g)].map(([, name]) => functionBody(source, name)),
      ];
      return [
        ...(resets.some((body) => body.includes(`${own.dismiss}()`))
          ? []
          : [`${handler}: @hide does not call ${own.dismiss}`]),
        ...(locks.includes(own.locked) &&
        locks.every((flag) => [...owners.keys()].some((other) => other?.locked === flag))
          ? []
          : [`${handler}: fields are not locked by ${own.locked}`]),
      ];
    });
  });
  const shared = saves
    .filter(({ save }) => used.filter((name) => name === save).length !== 1)
    .map(({ save }) => `${save} is not used by exactly one modal`);
  return [...mistakes, ...shared];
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

  it('wires each modal to its own save, lock and dismiss', () => {
    expect(offenders(miswiredModals)).toEqual([]);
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

  it('accepts fields inside a locked fieldset, and flags other kinds of field', () => {
    const modal = (body: string) =>
      `const x = useModalSave('x'); <BModal @ok.prevent="onOk">${body}</BModal>`;

    expect(
      unlockedFields(modal('<fieldset :disabled="lockedA"><BFormInput /><input /></fieldset>'))
    ).toEqual([]);
    expect(unlockedFields(modal('<BFormGroup><BFormRadioGroup /><input /></BFormGroup>'))).toEqual([
      '<BFormRadioGroup',
      '<input',
    ]);
  });

  it('exempts a modal only if its handler says it saves nothing', () => {
    const fixture = (comment: string) =>
      [
        "const x = useModalSave('x');",
        '<BModal @ok.prevent="onOk"><BFormInput /></BModal>',
        'function onOk() {',
        comment,
        '}',
      ].join('\n');

    expect(unlockedFields(fixture('  // Saves nothing'))).toEqual([]);
    expect(unlockedFields(fixture('  show();'))).toEqual(['<BFormInput']);
  });

  it('does not exempt a handler which says it saves nothing but calls a store', () => {
    const fixture = [
      "const x = useModalSave('x');",
      '<BModal @ok.prevent="onOk"><BFormInput /></BModal>',
      'function onOk() {',
      '  // Saves nothing',
      '  showStore.addThing();',
      '}',
    ].join('\n');

    expect(unlockedFields(fixture)).toEqual(['<BFormInput']);
  });

  it('flags an inline OK handler', () => {
    const fixture = [
      "const { save: saveA } = useModalSave('a');",
      '<BModal @ok.prevent="save()"><BFormInput /></BModal>',
    ].join('\n');

    expect(unlockedFields(fixture)).toEqual(['<BFormInput']);
    expect(miswiredModals(fixture)).toContain('an inline handler saves through no useModalSave');
  });

  it('flags an unlocked field in a modal which saves from a footer button', () => {
    const fixture = [
      "const { save: saveA } = useModalSave('a');",
      '<BModal><BFormInput /><BButton @click="onAdd" /></BModal>',
      'function onAdd() {',
      '  saveA();',
      '}',
    ].join('\n');

    expect(unlockedFields(fixture)).toEqual(['<BFormInput']);
  });

  it('counts one save shared by the footer buttons of a modal once', () => {
    const fixture = [
      "const { locked: lockedA, save: saveA, dismiss: dismissA } = useModalSave('a');",
      '<BModal @hidden="onHidden"><fieldset :disabled="lockedA"></fieldset>',
      '<BButton @click="onOne" /><BButton @click="onTwo" /></BModal>',
      'function onOne() {',
      '  saveA();',
      '}',
      'function onTwo() {',
      '  saveA();',
      '}',
      'function onHidden() {',
      '  resetForm();',
      '}',
      'function resetForm() {',
      '  dismissA();',
      '}',
    ].join('\n');

    expect(miswiredModals(fixture)).toEqual([]);
  });

  it('flags a modal wired to the lock or dismiss of another', () => {
    const modal = (ok: string, hide: string, lock: string) =>
      `<BModal @hide="${hide}" @ok.prevent="${ok}"><fieldset :disabled="${lock}"></fieldset></BModal>`;
    const script = [
      "const { locked: lockedA, save: saveA, dismiss: dismissA } = useModalSave('a');",
      "const { locked: lockedB, save: saveB, dismiss: dismissB } = useModalSave('b');",
      'function onA() {',
      '  saveA();',
      '}',
      'function onB() {',
      '  saveB();',
      '}',
      'function resetA() {',
      '  dismissA();',
      '}',
      'function resetB() {',
      '  dismissB();',
      '}',
    ];
    const check = (...modals: string[]) => miswiredModals([...modals, ...script].join('\n'));

    expect(check(modal('onA', 'resetA', 'lockedA'), modal('onB', 'resetB', 'lockedB'))).toEqual([]);
    expect(check(modal('onA', 'resetA', 'lockedB'), modal('onB', 'resetB', 'lockedA'))).toEqual([
      'onA: fields are not locked by lockedA',
      'onB: fields are not locked by lockedB',
    ]);
    expect(check(modal('onA', 'resetB', 'lockedA'), modal('onB', 'resetB', 'lockedB'))).toEqual([
      'onA: @hide does not call dismissA',
    ]);
    expect(check(modal('onA', 'resetA', 'lockedA'), modal('onA', 'resetA', 'lockedA'))).toEqual([
      'saveA is not used by exactly one modal',
      'saveB is not used by exactly one modal',
    ]);
  });

  it('flags a guard that is not the first statement', () => {
    const fixture = [
      "const x = useModalSave('x');",
      '<BModal @hide="reset" @ok.prevent="onOk"></BModal>',
      'function reset(event) {',
      '  if (open) {',
      '    if (isPreventedOk(event)) return;',
      '  }',
      '}',
    ].join('\n');

    expect(unguardedResets(fixture)).toEqual(['reset']);
  });
});
