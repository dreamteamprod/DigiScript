/**
 * Clearing page 1 of the script must leave the pages after it usable (#1677, #1684).
 *
 * Runs last: it replaces page 1's lines, which earlier specs rely on.
 */
import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';

import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import {
  UI_BASE,
  confirmDialog,
  loginAsAdmin,
  waitForAppReady,
  waitForToastsToClear,
  saveClassicScript,
} from '../helpers.js';
import { registerRetryHooks } from '../db-snapshot.js';
import { docShot, newContext } from '../docs-shots.js';
import { STATE_FILE, type RunState } from '../env.js';

test.describe.configure({ mode: 'serial' });

registerRetryHooks();

let ctx: BrowserContext;
let page: Page;

test.beforeAll(async ({ browser }) => {
  ctx = await newContext(browser);
  page = await ctx.newPage();
  await loginAsAdmin(page);
  await page.goto(`${UI_BASE}/show-config/script`);
  await waitForAppReady(page);
});

test.afterAll(async () => {
  await ctx.close();
});

const rows = () => page.locator('.script-line-row');
const row = (text: string) => rows().filter({ hasText: text });

async function addDialogue(text: string): Promise<void> {
  await page.click('button:has-text("Add Dialogue")');
  await expect(page.locator('button:has-text("Done")').first()).toBeVisible({ timeout: 5_000 });
  const editor = page
    .locator('div.row')
    .filter({ has: page.locator('button:has-text("Done")') })
    .first();
  // A line with one before it inherits its act and scene, and hides these selects
  const act = editor.locator('select').filter({ hasText: 'Act 1' });
  if (await act.isVisible()) {
    await act.selectOption({ label: 'Act 1' });
    await editor.locator('select').nth(1).selectOption({ label: 'Scene 1' });
  }
  await editor.locator('select').filter({ hasText: 'Hamlet' }).selectOption({ label: 'Hamlet' });
  await page.locator('input[type="text"]:visible').last().fill(text);
  await page.locator('button:has-text("Done")').first().click();
  await expect(page.locator('button:has-text("Done")')).toHaveCount(0);
}

async function deleteEveryLine(): Promise<void> {
  const count = await rows().count();
  for (const target of count > 1 ? [rows().first(), rows().last()] : [rows().first()]) {
    await target.hover(); // NOSONAR sequential UI interactions
    await target.getByRole('checkbox').click(); // NOSONAR sequential UI interactions
  }
  await page.getByRole('button', { name: /^Delete \d+ Lines?$/ }).click();
  await expect(rows()).toHaveCount(0);
}

async function goToPageTwo(): Promise<void> {
  await page.getByRole('button', { name: 'Next Page' }).click();
  await expect(page.getByText('Current Page: 2')).toBeVisible();
}

async function goToPageOne(): Promise<void> {
  await page.getByRole('button', { name: 'Prev Page' }).click();
  await expect(page.getByText('Current Page: 1')).toBeVisible();
}

/** Reload, so what is shown comes from the server, and check both pages. */
async function expectStored(pageOneLine: string): Promise<void> {
  await page.reload();
  await waitForAppReady(page);
  await expect(page.getByText('Current Page: 1')).toBeVisible({ timeout: 15_000 });
  await expect(rows()).toHaveCount(1, { timeout: 10_000 });
  await expect(row(pageOneLine)).toBeVisible();
  await goToPageTwo();
  await expect(row('Line on page two')).toBeVisible({ timeout: 10_000 });
  await goToPageOne();
}

test('adds a line to page 2', async () => {
  await page.getByRole('button', { name: 'Edit', exact: true }).click();
  await expect(page.locator('button:has-text("Stop Editing")')).toBeVisible({ timeout: 10_000 });
  await expect(rows().first()).toBeVisible({ timeout: 10_000 });

  await goToPageTwo();
  await addDialogue('Line on page two');
  await saveClassicScript(page);
  await goToPageOne();
});

test('replacing every line of page 1 keeps page 2', async () => {
  await deleteEveryLine();
  await addDialogue('Rewritten page one');
  await saveClassicScript(page);

  await expectStored('Rewritten page one');
});

test('page 1 can be emptied and then filled again', async () => {
  await deleteEveryLine();
  await saveClassicScript(page);
  await page.reload();
  await waitForAppReady(page);
  await goToPageTwo();
  await expect(row('Line on page two')).toBeVisible({ timeout: 10_000 });
  await goToPageOne();
  await expect(rows()).toHaveCount(0);

  await addDialogue('Page one again');
  await saveClassicScript(page);

  await expectStored('Page one again');
});

