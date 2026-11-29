/* eslint-disable vue/one-component-per-file -- small shared test stubs */
import { defineComponent, h, watch, type PropType } from 'vue';
import type { VueWrapper } from '@vue/test-utils';
import { passthrough } from '@/components/show/config/script/testStubs';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { useUserStore } from '@/stores/user';
import type { CueType } from '@/types/api/cues';

export const LX: CueType = {
  id: 1,
  show_id: 1,
  prefix: 'LX',
  description: 'Lighting',
  colour: '#ffd23f',
};
export const SND: CueType = {
  id: 2,
  show_id: 1,
  prefix: 'SND',
  description: 'Sound',
  colour: '#2563c9',
};

export const RBAC_ROLES = [
  { key: 'READ', value: 1 },
  { key: 'WRITE', value: 2 },
  { key: 'EXECUTE', value: 4 },
];

/** A BModal stand-in: renders its title, body and footer (with `cancel`) while open. */
export const ModalStub = defineComponent({
  props: {
    modelValue: { type: Boolean, default: false },
    title: { type: String, default: '' },
    // What a real BModal uses to refuse Esc, a click outside and the header X.
    noCloseOnEsc: { type: Boolean, default: false },
    noCloseOnBackdrop: { type: Boolean, default: false },
    noHeaderClose: { type: Boolean, default: false },
  },
  emits: ['update:modelValue', 'hidden'],
  setup(props, { emit, slots }) {
    watch(
      () => props.modelValue,
      (open) => {
        if (!open) emit('hidden');
      }
    );
    const cancel = () => emit('update:modelValue', false);
    return () =>
      props.modelValue
        ? h('div', { class: 'modal-stub', role: 'dialog', 'aria-label': props.title }, [
            h('h5', props.title),
            slots.default?.(),
            h('div', { class: 'modal-footer-stub' }, slots.footer?.({ cancel })),
          ])
        : null;
  },
});

/** A button that keeps its attributes, listeners and text. */
export const ButtonStub = defineComponent({
  props: { disabled: { type: Boolean, default: false } },
  render() {
    return h('button', { disabled: this.disabled, type: 'button' }, this.$slots.default?.());
  },
});

/** A BTable stand-in that renders each field's `cell(...)` slot, or the plain value. */
export const TableStub = defineComponent({
  props: {
    items: { type: Array as PropType<Record<string, unknown>[]>, default: () => [] },
    fields: { type: Array as PropType<{ key: string; label?: string }[]>, default: () => [] },
    tbodyTrClass: { type: Function as PropType<(item: unknown) => string>, default: () => '' },
  },
  render() {
    const head = this.fields.map((f) =>
      h('th', this.$slots[`head(${f.key})`]?.({}) ?? f.label ?? f.key)
    );
    const rows = this.items.map((item) =>
      h(
        'tr',
        { key: String(item.id), class: this.tbodyTrClass(item) },
        this.fields.map((f) =>
          h('td', this.$slots[`cell(${f.key})`]?.({ item }) ?? String(item[f.key] ?? ''))
        )
      )
    );
    return h('table', [h('thead', [h('tr', head)]), h('tbody', rows)]);
  },
});

export const cueTypeStubs = {
  BModal: ModalStub,
  BButton: ButtonStub,
  BTable: TableStub,
  BCard: passthrough('div'),
  BCardHeader: passthrough('div'),
  BSpinner: true,
  PaginationControls: true,
};

/** Who is using the page: an admin, or a non-admin with the given show permission. */
export function signIn(options: { admin?: boolean; showMask?: number } = {}): void {
  const { admin = true, showMask = 2 } = options;
  useSystemStore().rbacRoles = RBAC_ROLES;
  const userStore = useUserStore();
  userStore.currentUser = { id: 1, is_admin: admin } as never;
  userStore.currentRbac = admin ? ({} as never) : ({ shows: [[1, showMask]] } as never);
}

export function setCueTypes(types: CueType[]): void {
  const store = useShowStore();
  store.cueTypes = types;
  store.cueTypesLoaded = true;
}

export function setLive(live: boolean): void {
  useShowStore().currentSession = live ? ({ id: 1 } as never) : null;
}

export function buttonByText(
  wrapper: VueWrapper | { findAll: VueWrapper['findAll'] },
  text: string
) {
  return wrapper.findAll('button').find((b) => b.text().trim() === text);
}
