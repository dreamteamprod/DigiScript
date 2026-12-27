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

// The style endpoint accepts null in these columns, so a style created through
// the API can hold them.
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
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const unsetFieldDefaults = {
    bold: false,
    italic: false,
    underline: false,
    textFormat: 'default',
    textColour: '#ff0000',
    enableBackgroundColour: false,
    backgroundColour: '#000000',
  };

  it.each([
    { name: 'unset fields', style: sparseStyle, expected: unsetFieldDefaults },
    {
      name: 'every field set',
      style: {
        ...sparseStyle,
        bold: true,
        italic: false,
        underline: true,
        text_format: 'upper',
        enable_background_colour: true,
        background_colour: '#123456',
      },
      expected: {
        bold: true,
        italic: false,
        underline: true,
        textFormat: 'upper',
        textColour: '#ff0000',
        enableBackgroundColour: true,
        backgroundColour: '#123456',
      },
    },
    {
      name: 'italic and an empty background colour',
      style: { ...sparseStyle, italic: true, background_colour: '' },
      expected: { ...unsetFieldDefaults, italic: true },
    },
  ])('copies a style with $name into a new override', async ({ style, expected }) => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ styles: [style], overrides: [] }),
      })
    );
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
    selectModal.findComponent(BFormSelectStub).vm.$emit('update:modelValue', style.id);
    selectModal.vm.$emit('ok');
    newModal.vm.$emit('ok', { preventDefault() {} });
    await flushPromises();

    expect(addOverride).toHaveBeenCalledWith({ styleId: style.id, ...expected });
  });

  async function mountDefaultModal(userSettings: Record<string, unknown>) {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);
    useUserStore().userSettings = userSettings;
    const wrapper = mount(StageDirectionStyles, { global: { stubs: { BModal: BModalStub } } });
    await flushPromises();
    const modal = wrapper
      .findAllComponents(BModalStub)
      .find((m) => m.props('title') === 'Customise Default Stage Direction Style')!;
    const open = () => modal.vm.$emit('show');
    const ok = async () => {
      modal.vm.$emit('ok', { preventDefault() {} });
      await flushPromises();
    };
    const sentBodies = () =>
      fetchMock.mock.calls
        .filter(([, init]) => init?.method === 'PATCH')
        .map(([, init]) => JSON.parse(init.body as string));
    return { wrapper, modal, open, ok, sentBodies };
  }

  type Vm = { defaultFormState: { backgroundColour: string; enableTextColour: boolean } };

  const colours = {
    default_sd_background_colour: '#111111',
    default_sd_text_colour: '#222222',
  };

  it('does not overwrite stored colours when the settings have not loaded', async () => {
    const { wrapper, open, ok, sentBodies } = await mountDefaultModal({});

    open();
    await ok();

    expect(sentBodies()).toEqual([]);
    expect(wrapper.text()).toContain('Your settings could not be loaded');
  });

  it('sends nothing when the default style is not changed', async () => {
    const { open, ok, sentBodies } = await mountDefaultModal({
      default_sd_background_colour: null,
      default_sd_text_colour: null,
    });

    open();
    await ok();

    expect(sentBodies()).toEqual([]);
  });

  it('sends only the colour which was changed', async () => {
    const { wrapper, open, ok, sentBodies } = await mountDefaultModal(colours);

    open();
    await flushPromises();
    (wrapper.vm as unknown as Vm).defaultFormState.backgroundColour = '#333333';
    await ok();

    expect(sentBodies()).toEqual([{ default_sd_background_colour: '#333333' }]);
  });

  it('clears the text colour when its override is turned off', async () => {
    const { wrapper, open, ok, sentBodies } = await mountDefaultModal(colours);

    open();
    (wrapper.vm as unknown as Vm).defaultFormState.enableTextColour = false;
    await ok();

    expect(sentBodies()).toEqual([{ default_sd_text_colour: null }]);
  });
});
