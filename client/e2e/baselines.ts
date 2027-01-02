/**
 * Named starting states, so that no spec depends on what an earlier one left behind.
 *
 * Global setup builds them once, over REST, each on top of the one before it. Every spec then
 * names the one it starts from with `useBaseline()`, which restores it (database, config and
 * compiled scripts) and restarts the server before the spec's first test, and before a retry.
 * A spec which needs something not listed here should create it itself, or a new state should
 * be added to `STEPS`.
 */
import fs from 'node:fs';
import path from 'node:path';
import { request, test, type APIRequestContext } from '@playwright/test';

import { CURRENT_SLOT, type RunState, type Slot } from './env.js';
import { ADMIN_PASSWORD, ADMIN_USERNAME } from './helpers.js';
import { ShowApi } from './seed.js';
import { killServer } from './server-process.js';
import { startServer, waitForPortFree } from './server-health.js';

export type Baseline = 'empty' | 'admin' | 'show' | 'acts' | 'cast' | 'cues' | 'mics' | 'script';

type Step = (context: APIRequestContext, baseUrl: string) => Promise<void>;

const CAST = 'Hamlet Alice Bob Carol Dave Eve Frank Grace Henry Iris Jack'.split(' ');

const SCRIPT_LINES = ['To be or not to be', 'That is the question', 'Surviving part text'];

const SHOW = { name: 'E2E Test Show', start: '2025-01-01', end: '2025-03-31' };

const api = (context: APIRequestContext, baseUrl: string) =>
  ShowApi.asAdmin(context, ADMIN_PASSWORD, baseUrl);

/** In build order: each state is the one above it plus its own step. */
const STEPS: ReadonlyArray<[Baseline, Step]> = [
  ['empty', async () => {}],
  [
    'admin',
    async (context, baseUrl) => {
      const response = await context.post(`${baseUrl}/api/v1/auth/create`, {
        data: {
          username: ADMIN_USERNAME,
          password: ADMIN_PASSWORD,
          is_admin: true,
          // As chosen in the first-run form by spec 01, which checks that the choice is saved
          telemetry_enabled: false,
        },
      });
      if (!response.ok()) throw new Error(`creating the admin failed: ${await response.text()}`);
    },
  ],
  [
    'show',
    async (context, baseUrl) => {
      await (await api(context, baseUrl)).post('show?load=true', { ...SHOW, script_mode: 1 });
    },
  ],
  [
    'acts',
    async (context, baseUrl) => {
      const show = await api(context, baseUrl);
      await show.post('show/act', { name: 'Act 1', interval_after: false, previous_act_id: null });
      const actId = await show.idByName('show/act', 'acts', 'Act 1');
      await show.post('show/scene', { act_id: actId, name: 'Scene 1', previous_scene_id: null });
      await show.patch('show', {
        name: SHOW.name,
        start_date: SHOW.start,
        end_date: SHOW.end,
        first_act_id: actId,
      });
    },
  ],
  [
    'cast',
    async (context, baseUrl) => {
      const show = await api(context, baseUrl);
      for (const name of CAST) {
        await show.post('show/character', { name, description: '' }); // NOSONAR in order
      }
    },
  ],
  [
    'cues',
    async (context, baseUrl) => {
      await (
        await api(context, baseUrl)
      ).post('show/cues/types', { prefix: 'LX', description: 'Lighting', colour: '#ffd23f' });
    },
  ],
  [
    'mics',
    async (context, baseUrl) => {
      const show = await api(context, baseUrl);
      await show.post('show/microphones', { name: 'Mic 1', description: '' });
      const mic = await show.idByName('show/microphones', 'microphones', 'Mic 1');
      const scene = await show.idByName('show/scene', 'scenes', 'Scene 1');
      const character = await show.idByName('show/character', 'characters', 'Hamlet');
      await show.patch('show/microphones/allocations', { [mic]: { [scene]: character } });
    },
  ],
  [
    'script',
    async (context, baseUrl) => {
      const show = await api(context, baseUrl);
      const actId = await show.idByName('show/act', 'acts', 'Act 1');
      const sceneId = await show.idByName('show/scene', 'scenes', 'Scene 1');
      const characterId = await show.idByName('show/character', 'characters', 'Hamlet');
      await show.post(
        'show/script?page=1',
        SCRIPT_LINES.map((text) => ({
          act_id: actId,
          scene_id: sceneId,
          page: 1,
          line_type: 1,
          stage_direction_style_id: null,
          line_parts: [
            {
              part_index: 0,
              character_id: characterId,
              character_group_id: null,
              line_text: text,
            },
          ],
        }))
      );
      // Compiled after the reply, so wait for it before the state is copied
      await waitForCompiledScript(show);
    },
  ],
];

