<template>
  <ScriptRepair :key="revisionId" :revision-id="revisionId" />
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { useRoute } from 'vue-router';
import ScriptRepair from '@/components/show/config/script/ScriptRepair.vue';

const route = useRoute();
const revisionId = computed(() => Number(route.params.revisionId));
</script>
