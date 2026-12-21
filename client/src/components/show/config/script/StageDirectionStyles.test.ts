import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { shallowMount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { toast } from '@/js/toast';
import { useScriptStore } from '@/stores/script';
import StageDirectionStyles from './StageDirectionStyles.vue';

vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

const item = {
  id: 7,
  script_id: 3,
  description: 'Whisper',
  bold: true,
  italic: false,
  underline: true,
  text_format: 'upper',
  text_colour: '#112233',
  enable_background_colour: true,
  background_colour: '#445566',
};

let wrapper: ReturnType<typeof shallowMount> | null = null;

function mountComponent() {
  wrapper = shallowMount(StageDirectionStyles);
  return wrapper.vm as unknown as { importStyle: (i: typeof item) => Promise<void> };
}

describe('StageDirectionStyles importStyle', () => {
  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
  });

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    vi.spyOn(useScriptStore(), 'getStageDirectionStyles').mockResolvedValue(undefined);
  });

  it('sends camelCase field names the server reads', async () => {
    const add = vi.spyOn(useScriptStore(), 'addStageDirectionStyle').mockResolvedValue(true);
    await mountComponent().importStyle(item);

    expect(add).toHaveBeenCalledWith({
      description: 'Whisper',
      bold: true,
      italic: false,
      underline: true,
      textFormat: 'upper',
      textColour: '#112233',
      enableBackgroundColour: true,
      backgroundColour: '#445566',
    });
    expect(toast.success).toHaveBeenCalledWith('Imported "Whisper"');
  });

  it('does not show a success toast when the add fails', async () => {
    vi.spyOn(useScriptStore(), 'addStageDirectionStyle').mockResolvedValue(false);
    await mountComponent().importStyle(item);

    expect(toast.success).not.toHaveBeenCalled();
  });

  it.each([
    ['onSubmitNew', 'addStageDirectionStyle', 'newModal', 'newForm'],
    ['onSubmitEdit', 'updateStageDirectionStyle', 'editModal', 'editForm'],
  ] as const)(
    '%s keeps the modal open when the save fails',
    async (submit, action, modal, form) => {
      const save = vi.spyOn(useScriptStore(), action).mockResolvedValue(false);
      mountComponent();
      const vm = wrapper!.vm as any;
      const hide = vi.fn();
      // Set hide on whatever the template ref holds: replacing the ref is undone by a re-render.
      vm[modal].hide = hide;
      vm[form].description = 'Aside';

      await vm[submit]();
      expect(save).toHaveBeenCalled();
      expect(hide).not.toHaveBeenCalled();

      save.mockResolvedValue(true);
      await vm[submit]();
      expect(hide).toHaveBeenCalled();
    }
  );
});