async function waitForCompiledScript(show: ShowApi): Promise<void> {
  const deadline = Date.now() + 10_000;
  while (Date.now() < deadline) {
    const { scripts } = await show.get<{ scripts: Array<{ data_path: string | null }> }>(
      'show/script/compiled_scripts'
    );
    if (scripts.some((script) => script.data_path)) return;
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error('The seeded script was not compiled');
}

function readState(): RunState {
  return JSON.parse(fs.readFileSync(CURRENT_SLOT.stateFile, 'utf-8'));
}

/** What makes up a state, as names within a run's temp dir. */
const SAVED = ['digiscript.sqlite', 'digiscript.json', 'compiled_scripts'];
/** Also written by the server, and emptied when a state is restored. */
const DISCARDED = ['digiscript.sqlite-journal', 'draft_scripts', 'draft_scripts.aside'];

const baselineDir = (tempDir: string, name: Baseline) => path.join(tempDir, 'baselines', name);

function copyIfPresent(from: string, to: string): void {
  if (fs.existsSync(from)) fs.cpSync(from, to, { recursive: true });
}

/** Fail on a state with a file missing, which the server would silently replace with a default. */
function assertComplete(dir: string, name: Baseline): void {
  const required = ['digiscript.json', 'digiscript.sqlite'];
  if (name === 'script') required.push('compiled_scripts');
  const missing = required.filter((item) => !fs.existsSync(path.join(dir, item)));
  if (missing.length > 0) {
    throw new Error(`Baseline "${name}" in ${dir} is missing ${missing.join(', ')}`);
  }
}

/** Build every state. Called by global setup against the server it has just started. */
export async function buildBaselines(slot: Slot, tempDir: string): Promise<void> {
  const context = await request.newContext();
  try {
    for (const [name, step] of STEPS) {
      await step(context, slot.baseUrl);
      // Copied with the server running, which is safe as nothing is writing between requests
      const target = baselineDir(tempDir, name);
      fs.mkdirSync(target, { recursive: true });
      for (const item of SAVED) copyIfPresent(path.join(tempDir, item), path.join(target, item));
      assertComplete(target, name);
    }
  } finally {
    await context.dispose();
  }
}

async function restoreAndRestart(name: Baseline): Promise<void> {
  const state = readState();
  const source = baselineDir(state.tempDir, name);
  assertComplete(source, name);

  killServer(state.pid);
  await waitForPortFree(CURRENT_SLOT.port);

  for (const item of [...SAVED, ...DISCARDED]) {
    fs.rmSync(path.join(state.tempDir, item), { recursive: true, force: true });
  }
  for (const item of SAVED) {
    copyIfPresent(path.join(source, item), path.join(state.tempDir, item));
  }

  try {
    await startServer(path.join(state.tempDir, 'digiscript.json'), CURRENT_SLOT, (pid) =>
      fs.writeFileSync(CURRENT_SLOT.stateFile, JSON.stringify({ ...state, pid }))
    );
  } catch (error) {
    throw new Error(
      `Restarting for baseline "${name}" failed: ${(error as Error).message} ` +
        `(server log: ${CURRENT_SLOT.logFile})`,
      { cause: error }
    );
  }
}

/** Call once at the top of each spec file, before any `beforeAll` of its own. */
export function useBaseline(name: Baseline): void {
  test.beforeAll(async () => {
    // Longer than the server is given to start, so that its own error is the one reported
    test.setTimeout(60_000);
    await restoreAndRestart(name);
  });
}
