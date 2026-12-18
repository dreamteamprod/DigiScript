import { contrastColor } from '@/js/utils';
import { useShowStore } from '@/stores/show';
import { useUserStore } from '@/stores/user';
import type { Cue, CueGroup } from '@/types/api/cues';
import type { CueColourOverride } from '@/types/api/user';

export function useCueDisplay() {
  const showStore = useShowStore();
  const userStore = useUserStore();

  function cuePrefix(cue: Cue): string | null {
    return showStore.cueTypeById(cue.cue_type_id)?.prefix ?? null;
  }

  function cueLabel(cue: Cue): string {
    const prefix = cuePrefix(cue);
    return prefix ? `${prefix} ${cue.ident}` : (cue.ident ?? '');
  }

  /**
   * The user's own colour for a cue type, if they have one. Older data can hold several
   * overrides for one type, in which case the newest wins.
   */
  function overrideColour(cueTypeId: number): string | undefined {
    let newest: CueColourOverride | undefined;
    for (const override of userStore.cueColourOverrides) {
      if (override.settings.id === cueTypeId && override.id > (newest?.id ?? 0)) {
        newest = override;
      }
    }
    return newest?.settings.colour;
  }

  /** A cue type's colour, honouring the user's own colour override for it. */
  function typeColour(cueTypeId: number | null | undefined): string {
    const cueType = showStore.cueTypeById(cueTypeId ?? null);
    if (!cueType) return '#000000';
    return overrideColour(cueType.id) || cueType.colour || '#000000';
  }

  function cueBackgroundColour(cue: Cue): string {
    const cueType = showStore.cueTypeById(cue.cue_type_id);
    if (!cueType) return '#000000';
    return overrideColour(cueType.id) || (cueType.colour ?? '#000000');
  }

  function cueGroupLabel(group: CueGroup, cues: Cue[]): string {
    const cueType = showStore.cueTypeById(group.cue_type_id);
    const prefix = cueType?.prefix ?? '';
    if (group.label_override) return `${prefix} - ${group.label_override}`;
    if (cues.length === 0) return prefix;
    const first = cues[0].ident ?? '';
    const last = cues[cues.length - 1].ident ?? '';
    if (first === last) return `${prefix} ${first}`;
    return `${prefix} ${first} - ${prefix} ${last}`;
  }

  function cueGroupBackgroundColour(group: CueGroup): string {
    const cueType = showStore.cueTypeById(group.cue_type_id);
    if (!cueType) return '#000000';
    return overrideColour(cueType.id) || (cueType.colour ?? '#000000');
  }

  function cueGroupPrefix(group: CueGroup): string {
    return showStore.cueTypeById(group.cue_type_id)?.prefix ?? '';
  }

  function cueGroupIdentLabel(group: CueGroup, cues: Cue[]): string {
    if (group.label_override) return `- ${group.label_override}`;
    if (cues.length === 0) return '';
    const first = cues[0].ident ?? '';
    const last = cues[cues.length - 1].ident ?? '';
    if (first === last) return first;
    const prefix = showStore.cueTypeById(group.cue_type_id)?.prefix ?? '';
    return `${first} - ${prefix} ${last}`;
  }

  return {
    typeColour,
    cuePrefix,
    cueLabel,
    cueBackgroundColour,
    cueGroupLabel,
    cueGroupBackgroundColour,
    cueGroupPrefix,
    cueGroupIdentLabel,
    contrastColor,
  };
}
