<template>
  <div class="text-center">
    <BAlert variant="danger" :model-value="true">
      Your settings could not be loaded, so the defaults are in use and they cannot be edited.
      DigiScript will keep trying, or you can press Retry.
    </BAlert>
    <BButton variant="primary" :disabled="retrying" @click="retryLoad">
      <BSpinner v-if="retrying" small class="me-1" />
      Retry
    </BButton>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import { useUserStore } from '@/stores/user';
import { toast } from '@/js/toast';

const userStore = useUserStore();
const retrying = ref(false);

async function retryLoad(): Promise<void> {
  retrying.value = true;
  try {
    if (!(await userStore.getUserSettings())) toast.error('Unable to load your settings');
  } finally {
    retrying.value = false;
  }
}
</script>
