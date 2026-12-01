import { computed } from 'vue';
import { getPreviousLineAcrossPages } from '@/composables/useScriptNavigation';
import { useScriptStore } from '@/stores/script';
import { isWholeLineCut } from '@/js/scriptUtils';
import type { ScriptLine, ScriptCut } from '@/types/api/script';
import type { Act } from '@/types/api/show';

interface PreviousActProps {
  readonly line: ScriptLine;
  readonly previousLine: ScriptLine | null;
  readonly acts: readonly Act[];
  readonly cuts: readonly ScriptCut[];
}

/**
 * Which act the live viewers' interval banner is about. The previous line that counts is the
 * nearest one that is not fully cut, so the banner gate, its label and the Start Interval
 * payload all name the same act. The banner only shows when that act has `interval_after` set.
 */
export function usePreviousAct(props: PreviousActProps) {
  const scriptStore = useScriptStore();

  const resolvedPreviousLine = computed<ScriptLine | null>(() => {
    let prev: ScriptLine | null = props.previousLine;
    while (prev != null && isWholeLineCut(prev, props.cuts as ScriptCut[])) {
      prev = getPreviousLineAcrossPages(prev, scriptStore.getScriptPage);
    }
    return prev;
  });

  const previousAct = computed(
    () => props.acts.find((a) => a.id === resolvedPreviousLine.value?.act_id) ?? null
  );

  const needsIntervalBanner = computed(
    () =>
      resolvedPreviousLine.value != null &&
      resolvedPreviousLine.value.act_id !== props.line.act_id &&
      previousAct.value?.interval_after === true
  );

  const previousActLabel = computed(() => previousAct.value?.name ?? null);

  return { previousAct, needsIntervalBanner, previousActLabel };
}
