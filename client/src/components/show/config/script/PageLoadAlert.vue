<template>
  <BAlert variant="danger" role="alert" :model-value="true">
    <div class="d-flex w-100 justify-content-between align-items-center gap-3">
      <span>
        {{
          damaged
            ? `Page ${page} can't be loaded until the script is repaired.`
            : `Unable to load page ${page}.`
        }}
      </span>
      <BButton
        v-if="damaged"
        variant="link"
        size="sm"
        class="btn-alert-action"
        :to="{ name: 'show-config-script-revisions' }"
      >
        Go to Revisions
      </BButton>
      <BButton
        v-else-if="retryable"
        variant="link"
        size="sm"
        class="btn-alert-action"
        :disabled="busy"
        @click="$emit('retry')"
      >
        Retry
      </BButton>
    </div>
  </BAlert>
</template>

<script setup lang="ts">
/** A page which didn't load, with the one thing to do about it. */
defineProps<{ page: number; damaged: boolean; retryable?: boolean; busy?: boolean }>();
defineEmits<{ retry: [] }>();
</script>
