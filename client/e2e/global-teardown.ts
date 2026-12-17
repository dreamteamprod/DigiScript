import fs from 'node:fs';

import { STATE_FILE, RUN_DIR, RunState } from './env.js';
import { killServer, preserveServerLogs } from './server-process.js';

export default function globalTeardown(): void {
  if (fs.existsSync(STATE_FILE)) {
    let state: RunState | undefined;
    try {
      state = JSON.parse(fs.readFileSync(STATE_FILE, 'utf-8'));
    } catch {
      // malformed state file — nothing to act on
    }

    if (state) {
      killServer(state.pid);
      // Before the temp dir goes, as it holds most of the logs
      preserveServerLogs();
      try {
        fs.rmSync(state.tempDir, { recursive: true, force: true });
      } catch {
        // best-effort cleanup
      }
    }
  }

  // Removes state.json, the run's temp dirs, and server.stdout.log together.
  fs.rmSync(RUN_DIR, { recursive: true, force: true });
}
