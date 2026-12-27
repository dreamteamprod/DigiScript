import { onUnmounted } from 'vue';
import { DEFAULT_USER_SETTINGS } from '@/constants/userSettings';

/** Reads the auto-save user setting fields, shared by both editors' own
 * setupAutoSave (otherwise identical apart from which "is this an editor at
 * all" flag they AND it with) — `userSettings` is typed loosely at its two call
 * sites already (a Pinia store field typed `UserSettings | Record<string,
 * unknown>`), so this takes the same `unknown` rather than forcing a cast on
 * every caller. */
export function autoSaveSettings(userSettings: unknown): {
  enabled: boolean;
  intervalMinutes: number;
} {
  const settings = {
    ...DEFAULT_USER_SETTINGS,
    ...(userSettings as {
      enable_script_auto_save?: boolean;
      script_auto_save_interval?: number;
    }),
  };
  return {
    enabled: !!settings.enable_script_auto_save,
    intervalMinutes:
      settings.script_auto_save_interval ?? DEFAULT_USER_SETTINGS.script_auto_save_interval,
  };
}

/**
 * The timer-scheduling half of autosave, shared by the classic and collaborative
 * script editors — only the scheduling is identical; what a tick actually *does*
 * (`onTick`) differs between them (the classic editor always shows the blocking save
 * modal, the collaborative one is deliberately lighter-touch), so that stays with each
 * caller rather than living here.
 */
export function useAutoSave(onTick: () => void | Promise<void>) {
  let timer: ReturnType<typeof setInterval> | null = null;
  let unmounted = false;

  function stop(): void {
    if (timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  }

  /**
   * (Re)start the timer at `intervalMinutes` (clamped to a 1-minute floor), or stop it
   * if `enabled` is false. Always clears any previous timer first, which also starts the
   * interval again, so only call it when the editor status or an autosave setting has
   * changed, or after a save or load: repeated calls can put off autosave indefinitely.
   * Does nothing once the component has unmounted: callers re-arm after
   * awaiting a save or load, which can outlast it, and nothing would stop that timer.
   */
  function restart(enabled: boolean, intervalMinutes: number): void {
    stop();
    if (!enabled || unmounted) return;
    const ms = Math.max(intervalMinutes, 1) * 60_000;
    timer = setInterval(() => void onTick(), ms);
  }

  onUnmounted(() => {
    unmounted = true;
    stop();
  });

  return { restart, stop };
}
