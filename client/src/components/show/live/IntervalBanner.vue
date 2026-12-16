<template>
  <div class="interval-banner-block">
    <h3>{{ actLabel }} - Interval</h3>
  </div>
</template>

<script setup lang="ts">
/**
 * The live view's interval banner: a solid amber block naming the act just ended. Static
 * script content (not a live region). White on amber is the accepted design exception, so
 * any colour change belongs here and nowhere else.
 */
defineProps<{
  actLabel: string | null;
}>();
</script>

<style scoped>
.interval-banner-block {
  background: var(--bs-warning);
  border-radius: var(--bs-border-radius, 4px);
  color: #fff;
  padding: 14px;
  text-align: center;
}

.interval-banner-block h3 {
  color: #fff;
  font-size: 30px;
  font-weight: 500;
  margin: 0;
}
</style>
