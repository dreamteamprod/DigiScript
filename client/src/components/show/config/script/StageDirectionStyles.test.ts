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
});
