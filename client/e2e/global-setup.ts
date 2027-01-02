import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

import type { FullConfig } from '@playwright/test';

import { MAX_SLOTS, RUN_DIR, slot, type RunState, type Slot } from './env.js';
import { buildBaselines } from './baselines.js';
import { killServer, preserveServerLogs, SERVER_PROCESS_MARKER } from './server-process.js';
import { portInUse, startServer } from './server-health.js';
import { killSlotServer } from './global-teardown.js';

export default async function globalSetup(config: FullConfig): Promise<void> {
  if (config.workers > MAX_SLOTS) {
    throw new Error(`The E2E suite supports at most ${MAX_SLOTS} workers`);
  }
  const slots = Array.from({ length: config.workers }, (_, index) => slot(index));

  // If a previous run in this same checkout crashed or was killed before
  // teardown ran. We only ever kill a PID we can positively identify as
  // ours — never whatever happens to be listening on the port.
  await reapOwnStaleServers();
  for (const { port } of slots) {
    await assertPortFree(port);
  }

  // All are waited for, so that none is still starting a server when a failure is cleaned up
  const results = await Promise.allSettled(slots.map(startSlot));
  const failed = results.findIndex((result) => result.status === 'rejected');
  if (failed >= 0) {
    // Teardown does not run when setup fails
    slots.forEach(killSlotServer);
    preserveServerLogs();
    const { logFile } = slots[failed];
    const log = fs.existsSync(logFile) ? fs.readFileSync(logFile, 'utf-8') : '';
    const { reason } = results[failed] as PromiseRejectedResult;
    throw new Error(`${(reason as Error).message}\n--- server log (${logFile}) ---\n${log}`, {
      cause: reason,
    });
  }
  console.log(
    `DigiScript test servers ready on port(s) ${slots.map(({ port }) => port).join(', ')}`
  );
}

/** Start a slot's server and build its starting states through it. */
async function startSlot(target: Slot): Promise<void> {
  fs.mkdirSync(target.dir, { recursive: true });
  const tempDir = fs.mkdtempSync(path.join(target.dir, 'run-'));
  const configPath = path.join(tempDir, 'digiscript.json');
  const dbPath = path.join(tempDir, 'digiscript.sqlite');

  fs.writeFileSync(
    configPath,
    JSON.stringify({
      db_path: `sqlite:///${dbPath}`,
      log_path: path.join(tempDir, 'digiscript.log'),
      db_log_path: path.join(tempDir, 'digiscript_db.log'),
      client_log_path: path.join(tempDir, 'digiscript_client.log'),
      compiled_script_path: path.join(tempDir, 'compiled_scripts'),
      draft_script_path: path.join(tempDir, 'draft_scripts'),
    })
  );

  await startServer(configPath, target, (pid) => {
    const state: RunState = { pid, tempDir, startedAt: new Date().toISOString() };
    fs.writeFileSync(target.stateFile, JSON.stringify(state));
  });
  await buildBaselines(target, tempDir);
}

/**
 * PIDs of live processes whose command line unmistakably identifies them as
 * a DigiScript test server for one of *this checkout's* ports (`main.py ... --port=<port>`,
 * or the executable under test in place of `main.py`).
 * Matching on process identity, rather than trusting `state.json`'s recorded
 * PID, also catches a server left behind by a crashed run whose state file
 * was already removed — e.g. a race between a spec's server restart
 * hook and Playwright's own globalTeardown.
 */
// Fixed, unwriteable locations only — never resolved via $PATH — so this
// can't be redirected by an earlier, attacker-controlled "ps" on the path.
const PS_PATHS = ['/bin/ps', '/usr/bin/ps'];

function findOwnServerPids(): number[] {
  const psPath = PS_PATHS.find((p) => fs.existsSync(p));
  if (!psPath) return []; // no usable `ps` (e.g. Windows) — nothing to reap

  let out: string;
  try {
    // BSD/GNU `ps` both support this form.
    out = execFileSync(psPath, ['-eo', 'pid=,command='], { encoding: 'utf-8' });
  } catch {
    return [];
  }

  // Every slot's, as an earlier run may have used more workers than this one. The space
  // stops one port matching a longer one which starts with it.
  const needles = Array.from({ length: MAX_SLOTS }, (_, index) => `--port=${slot(index).port} `);
  return out
    .split('\n')
    .filter((line) => line.includes(SERVER_PROCESS_MARKER))
    .filter((line) => needles.some((needle) => line.includes(needle)))
    .map((line) => Number.parseInt(line.trim().split(/\s+/)[0], 10))
    .filter((pid) => !Number.isNaN(pid));
}

/**
 * Kill any live process that is unmistakably our own leftover test server,
 * and remove whatever the run which started it left behind.
 * Anything else is left alone.
 */
async function reapOwnStaleServers(): Promise<void> {
  const pids = findOwnServerPids();
  for (const pid of pids) {
    killServer(pid);
  }
  if (pids.length > 0) {
    await new Promise((r) => setTimeout(r, 500));
  }
  fs.rmSync(RUN_DIR, { recursive: true, force: true });
}

/**
 * Fail fast and loudly if a port is already taken by something we
 * don't own, instead of silently colliding or killing a foreign process.
 */
async function assertPortFree(port: number): Promise<void> {
  if (await portInUse(port)) {
    throw new Error(
      `Port ${port} is already in use by another process (not a stale DigiScript ` +
        `E2E server from this checkout). If this is a false positive, set E2E_PORT to a ` +
        `free port and retry.`
    );
  }
}
