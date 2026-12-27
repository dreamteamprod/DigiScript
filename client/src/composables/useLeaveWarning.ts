import { onUnmounted } from 'vue';
import { onBeforeRouteLeave } from 'vue-router';
import { useConfirm } from '@/composables/useConfirm';
import { isLeaveForced } from '@/js/forcedLeave';
import { useUserStore } from '@/stores/user';

/**
 * Ask before the user leaves in a way which would lose something, whether by navigating
 * within the app or by reloading or closing the tab. Navigation the user has no say in is let
 * through.
 *
 * :param warning: what would be lost, or null when leaving is safe.
 */
export function useLeaveWarning(warning: () => string | null): void {
  const { confirm } = useConfirm();
  const userStore = useUserStore();

  onBeforeRouteLeave(async () => {
    const message = warning();
    // Logging out redirects, and must not be refused
    if (message === null || isLeaveForced() || !userStore.authToken) return true;
    return confirm(message, { okTitle: 'Leave', cancelTitle: 'Stay' });
  });

  // The browser shows its own wording for a reload or a closed tab
  function onBeforeUnload(event: BeforeUnloadEvent): void {
    if (warning() !== null && !isLeaveForced()) event.preventDefault();
  }
  window.addEventListener('beforeunload', onBeforeUnload);
  onUnmounted(() => window.removeEventListener('beforeunload', onBeforeUnload));
}
