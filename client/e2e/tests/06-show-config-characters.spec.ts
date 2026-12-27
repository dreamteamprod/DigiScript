/**
 * Show Config — Characters tab: character CRUD, character groups, cast CRUD.
 */
import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import {
  UI_BASE,
  loginAsAdmin,
  waitForAppReady,
  waitForModal,
  waitForModalFocus,
  confirmModal,
  cancelModal,
  waitForModalClosed,
  confirmDialog,
  expectUnreachableToast,
  apiLogin,
  ADMIN_USERNAME,
  ADMIN_PASSWORD,
} from '../helpers.js';
import { registerRetryHooks } from '../db-snapshot.js';
import { newContext, docShot } from '../docs-shots.js';

test.describe.configure({ mode: 'serial' });

registerRetryHooks();

let ctx: BrowserContext;
let page: Page;

test.beforeAll(async ({ browser }) => {
  ctx = await newContext(browser);
  page = await ctx.newPage();
  await loginAsAdmin(page);
  await page.goto(`${UI_BASE}/show-config/characters`);
  await waitForAppReady(page);
});

test.afterAll(async () => {
  await ctx.close();
});

// ── Characters ────────────────────────────────────────────────────────────

test('Characters tab shows New Character button', async () => {
  await expect(page.getByRole('button', { name: 'New Character', exact: true })).toBeVisible();
  await docShot(page, 'config_show/characters_overview_empty');
});

test('creates a character', async () => {
  await page.getByRole('button', { name: 'New Character', exact: true }).click();
  await waitForModal(page, 'New Character');
  await page.fill('.modal.show #character-name-input, .modal.show input[type="text"]', 'Hamlet');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Hamlet")').first()).toBeVisible();
});

test('creates a second character with description', async () => {
  await page.getByRole('button', { name: 'New Character', exact: true }).click();
  await waitForModal(page, 'New Character');
  const inputs = page.locator('.modal.show input[type="text"]');
  await inputs.first().fill('Ophelia');
  // Description may be a second text input or textarea
  const descInput = page.locator('.modal.show textarea, .modal.show input[type="text"]').nth(1);
  if ((await descInput.count()) > 0) {
    await descInput.fill("Hamlet's love interest");
  }
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Ophelia")').first()).toBeVisible();
  await docShot(page, 'config_show/characters_overview');
});

test('edits a character', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Ophelia")') });
  await row.locator('button:has-text("Edit")').click();
  await waitForModal(page, 'Edit Character');
  const nameInput = page.locator('.modal.show input[type="text"]').first();
  await nameInput.fill('Ophelia (Edited)');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Ophelia (Edited)")').first()).toBeVisible();
});

test('deletes a character', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Ophelia (Edited)")') });
  await row.locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(page.locator('td:has-text("Ophelia (Edited)")').first()).not.toBeVisible({
    timeout: 5_000,
  });
});

// ── Rows per page selector ─────────────────────────────────────────────────

test('rows per page selector is hidden when row count does not exceed minimum', async () => {
  // Only Hamlet exists (1 row) — controls hidden when totalRows ≤ 10 (smallest option)
  await expect(page.locator('select#character-table-per-page')).not.toBeVisible();
});

test('creates enough characters for pagination controls to appear', async () => {
  const newButton = page.getByRole('button', { name: 'New Character', exact: true });
  const okButton = page.locator('.modal.show .modal-footer button.btn-primary');
  const nameInput = page.locator('.modal.show input[type="text"]').first();

  // Hold the first save, then dismiss and reopen the modal while it is still in flight.
  let releaseSave = () => {};
  const saveHeld = new Promise<void>((resolve) => (releaseSave = resolve));
  await page.route('**/api/v1/show/character', async (route) => {
    if (route.request().method() === 'POST') await saveHeld;
    await route.continue();
  });

  await newButton.click();
  await waitForModal(page, 'New Character');
  await nameInput.fill('Alice');
  const posted = page.waitForRequest(
    (request) => request.method() === 'POST' && request.url().endsWith('/api/v1/show/character')
  );
  await confirmModal(page);
  await posted;
  // While the save is running the form keeps what was typed, and can't be changed.
  await expect(nameInput).toHaveValue('Alice');
  await expect(nameInput).toBeDisabled();
  // Esc still dismisses, though saving disabled the button that had focus.
  await page.keyboard.press('Escape');
  await waitForModalClosed(page);
  await newButton.click();
  await waitForModal(page, 'New Character');
  await nameInput.fill('Bob');
  // No second save while the first is running...
  await expect(okButton).toBeDisabled();
  releaseSave();
  // ...and its late reply leaves the newer form open and filled in.
  await expect(okButton).toBeEnabled({ timeout: 10_000 });
  await expect(nameInput).toHaveValue('Bob');
  await page.unroute('**/api/v1/show/character');
  await confirmModal(page);
  await waitForModalClosed(page);

  for (const name of ['Carol', 'Dave', 'Eve', 'Frank', 'Grace', 'Henry', 'Iris', 'Jack']) {
    await newButton.click();
    await waitForModal(page, 'New Character');
    await nameInput.fill(name);
    await confirmModal(page);
    await waitForModalClosed(page);
  }
  // 11 characters total (Hamlet + 10) — controls should now appear
  await expect(page.locator('select#character-table-per-page')).toBeVisible();
});

