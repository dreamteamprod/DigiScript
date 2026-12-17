import { spawn, type ChildProcess, type StdioOptions } from 'node:child_process';
import path from 'node:path';

import { SERVER_PORT } from './env.js';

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
    env: { ...process.env, ...profile, DIGISCRIPT_TELEMETRY: '0' },
  });
}

/**
 * Kill a server started by spawnServer. A onefile executable is a bootloader plus
 * a child process, so the whole (detached) process group has to go.
 */
export function killServer(pid: number): void {
  for (const target of [-pid, pid]) {
    try {
      process.kill(target, 'SIGKILL');
      return;
    } catch {
      // no such process group (e.g. Windows), or already gone
    }
  }
}
