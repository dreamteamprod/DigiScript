import { spawn, spawnSync, type ChildProcess, type StdioOptions } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

import { RUN_DIR, SERVER_PORT } from './env.js';

// Set E2E_SERVER_BINARY to run the suite against a built executable instead of
// the server source.
const binary = process.env.E2E_SERVER_BINARY
  ? path.resolve(process.env.E2E_SERVER_BINARY)
  : undefined;

/** Appears in the command line of every server this module starts. */
export const SERVER_PROCESS_MARKER = binary ?? 'main.py';

export function spawnServer(configPath: string, stdio: StdioOptions): ChildProcess {
  const args = [`--port=${SERVER_PORT}`, `--settings_path=${configPath}`, '--debug=false'];
  // An executable also writes to the user's profile, so give it a throwaway one
  const home = path.dirname(configPath);
  const profile = binary ? { HOME: home, USERPROFILE: home, APPDATA: home } : {};
  return spawn(binary ?? 'python3', binary ? args : ['main.py', ...args], {
    // server/ is a sibling of client/ — process.cwd() is client/ when
    // invoked via "pnpm run test:e2e" or with working-directory: ./client in CI
    cwd: path.resolve(process.cwd(), '..', 'server'),
    detached: true,
    stdio,
    // Every E2E run otherwise starts a real TelemetryService that would phone home to the
    // live collector — CI and local runs alike, since this isn't set anywhere by default.
    // The checkpoint interval is shortened so a test of failing draft backups need not
    // wait out the default
    env: {
      ...process.env,
      ...profile,
      DIGISCRIPT_TELEMETRY: '0',
      DIGISCRIPT_CHECKPOINT_INTERVAL: '5',
    },
  });
}

/**
 * Kill a server started by spawnServer. A onefile executable is a bootloader plus
 * a child process, so the whole (detached) process group has to go.
 */
export function killServer(pid: number): void {
  if (process.platform === 'win32') {
    // No process groups, so ask for the whole tree. A fixed path, not $PATH.
    const system32 = path.join(process.env.SystemRoot ?? String.raw`C:\Windows`, 'System32');
    spawnSync(path.join(system32, 'taskkill.exe'), ['/T', '/F', '/PID', String(pid)]);
    return;
  }
  for (const target of [-pid, pid]) {
    try {
      process.kill(target, 'SIGKILL');
      return;
    } catch {
      // no such process group, or already gone
    }
  }
}

/**
 * Copy the server's logs somewhere which outlives RUN_DIR, so that CI can upload
 * them: a fault inside an executable often only shows there.
 */
export function preserveServerLogs(): void {
  if (!fs.existsSync(RUN_DIR)) return;
  // Best-effort: a failed copy must not skip cleanup, or hide a set-up error
  try {
    const target = path.resolve(process.cwd(), 'test-results', 'server-logs');
    fs.mkdirSync(target, { recursive: true });
    for (const entry of fs.readdirSync(RUN_DIR, { recursive: true, encoding: 'utf-8' })) {
      if (entry.endsWith('.log')) {
        const name = entry.split(path.sep).join('_');
        fs.copyFileSync(path.join(RUN_DIR, entry), path.join(target, name));
      }
    }
  } catch (err) {
    console.warn(`Could not preserve the server logs: ${(err as Error).message}`);
  }
}
