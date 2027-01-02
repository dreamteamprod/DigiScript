import fs from 'node:fs';

import { MAX_SLOTS, RUN_DIR, slot, type RunState, type Slot } from './env.js';
import { killServer, preserveServerLogs } from './server-process.js';

/** Kill the server a slot last started, if it has one. */
export function killSlotServer({ stateFile }: Slot): void {
  if (!fs.existsSync(stateFile)) return;
  try {
    const state: RunState = JSON.parse(fs.readFileSync(stateFile, 'utf-8'));
    killServer(state.pid);
  } catch {
    // malformed state file — nothing to act on
  }
}

export default function globalTeardown(): void {
  for (let index = 0; index < MAX_SLOTS; index++) {
    killSlotServer(slot(index));
  }
  // Before the run dir goes, as it holds the logs
  preserveServerLogs();
  // Removes every slot's state file, temp dirs and logs together.
  fs.rmSync(RUN_DIR, { recursive: true, force: true });
}
