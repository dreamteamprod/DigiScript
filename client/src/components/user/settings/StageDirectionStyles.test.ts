/* eslint-disable vue/one-component-per-file -- small local stubs */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { defineComponent } from 'vue';
import StageDirectionStyles from './StageDirectionStyles.vue';
import { useSystemStore } from '@/stores/system';
import { useUserStore } from '@/stores/user';
import type { Show } from '@/types/api/show';
import type { StageDirectionStyle } from '@/types/api/script';

const BModalStub = defineComponent({
  name: 'BModal',
  props: { title: { type: String, default: '' } },
  emits: ['ok', 'show', 'hidden'],
  methods: { show() {}, hide() {} },
  template: '<div><slot /></div>',
});

const BFormSelectStub = defineComponent({
  name: 'BFormSelect',
  emits: ['update:modelValue'],
  template: '<select />',
});

// The style endpoint only requires a text format and colour, so a style created
// through the API can hold null in every other column.
const sparseStyle: StageDirectionStyle = {
  id: 7,
  script_id: 1,
  description: 'Sparse',
  bold: null,
  italic: null,
  underline: null,
  text_format: 'default',
  text_colour: '#ff0000',
  enable_background_colour: null,
  background_colour: null,
};

describe('StageDirectionStyles (user settings)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ styles: [sparseStyle], overrides: [] }),
      })
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('adds an override with no nulls for a style with unset fields', async () => {
    useSystemStore().currentShow = { id: 1 } as Show;
    const addOverride = vi
      .spyOn(useUserStore(), 'addStageDirectionStyleOverride')
      .mockResolvedValue(true);
    const wrapper = mount(StageDirectionStyles, {
      global: { stubs: { BModal: BModalStub, BFormSelect: BFormSelectStub } },
    });
    await flushPromises();

    const modals = wrapper.findAllComponents(BModalStub);
    const [selectModal, newModal] = modals.filter((m) => m.props('title') === 'Add New Override');
    selectModal.findComponent(BFormSelectStub).vm.$emit('update:modelValue', sparseStyle.id);
    selectModal.vm.$emit('ok');
    newModal.vm.$emit('ok', { preventDefault() {} });
    await flushPromises();

    expect(addOverride).toHaveBeenCalledWith({
      styleId: sparseStyle.id,
      bold: false,
      italic: false,
      underline: false,
      textFormat: 'default',
      textColour: '#ff0000',
      enableBackgroundColour: false,
      backgroundColour: '#000000',
    });
  });
});
