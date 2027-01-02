import crypto from 'node:crypto';
import os from 'node:os';
import path from 'node:path';

/**
 * Each Playwright worker has a "slot": a server with its own port, directory and starting
 * states, so that spec files can run side by side.
 */
export const MAX_SLOTS = 10;

/**
 * The port of the first slot; the others follow it.
 *
 * Multiple E2E runs (e.g. separate git worktrees driven by parallel agent
 * jobs) must never collide on the same port. Resolution order:
 *
 * 1. `E2E_PORT` env var, if set — explicit override (also used by CI to pin
 *    a fixed port if desired).
 * 2. Otherwise, a port deterministically derived from `process.cwd()` — each
 *    checkout/worktree always gets the same port, and distinct checkouts get
 *    distinct ports, with no cross-process coordination required.
 *
 * The derived range (20000-39999) avoids the well-known/ephemeral ranges and
 * the app's own default dev ports (8080/8888). It is divided into blocks of
 * MAX_SLOTS, so that one checkout's later slots can't be another's first.
 */
function resolveBasePort(): number {
  const envPort = process.env.E2E_PORT;
  if (envPort) {
    const parsed = Number.parseInt(envPort, 10);
    if (Number.isNaN(parsed) || parsed <= 0 || parsed > 65535 - MAX_SLOTS) {
      throw new Error(`E2E_PORT must be a valid port number, got: ${envPort}`);
    }
    return parsed;
  }

  // Not a security context — this just derives a stable, well-spread integer
  // from the cwd path for port selection. SHA-256 (rather than SHA-1) avoids
  // tripping "weak hash algorithm" scanners for no extra cost here.
  const hash = crypto.createHash('sha256').update(process.cwd()).digest();
  const hashInt = hash.readUInt32BE(0);
  return 20000 + (hashInt % (20000 / MAX_SLOTS)) * MAX_SLOTS;
}

export const BASE_PORT = resolveBasePort();

/**
 * Directory holding this run's state, with a subdirectory for each slot.
 * Keyed by port rather than a fixed name so two runs never share — and thus
 * never clobber — each other's state, even if both write to `os.tmpdir()`.
 */
export const RUN_DIR = path.join(os.tmpdir(), `digiscript-e2e-${BASE_PORT}`);

export interface Slot {
  index: number;
  port: number;
  baseUrl: string;
  dir: string;
  /** Server PID and temp dir pointer. */
  stateFile: string;
  logFile: string;
}

export function slot(index: number): Slot {
  const port = BASE_PORT + index;
  const dir = path.join(RUN_DIR, `slot-${index}`);
  return {
    index,
    port,
    baseUrl: `http://localhost:${port}`,
    dir,
    stateFile: path.join(dir, 'state.json'),
    logFile: path.join(dir, 'server.stdout.log'),
  };
}

/**
 * The slot of the worker this is. Unlike TEST_WORKER_INDEX, the parallel index is kept by
 * the worker which replaces a failed one. Global setup and teardown are not workers, so
 * must name the slot they mean.
 */
export const CURRENT_SLOT = slot(Number(process.env.TEST_PARALLEL_INDEX ?? 0));
export const BASE_URL = CURRENT_SLOT.baseUrl;

export interface RunState {
  pid: number;
  tempDir: string;
  startedAt: string;
}
