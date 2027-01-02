<template>
  <BModal
    v-model="shown"
    :title="`Revision ${revision} isn't ready for a live show`"
    scrollable
    size="lg"
    :no-footer="!repairTo"
  >
    <div data-testid="readiness-problems">
      <BAlert v-if="unfixable" variant="danger" :model-value="true">
        This revision can't be repaired here.
      </BAlert>
      <section
        v-for="group in groups"
        :key="group.key"
        class="problem-row d-flex align-items-center gap-3 py-2"
        data-testid="problem-group"
      >
        <h6 class="problem-page flex-shrink-0 text-start mb-0">{{ group.heading }}</h6>
        <ul class="list-unstyled flex-grow-1 text-start mb-0">
          <li v-for="(problem, index) in group.problems" :key="index">{{ problem.message }}</li>
        </ul>
        <BButton
          v-if="canGo && group.page !== null"
          size="sm"
          variant="outline-light"
          class="flex-shrink-0"
          @click="goTo(group.page)"
        >
          Go to page
        </BButton>
      </section>
    </div>
    <template #footer>
      <BButton v-if="repairTo" variant="info" data-testid="problems-repair" :to="repairTo">
        Repair revision
      </BButton>
    </template>
  </BModal>
</template>

<script setup lang="ts">
/** The one place every problem with a revision is listed, however many there are. */
import { computed } from 'vue';
import type { RouteLocationRaw } from 'vue-router';
import type { ReadinessProblem } from '@/types/api/script';

const props = defineProps<{
  problems: ReadinessProblem[];
  revision: number | string;
  /** Offers a button to repair the revision. */
  repairTo?: RouteLocationRaw | null;
  /** Offers to go to each page from its heading. */
  canGo?: boolean;
}>();
const emit = defineEmits<{ goto: [page: number] }>();
const shown = defineModel<boolean>({ required: true });

const unfixable = computed(() => props.problems.some((problem) => !problem.fixable));

/** By page, in script order. A problem between two pages has a heading of its own. */
const groups = computed(() => {
  const byPages = new Map<string, ReadinessProblem[]>();
  for (const problem of props.problems) {
    const key = problem.pages.join('-');
    byPages.set(key, [...(byPages.get(key) ?? []), problem]);
  }
  return [...byPages.entries()]
    .map(([key, problems]) => {
      const pages = problems[0].pages;
      let heading = 'Page unknown';
      if (pages.length === 1) heading = `Page ${pages[0]}`;
      else if (pages.length > 1) heading = `Pages ${pages[0]}–${pages[pages.length - 1]}`;
      return { key, heading, problems, page: pages[0] ?? null };
    })
    .sort((a, b) => (a.page ?? 0) - (b.page ?? 0) || a.key.length - b.key.length);
});

function goTo(page: number): void {
  shown.value = false;
  emit('goto', page);
}
</script>

<style scoped>
/* Wide enough for the heading of a problem between two pages, so that the text lines up */
.problem-page {
  width: 7rem;
}
.problem-row + .problem-row {
  border-top: 1px solid var(--bs-gray-700);
}
</style>