// The API can't leave a page broken, so the server's refusal of one is stood in
for (const [editor, path] of [
  ['script', 'script'],
  ['cue', 'cues'],
]) {
  test(`the ${editor} editor stays usable when a page cannot be loaded`, async () => {
    const tab = await ctx.newPage();
    await tab.route(/\/api\/v1\/show\/script\?page=1(&|$)/, (route) =>
      route.fulfill({
        status: 400,
        json: { message: 'Failed to establish page line order on page 1', broken_page: 1 },
      })
    );
    await tab.goto(`${UI_BASE}/show-config/${path}`);
    await waitForAppReady(tab);
    const failed = tab.getByRole('alert').filter({ hasText: 'Page 1 is damaged' });
    await expect(failed).toBeVisible({ timeout: 15_000 });

    await tab.getByRole('button', { name: 'Next Page' }).click();

    await expect(tab.getByText('Line on page two')).toBeVisible({ timeout: 10_000 });
    await expect(failed).toBeHidden();
    await tab.close();
  });
}

/**
 * Cut the link between pages 1 and 2 of the current revision. The API can't leave a script
 * broken, so this is written straight to the database.
 */
function breakLinkBetweenPages(): void {
  const state = JSON.parse(fs.readFileSync(STATE_FILE, 'utf-8')) as RunState;
  const db = new DatabaseSync(path.join(state.tempDir, 'digiscript.sqlite'));
  try {
    db.exec('PRAGMA busy_timeout = 5000');
    const lineOnPage = db.prepare(`
      SELECT a.revision_id AS revision, a.line_id AS line
      FROM script_line_revision_association a
      JOIN script_lines l ON l.id = a.line_id
      JOIN script s ON s.current_revision = a.revision_id
      WHERE l.page = ?
    `);
    const last = lineOnPage.get(1) as { revision: number; line: number };
    const first = lineOnPage.get(2) as { revision: number; line: number };
    const unlink = (column: string, row: { revision: number; line: number }) =>
      db
        .prepare(
          `UPDATE script_line_revision_association SET ${column} = NULL
           WHERE revision_id = ? AND line_id = ?`
        )
        .run(row.revision, row.line);
    unlink('next_line_id', last);
    unlink('previous_line_id', first);
  } finally {
    db.close();
  }
}

async function startSessionFromTab(): Promise<void> {
  await page.goto(`${UI_BASE}/show-config/sessions`);
  await waitForAppReady(page);
  await page.click('button.btn-success:has-text("Start Session")');
}

test('a session cannot start on a broken script', async () => {
  // A window which is editing the script can't also repair it
  await page.getByRole('button', { name: 'Stop Editing' }).click();
  await expect(page.getByRole('button', { name: 'Edit', exact: true })).toBeVisible();
  breakLinkBetweenPages();

  await startSessionFromTab();

  await expect(page.locator('.v-toast__item')).toContainText("isn't ready for a live show");
  await expect(page).toHaveURL(`${UI_BASE}/show-config/sessions`);
});

test('the broken script can be fixed on the repair page', async () => {
  await page.goto(`${UI_BASE}/show-config/script-revisions`);
  await waitForAppReady(page);
  const unready = page.getByTestId('revision-live-not-ready');
  await expect(unready).toContainText('Page 1 is not linked to page 2');
  await docShot(page, 'config_show/script_revision_not_ready', {
    fixText: [
      {
        locator: page.locator('.tab-pane.active table tbody tr td:nth-child(3)'),
        text: '2025-01-06T09:30:12.104744',
      },
      {
        locator: page.locator('.tab-pane.active table tbody tr td:nth-child(4)'),
        text: '2025-01-06T09:41:37.416321',
      },
    ],
  });

  await page.getByTestId('revision-fix').click();
  await expect(page.getByTestId('repair-problems')).toBeVisible();
  await page.getByTestId('repair-page-1').click();
  await expect(page.getByTestId('repair-line')).toContainText('Page one again');
  await waitForToastsToClear(page);
  await docShot(page, 'config_show/script_repair');

  await page.getByTestId('repair-save').click();
  await expect(page.getByTestId('repair-ready')).toBeVisible({ timeout: 10_000 });

  await page.goto(`${UI_BASE}/show-config/script-revisions`);
  await waitForAppReady(page);
  await expect(page.getByTestId('revision-fix')).toHaveCount(0);
});

test('a session starts once the script is fixed', async () => {
  await startSessionFromTab();
  await page.waitForURL(`${UI_BASE}/live`, { timeout: 10_000 });

  await page.locator('text=Live Config').click();
  await page.click('button:has-text("Stop Session")');
  await confirmDialog(page);
  await expect(page.locator('a:has-text("Live")')).toHaveClass(/disabled/, { timeout: 10_000 });
});
