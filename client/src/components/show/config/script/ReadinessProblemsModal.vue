<template>
  <BModal v-model="shown" :title="title" scrollable size="lg" no-footer>
    <div data-testid="readiness-problems">
      <BAlert v-if="unfixable" variant="danger" :model-value="true">
        Some of these problems can't be fixed here.
      </BAlert>
      <ul class="text-start mb-0">
        <li v-for="(problem, index) in problems" :key="index" class="mb-2">
          {{ problem.message }}
          <div v-if="problem.advice" class="text-muted small">{{ problem.advice }}</div>
        </li>
      </ul>
    </div>
  </BModal>
</template>

<script setup lang="ts">
/** The one place every problem with a revision is listed, however many there are. */
import { computed } from 'vue';
import type { ReadinessProblem } from '@/types/api/script';

const props = defineProps<{ problems: ReadinessProblem[]; title: string }>();
const shown = defineModel<boolean>({ required: true });

const unfixable = computed(() => props.problems.some((problem) => !problem.fixable));
</script>