test('rows per page selector has correct default', async () => {
  await expect(page.locator('label[for="character-table-per-page"]')).toBeVisible();
  await expect(page.locator('select#character-table-per-page')).toHaveValue('15');
});

test('rows per page selector has all expected options', async () => {
  const options = await page
    .locator('select#character-table-per-page')
    .locator('option')
    .allTextContents();
  expect(options).toEqual(expect.arrayContaining(['10', '15', '25', '50', 'All']));
});

test('pagination nav shows when rows exceed per-page and hides on All', async () => {
  // 11 rows, default perPage=15: nav hidden (11 ≤ 15)
  await expect(page.locator('button[aria-controls="character-table"]').first()).not.toBeVisible();
  // Change to 10 rows/page: nav appears (11 > 10)
  await page.locator('select#character-table-per-page').selectOption('10');
  await expect(page.locator('button[aria-controls="character-table"]').first()).toBeVisible();
  // Select All: nav disappears
  await page.locator('select#character-table-per-page').selectOption('0');
  await expect(page.locator('button[aria-controls="character-table"]').first()).not.toBeVisible();
  // Reset to default
  await page.locator('select#character-table-per-page').selectOption('15');
});

test('a page size which cannot be saved warns, and stays applied', async () => {
  const select = page.locator('select#character-table-per-page');
  await expectUnreachableToast(
    page,
    '/api/v1/user/settings',
    'PATCH',
    "Couldn't remember your page size",
    async () => {
      await select.selectOption('10');
    }
  );
  await expect(select).toHaveValue('10');
  await expect(page.locator('button[aria-controls="character-table"]').first()).toBeVisible();
  await select.selectOption('15');
});

test('a page size change keeps sizes this tab has not fetched yet', async ({ request }) => {
  const url = '**/api/v1/user/settings';
  const select = page.locator('select#character-table-per-page');
  const savedSize = (size: number) =>
    page.waitForResponse(
      (res) =>
        res.request().method() === 'PATCH' &&
        res.request().postDataJSON()?.table_page_sizes?.config_characters === size
    );
  const token = await apiLogin(request, ADMIN_USERNAME, ADMIN_PASSWORD);

  const saveElsewhere = async (size: number) => {
    const response = await request.patch(`${UI_BASE}/api/v1/user/settings`, {
      headers: { Authorization: `Bearer ${token}` },
      data: { table_page_sizes: { config_cast: size } },
    });
    expect(response.ok()).toBe(true);
  };

  // Give this tab an older size for the other table, which it must not send back
  const loaded = page.waitForResponse(
    async (res) =>
      res.request().method() === 'GET' &&
      res.url().endsWith('/api/v1/user/settings') &&
      (await res.json()).table_page_sizes?.config_cast === 10
  );
  await saveElsewhere(10);
  await loaded;

  // Hold back the refetch, so that this tab's copy of the settings stays out of date
  await page.route(url, (route) =>
    route.request().method() === 'GET' ? route.abort() : route.fallback()
  );
  await saveElsewhere(50);
  await Promise.all([savedSize(25), select.selectOption('25')]);
  await page.unroute(url);

  const stored = await request.get(`${UI_BASE}/api/v1/user/settings`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  expect((await stored.json()).table_page_sizes).toMatchObject({
    config_characters: 25,
    config_cast: 50,
  });

  // Put both tables back to the default for the tests which follow
  await saveElsewhere(15);
  await Promise.all([savedSize(15), select.selectOption('15')]);
});

test('a page size changed elsewhere reaches the table on screen', async ({ request }) => {
  const token = await apiLogin(request, ADMIN_USERNAME, ADMIN_PASSWORD);
  const select = page.locator('select#character-table-per-page');
  await expect(select).toHaveValue('15');

  // As another tab or device would. The last size puts back the default.
  for (const size of [10, 15]) {
    const response = await request.patch(`${UI_BASE}/api/v1/user/settings`, {
      headers: { Authorization: `Bearer ${token}` },
      data: { table_page_sizes: { config_characters: size } },
    });
    expect(response.ok()).toBe(true);
    await expect(select).toHaveValue(String(size));
  }
});

// ── Character Merge ────────────────────────────────────────────────────────

test('Merge button is visible for each character row', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Hamlet")') });
  await expect(row.locator('button:has-text("Merge")')).toBeVisible();
});

