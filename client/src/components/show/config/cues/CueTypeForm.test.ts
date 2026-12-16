import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import CueTypeForm from './CueTypeForm.vue';
import { buttonByText, LX } from './cueTypeTestUtils';
import { useShowStore } from '@/stores/show';

enableAutoUnmount(afterEach);

vi.mock('@/js/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

type Props = InstanceType<typeof CueTypeForm>['$props'];

function mountForm(props: Props = { mode: 'new' }) {
  return mount(CueTypeForm, { props, attachTo: document.body });
}

const prefixInput = (w: ReturnType<typeof mountForm>) =>
  w.find<HTMLInputElement>('input.prefix-input');
const descriptionInput = (w: ReturnType<typeof mountForm>) =>
  w.find<HTMLInputElement>('input[maxlength="100"]');
const saveButton = (w: ReturnType<typeof mountForm>) => buttonByText(w, 'Save Cue Type')!;
const swatch = (w: ReturnType<typeof mountForm>, name: string) =>
  w.find<HTMLButtonElement>(`button.swatch[aria-label="${name}"]`);

describe('CueTypeForm', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  describe('a new cue type', () => {
    it('starts empty, with no colour chosen and Save disabled, and no errors yet', () => {
      const w = mountForm();

      expect(w.find('h5').text()).toBe('New Cue Type');
      expect(prefixInput(w).element.value).toBe('');
      expect(w.findAll('button.swatch[aria-pressed="true"]')).toHaveLength(0);
      expect(saveButton(w).attributes('disabled')).toBeDefined();
      expect(w.text()).not.toContain('Enter a prefix.');
      expect(w.text()).not.toContain('Choose a colour.');
      expect(w.text()).toContain('Choose a prefix and colour to see a preview.');
    });

    it('limits the prefix to 5 characters and the description to 100', () => {
      const w = mountForm();

      expect(prefixInput(w).attributes('maxlength')).toBe('5');
      expect(descriptionInput(w).attributes('maxlength')).toBe('100');
      expect(w.text()).toContain('Prefix (up to 5 characters)');
      expect(w.text()).toContain('Description (optional)');
    });

    it('asks for a prefix once the field has been left, and for a colour once the colours have', async () => {
      const w = mountForm();

      await prefixInput(w).trigger('blur');
      await w.find('fieldset').trigger('focusout');

      expect(w.text()).toContain('Enter a prefix.');
      expect(w.text()).toContain('Choose a colour.');
      expect(prefixInput(w).classes()).toContain('is-invalid');
    });

    it('does not ask for a colour while focus moves between the colour controls', async () => {
      const w = mountForm();
      const picker = w.find('button.other-colour');

      await w.find('fieldset').trigger('focusout', { relatedTarget: picker.element });

      expect(w.text()).not.toContain('Choose a colour.');
    });

    it('treats a prefix of only spaces as missing', async () => {
      const w = mountForm();
      await prefixInput(w).setValue('   ');
      await swatch(w, 'Blue').trigger('click');
      await prefixInput(w).trigger('blur');

      expect(saveButton(w).attributes('disabled')).toBeDefined();
      expect(w.text()).toContain('Enter a prefix.');
    });

    it('enables Save once there is a prefix and a colour, and previews the type', async () => {
      const w = mountForm();
      await prefixInput(w).setValue('FX');
      await swatch(w, 'Blue').trigger('click');

      expect(saveButton(w).attributes('disabled')).toBeUndefined();
      expect(swatch(w, 'Blue').attributes('aria-pressed')).toBe('true');
      const chips = w.findAll('.chip');
      expect(chips.map((c) => c.text())).toEqual(['FX 14', 'FX 15 - FX 26']);
      expect(chips[0].attributes('style')).toContain('background: rgb(37, 99, 201)');
      expect(w.find('.live-preview').text()).toContain('FX');
      expect(w.find('.live-preview').attributes('style')).toContain('color: rgb(37, 99, 201)');
    });

    it('picks readable text for the preview chip, dark on light and light on dark', async () => {
      const w = mountForm();
      await prefixInput(w).setValue('FX');

      await swatch(w, 'Yellow').trigger('click');
      expect(w.find('.chip').attributes('style')).toContain('color: rgb(0, 0, 0)');

      await swatch(w, 'Blue').trigger('click');
      expect(w.find('.chip').attributes('style')).toContain('color: rgb(255, 255, 255)');
    });

    it('starts from a suggestion, with its colour already chosen', () => {
      const w = mountForm({
        mode: 'new',
        prefill: { prefix: 'SND', description: 'Sound', colour: '#2563c9' },
      });

      expect(prefixInput(w).element.value).toBe('SND');
      expect(descriptionInput(w).element.value).toBe('Sound');
      expect(swatch(w, 'Blue').attributes('aria-pressed')).toBe('true');
      expect(saveButton(w).attributes('disabled')).toBeUndefined();
    });

    it('takes a colour from the Other Colour picker and shows it as chosen', async () => {
      const w = mountForm();
      await prefixInput(w).setValue('FX');

      const picker = w.find<HTMLInputElement>('input[type="color"]');
      picker.element.value = '#123456';
      await picker.trigger('input');

      expect(w.find('button.other-colour').attributes('aria-pressed')).toBe('true');
      expect(w.findAll('button.swatch[aria-pressed="true"]')).toHaveLength(0);
      expect(w.find('.chip').attributes('style')).toContain('background: rgb(18, 52, 86)');
      expect(saveButton(w).attributes('disabled')).toBeUndefined();
    });

    it('does not show the user-settings hint', () => {
      expect(mountForm().text()).not.toContain('User Settings');
    });

    it('saves the trimmed values, then reports it is done', async () => {
      const add = vi.spyOn(useShowStore(), 'addCueType').mockResolvedValue(true);
      const w = mountForm();
      await prefixInput(w).setValue(' FX ');
      await descriptionInput(w).setValue(' Effects ');
      await swatch(w, 'Red').trigger('click');

      await w.find('form').trigger('submit');
      await flushPromises();

      expect(add).toHaveBeenCalledWith({
        prefix: 'FX',
        description: 'Effects',
        colour: '#b3261e',
      });
      expect(w.emitted('done')).toHaveLength(1);
    });

    it('disables its controls and Save while the request is in flight, and sends it once', async () => {
      let finish: (ok: boolean) => void = () => {};
      const add = vi.spyOn(useShowStore(), 'addCueType').mockReturnValue(
        new Promise<boolean>((resolve) => {
          finish = resolve;
        })
      );
      const w = mountForm();
      await prefixInput(w).setValue('FX');
      await swatch(w, 'Red').trigger('click');

      await w.find('form').trigger('submit');
      await w.find('form').trigger('submit');

      expect(add).toHaveBeenCalledTimes(1);
      expect(saveButton(w).attributes('disabled')).toBeDefined();
      expect(prefixInput(w).attributes('disabled')).toBeDefined();
      finish(true);
      await flushPromises();
    });

    it('stays open with what was typed, and says so, when saving fails', async () => {
      vi.spyOn(useShowStore(), 'addCueType').mockResolvedValue(false);
      const w = mountForm();
      await prefixInput(w).setValue('FX');
      await descriptionInput(w).setValue('Effects');
      await swatch(w, 'Red').trigger('click');

      await w.find('form').trigger('submit');
      await flushPromises();

      expect(w.emitted('done')).toBeUndefined();
      expect(w.find('[role="alert"]').text()).toContain('could not be saved');
      expect(prefixInput(w).element.value).toBe('FX');
      expect(descriptionInput(w).element.value).toBe('Effects');
      expect(swatch(w, 'Red').attributes('aria-pressed')).toBe('true');
      expect(saveButton(w).attributes('disabled')).toBeUndefined();
    });

    it('does not blame the connection, as a refusal from the server fails the same way', async () => {
      vi.spyOn(useShowStore(), 'addCueType').mockResolvedValue(false);
      const w = mountForm();
      await prefixInput(w).setValue('FX');
      await swatch(w, 'Red').trigger('click');

      await w.find('form').trigger('submit');
      await flushPromises();

      expect(w.find('[role="alert"]').text()).toBe(
        'The cue type could not be saved. Nothing was changed.'
      );
    });

    it('clears the error and tries again when saved again', async () => {
      const add = vi
        .spyOn(useShowStore(), 'addCueType')
        .mockResolvedValueOnce(false)
        .mockResolvedValueOnce(true);
      const w = mountForm();
      await prefixInput(w).setValue('FX');
      await swatch(w, 'Red').trigger('click');
      await w.find('form').trigger('submit');
      await flushPromises();

      await w.find('form').trigger('submit');
      await flushPromises();

      expect(add).toHaveBeenCalledTimes(2);
      expect(w.find('[role="alert"]').exists()).toBe(false);
      expect(w.emitted('done')).toHaveLength(1);
    });

    it('cannot be saved while a show is running, and says why', async () => {
      const add = vi.spyOn(useShowStore(), 'addCueType').mockResolvedValue(true);
      const w = mountForm({ mode: 'new', locked: true });
      await prefixInput(w).setValue('FX');
      await swatch(w, 'Red').trigger('click');

      await w.find('form').trigger('submit');

      expect(saveButton(w).attributes('disabled')).toBeDefined();
      expect(w.find('output').text()).toContain('while a show is running');
      expect(add).not.toHaveBeenCalled();
    });

    it('cancels without asking, whatever has been typed', async () => {
      const w = mountForm();
      await prefixInput(w).setValue('FX');

      await buttonByText(w, 'Cancel')!.trigger('click');

      expect(w.emitted('cancel')).toHaveLength(1);
    });

    it('puts the cursor in the prefix field', async () => {
      const w = mountForm();
      await flushPromises();

      expect(document.activeElement).toBe(prefixInput(w).element);
    });
  });

  describe('editing a cue type', () => {
    it('shows its current values, names the type, and has its own colour chosen', () => {
      const w = mountForm({ mode: 'edit', cueType: LX });

      expect(w.find('h5').text()).toBe('Edit LX');
      expect(prefixInput(w).element.value).toBe('LX');
      expect(descriptionInput(w).element.value).toBe('Lighting');
      expect(swatch(w, 'Yellow').attributes('aria-pressed')).toBe('true');
      expect(w.text()).toContain('Description');
      expect(w.text()).not.toContain('(optional)');
      expect(w.text()).toContain('override this colour for themselves in User Settings');
    });

    it('matches a stored colour to a swatch whatever its case', () => {
      const w = mountForm({ mode: 'edit', cueType: { ...LX, colour: '#FFD23F' } });

      expect(swatch(w, 'Yellow').attributes('aria-pressed')).toBe('true');
      expect(w.find('button.other-colour').attributes('aria-pressed')).toBe('false');
    });

    it('shows a colour that is not a swatch as Other Colour, and keeps it in the picker', () => {
      const w = mountForm({ mode: 'edit', cueType: { ...LX, colour: '#123456' } });

      expect(w.findAll('button.swatch[aria-pressed="true"]')).toHaveLength(0);
      expect(w.find('button.other-colour').attributes('aria-pressed')).toBe('true');
      expect(w.find<HTMLInputElement>('input[type="color"]').element.value).toBe('#123456');
    });

    it('saves the changes against the type being edited', async () => {
      const update = vi.spyOn(useShowStore(), 'updateCueType').mockResolvedValue(true);
      const w = mountForm({ mode: 'edit', cueType: LX });
      await prefixInput(w).setValue('LX2');
      await swatch(w, 'Green').trigger('click');

      await w.find('form').trigger('submit');
      await flushPromises();

      expect(update).toHaveBeenCalledWith({
        id: 1,
        prefix: 'LX2',
        description: 'Lighting',
        colour: '#17744f',
      });
      expect(w.emitted('done')).toHaveLength(1);
    });

    it('does not save when the type being edited has gone', async () => {
      const update = vi.spyOn(useShowStore(), 'updateCueType').mockResolvedValue(true);
      const w = mountForm({ mode: 'edit', cueType: LX });
      await prefixInput(w).setValue('LX2');

      await w.setProps({ cueType: null });
      await w.find('form').trigger('submit');
      await flushPromises();

      expect(update).not.toHaveBeenCalled();
      expect(w.emitted('done')).toBeUndefined();
    });

    it('stays open with the changes when saving fails', async () => {
      vi.spyOn(useShowStore(), 'updateCueType').mockResolvedValue(false);
      const w = mountForm({ mode: 'edit', cueType: LX });
      await prefixInput(w).setValue('LX2');

      await w.find('form').trigger('submit');
      await flushPromises();

      expect(w.emitted('done')).toBeUndefined();
      expect(prefixInput(w).element.value).toBe('LX2');
      expect(w.find('[role="alert"]').exists()).toBe(true);
    });
  });
});
