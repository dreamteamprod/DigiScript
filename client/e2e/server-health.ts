import fs from 'node:fs';
import net from 'node:net';

import type { Slot } from './env.js';
import { spawnServer } from './server-process.js';

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Whether anything is listening on the port. */
export function portInUse(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const tester = net.createServer();
    tester.once('error', () => resolve(true));
    tester.once('listening', () => tester.close(() => resolve(false)));
    // No host argument: bind all interfaces, same as Tornado's app.listen(port)
    // in main.py. Probing a specific address (e.g. 127.0.0.1) can spuriously
    // succeed even when something else already holds the port on the
    // wildcard address, producing a false "port free" result.
    tester.listen(port);
  });
}

/** Wait for a killed server to give up its port, so that it can't answer for the next one. */
export async function waitForPortFree(port: number, timeoutMs = 10_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (await portInUse(port)) {
    if (Date.now() >= deadline) {
      throw new Error(`Port ${port} was still in use after ${timeoutMs}ms`);
    }
    await sleep(100);
  }
}

/**
 * Start a server and wait until it is healthy, failing at once if the process exits.
 *
 * @param slot Whose port to serve on and log to write.
 * @param onSpawn Given the PID before the wait, so that a server which never becomes healthy
 *   can still be cleaned up.
 */
export async function startServer(
  configPath: string,
  slot: Slot,
  onSpawn: (pid: number) => void,
  timeoutMs = 30_000
): Promise<void> {
  const log = fs.openSync(slot.logFile, 'a');
  const server = spawnServer(configPath, slot.port, ['ignore', log, log]);
  fs.closeSync(log);

  let failure: string | undefined;
  server.once('error', (error) => (failure = `could not be started: ${error.message}`));
  server.once('exit', (code, signal) => (failure = `exited early (${signal ?? code})`));
  if (server.pid !== undefined) {
    onSpawn(server.pid);
    server.unref();
  }

  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (failure) break;
    try {
      const res = await fetch(`${slot.baseUrl}/api/v1/health`, {
        signal: AbortSignal.timeout(1_000),
      });
      if (res.ok && !failure) return;
    } catch {
      // server not ready yet
    }
    await sleep(200);
  }
  const reason = failure ?? `did not become healthy within ${timeoutMs}ms`;
  throw new Error(`DigiScript test server ${reason}`);
}