test('creates a character for merge testing', async () => {
  await page.getByRole('button', { name: 'New Character', exact: true }).click();
  await waitForModal(page, 'New Character');
  await page.fill('.modal.show input[type="text"]', 'Horatio');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Horatio")').first()).toBeVisible();
});

test('merge modal opens with correct title', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Horatio")') });
  await row.locator('button:has-text("Merge")').click();
  await waitForModal(page, /Merge Horatio/);
  await cancelModal(page);
  await waitForModalClosed(page);
});

test('merge OK button is disabled with no destination selected', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Horatio")') });
  await row.locator('button:has-text("Merge")').click();
  await waitForModal(page, /Merge Horatio/);
  const okBtn = page.locator('.modal.show .modal-footer button.btn-primary');
  await expect(okBtn).toBeDisabled();
  await cancelModal(page);
  await waitForModalClosed(page);
});

test('merges a character into another', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Horatio")') });
  await row.locator('button:has-text("Merge")').click();
  await waitForModal(page, /Merge Horatio/);
  // Open the dropdown by clicking the multiselect container, then select the option.
  await page.locator('.modal.show .multiselect').click();
  await page.locator('.modal.show .multiselect__option', { hasText: 'Hamlet' }).click();
  await confirmModal(page);
  await waitForModalClosed(page);
  // Scope to the character table to avoid matching cells in the Line Counts tab (always in DOM).
  await expect(page.locator('#character-table td:has-text("Horatio")')).not.toBeVisible({
    timeout: 5_000,
  });
  await expect(page.locator('#character-table td:has-text("Hamlet")')).toBeVisible();
});

// ── Character Groups ──────────────────────────────────────────────────────

test('switches to Character Groups sub-tab', async () => {
  await page.click('.nav-link:has-text("Character Groups"), button[role="tab"]:has-text("Groups")');
  await expect(
    page.locator('button:has-text("New Character Group"), button:has-text("New Group")')
  ).toBeVisible();
  await docShot(page, 'config_show/character_groups_empty');
});

test('creates a character group', async () => {
  await page.click('button:has-text("New Character Group"), button:has-text("New Group")');
  await waitForModal(page, /Character Group/);
  await page.fill('.modal.show input[type="text"]', 'Royalty');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Royalty")')).toBeVisible();
  await docShot(page, 'config_show/character_groups_with_data');
});

test('edits the character group', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Royalty")') });
  await row.locator('button:has-text("Edit")').click();
  await waitForModal(page, /Character Group/);
  await page.locator('.modal.show input[type="text"]').nth(1).fill('The royal family');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(row).toContainText('The royal family');
});

test('deletes the character group', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Royalty")') });
  await row.locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(page.locator('td:has-text("Royalty")')).not.toBeVisible({ timeout: 5_000 });
});

// ── Cast ─────────────────────────────────────────────────────────────────

test('navigates to Cast page', async () => {
  await page.goto(`${UI_BASE}/show-config/cast`);
  await waitForAppReady(page);
  await expect(page.locator('button:has-text("New Cast Member")')).toBeVisible();
  await docShot(page, 'config_show/cast_overview_empty');
});

test('creates a cast member', async () => {
  await page.click('button:has-text("New Cast Member")');
  await waitForModalFocus(page, /Cast Member/);
  const textInputs = page.locator('.modal.show input[type="text"]');
  await textInputs.nth(0).fill('Jane');
  await textInputs.nth(1).fill('Doe');
  await expect(textInputs.nth(1)).toBeFocused();
  await docShot(page, 'config_show/create_cast');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Jane")').first()).toBeVisible();
  await docShot(page, 'config_show/cast_overview');
});

test('edits the cast member', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Jane")') });
  await row.locator('button:has-text("Edit")').click();
  await waitForModal(page, /Cast Member/);
  const textInputs = page.locator('.modal.show input[type="text"]');
  await textInputs.nth(0).fill('Janet');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Janet")').first()).toBeVisible();
});

test('deletes the cast member', async () => {
  const row = page.locator('tr', { has: page.locator('td:has-text("Janet")') });
  await row.locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(page.locator('td:has-text("Janet")').first()).not.toBeVisible({ timeout: 5_000 });
});

// ── Character Timeline ─────────────────────────────────────────────────────

test('switches to Timeline sub-tab', async () => {
  await page.goto(`${UI_BASE}/show-config/characters`);
  await waitForAppReady(page);
  await page.click('.nav-link:has-text("Timeline"), button[role="tab"]:has-text("Timeline")');
  // No script lines yet — expect the empty-state message (lazy tab, needs extra timeout)
  await expect(page.locator('text=No character line data to display')).toBeVisible({
    timeout: 10_000,
  });
});
