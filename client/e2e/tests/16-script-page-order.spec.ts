/**
 * Clearing page 1 of the script must leave the pages after it usable (#1677, #1684).
 *
 * Runs last: it replaces page 1's lines, which earlier specs rely on.
 */
import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import { UI_BASE, loginAsAdmin, waitForAppReady, saveClassicScript } from '../helpers.js';
import { registerRetryHooks } from '../db-snapshot.js';
import { newContext } from '../docs-shots.js';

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
