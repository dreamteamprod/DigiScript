/* eslint-disable vue/one-component-per-file -- small inline stubs */
import { afterEach, describe, it, expect, beforeEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, mount } from '@vue/test-utils';
import { defineComponent, h } from 'vue';
import CueGroupForm from './CueGroupForm.vue';
import { passthrough } from '@/components/show/config/script/testStubs';

// The live view's add-cue dialog uses this form. Its range box ("5 > 10") shares its parsing
// with the Script Cues group card, so these pin that it still behaves as it did.

enableAutoUnmount(afterEach);

const InputStub = defineComponent({
  props: {
    modelValue: { type: String, default: '' },
    placeholder: { type: String, default: '' },
  },
  emits: ['update:modelValue'],
  setup(props, { emit, attrs }) {
    return () =>
      h('input', {
        value: props.modelValue,
        placeholder: props.placeholder,
        onInput: (e: Event) => emit('update:modelValue', (e.target as HTMLInputElement).value),
        onKeyup: attrs.onKeyup as never,
      });
  },
});

const ButtonStub = defineComponent({
  props: { disabled: { type: Boolean, default: false } },
  setup(props, { slots }) {
    return () => h('button', { type: 'button', disabled: props.disabled }, slots.default?.());
  },
});

function mountForm() {
  return mount(CueGroupForm, {
    props: { cueTypeOptions: [{ value: 1, text: 'LX: Lighting' }] },
    global: {
      stubs: {
        BFormGroup: passthrough('div'),
        BInputGroup: passthrough('div'),
        BFormInput: InputStub,
        BButton: ButtonStub,
        BFormSelect: true,
        BFormInvalidFeedback: true,
        IMdiDragVertical: true,
        IMdiChevronUp: true,
        IMdiChevronDown: true,
        IMdiClose: true,
        IMdiPlusBox: true,
      },
    },
  });
}

type Wrapper = ReturnType<typeof mountForm>;

// Found by attribute in code, as a ">" in a CSS attribute selector is read as a combinator.
const rangeBox = (w: Wrapper) =>
  w.findAll('input').find((i) => i.attributes('placeholder') === '1 > 100')!;
const addRangeButton = (w: Wrapper) =>
  w.findAll('button').find((b) => b.text().trim() === 'Add Range')!;
const idents = (w: Wrapper) =>
  w.findAll('.cue-row input').map((i) => (i.element as HTMLInputElement).value);

async function enterRange(w: Wrapper, text: string) {
  await rangeBox(w).setValue(text);
}

describe('CueGroupForm range box (the live view)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('adds the cues of a range, and clears the box', async () => {
    const w = mountForm();
    await enterRange(w, '5 > 8');

    await addRangeButton(w).trigger('click');

    expect(idents(w)).toEqual(['5', '6', '7', '8']);
    expect((rangeBox(w).element as HTMLInputElement).value).toBe('');
  });

  it('adds with Enter in the box', async () => {
    const w = mountForm();
    await enterRange(w, '1 > 3');

    await rangeBox(w).trigger('keyup', { key: 'Enter' });

    expect(idents(w)).toEqual(['1', '2', '3']);
  });

  it('appends a second range to the first', async () => {
    const w = mountForm();
    await enterRange(w, '1 > 2');
    await addRangeButton(w).trigger('click');
    await enterRange(w, '10 > 11');

    await addRangeButton(w).trigger('click');

    expect(idents(w)).toEqual(['1', '2', '10', '11']);
  });

  it('numbers a range written with leading zeros by value, as before', async () => {
    const w = mountForm();
    await enterRange(w, '007 > 009');

    await addRangeButton(w).trigger('click');

    expect(idents(w)).toEqual(['7', '8', '9']);
  });

  it('allows a spaceless range and a single-cue range', async () => {
    const w = mountForm();
    await enterRange(w, '3>3');

    await addRangeButton(w).trigger('click');

    expect(idents(w)).toEqual(['3']);
  });

  it.each([
    ['a reversed range', '8 > 5'],
    ['text', 'abc'],
    ['one end missing', '5 >'],
    ['a decimal', '1.5 > 4'],
    ['a range of more than 10,000 cues', '1 > 10001'],
    ['the wrong separator', '1 - 5'],
  ])('refuses %s: the button is off and Enter adds nothing', async (_what, text) => {
    const w = mountForm();
    await enterRange(w, text);

    expect(addRangeButton(w).attributes('disabled')).toBeDefined();
    await rangeBox(w).trigger('keyup', { key: 'Enter' });

    expect(idents(w)).toEqual([]);
  });
});
