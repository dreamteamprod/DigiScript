/**
 * Show Config — Cues: first-visit empty state, cue type CRUD, Script Cues navigation, counts.
 */
import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import {
  UI_BASE,
  loginAsAdmin,
  waitForAppReady,
  waitForModal,
  confirmModal,
  waitForModalClosed,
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
  await page.goto(`${UI_BASE}/show-config/cues`);
  await waitForAppReady(page);
});

test.afterAll(async () => {
  await ctx.close();
});

// ── Script Cues: first visit, before any cue types exist ───────────────────

test('tabs are Script Cues, Cue Types and Cue Counts, with Script Cues first and active', async () => {
  const tabs = page.locator('.nav-tabs .nav-link');
  await expect(tabs).toHaveText(['Script Cues', 'Cue Types', 'Cue Counts']);
  await expect(page.locator('.nav-tabs .nav-link.active')).toHaveText('Script Cues');
});

test('with no cue types, Script Cues asks for some first', async () => {
  await expect(page.locator('.tab-pane.active')).toContainText('Add your cue types first');
  await expect(
    page.locator('.tab-pane.active button:has-text("Import from Another Show")')
  ).toBeVisible();
});

test('the Cue Types tab starts empty, offering New and Import', async () => {
  await page.click('.nav-link:has-text("Cue Types")');
  const pane = page.locator('.tab-pane.active');
  await expect(pane).toContainText('No cue types yet');
  await expect(pane.locator('button:has-text("New Cue Type")')).toBeVisible();
  await expect(pane.locator('button:has-text("Import from Another Show")')).toBeVisible();
  await docShot(page, 'config_show/cue_types_empty');
  await page.click('.nav-link:has-text("Script Cues")');
});

test('Import from Another Show opens the import dialog on the Cue Types tab', async () => {
  await page.locator('.tab-pane.active button:has-text("Import from Another Show")').click();
  await waitForModal(page, 'Import Cue Types');
  await expect(page.locator('.nav-tabs .nav-link.active')).toHaveText('Cue Types');
  await expect(page.locator('.modal.show')).toContainText(
    'No cue types available to import from other shows.'
  );
  await page.locator('.modal.show .btn-close').click();
  await waitForModalClosed(page);
  await page.click('.nav-link:has-text("Script Cues")');
});

const typePanel = (name: string) => page.locator(`aside[aria-label="${name}"]`);
const saveType = () => page.locator('aside button:has-text("Save Cue Type")');

test('a suggested cue type opens the new type panel, pre-filled, on the Cue Types tab', async () => {
  await page.locator('.tab-pane.active .suggestion-chip:has-text("LX")').click();
  await expect(page.locator('.nav-tabs .nav-link.active')).toHaveText('Cue Types');
  const panel = typePanel('New Cue Type');
  await expect(panel).toBeVisible();
  await expect(panel.getByLabel(/Prefix/)).toHaveValue('LX');
  await expect(panel.getByLabel(/Description/)).toHaveValue('Lighting');
  await expect(panel.getByRole('button', { name: 'Yellow' })).toHaveAttribute(
    'aria-pressed',
    'true'
  );
  await docShot(page, 'config_show/cue_type_new');
});

test('creates the suggested cue type LX', async () => {
  await saveType().click();
  await expect(typePanel('New Cue Type')).toHaveCount(0);
  await expect(page.getByRole('cell', { name: 'LX', exact: true }).first()).toBeVisible();
});

// ── Cue Types ──────────────────────────────────────────────────────────────

test('Cue Types tab shows New Cue Type and Import buttons', async () => {
  const pane = page.locator('.tab-pane.active');
  await expect(pane.locator('button:has-text("New Cue Type")')).toBeVisible();
  await expect(pane.locator('button:has-text("Import from Another Show")')).toBeVisible();
});

// The test show is the only one, so the other shows' cue types are supplied for this step.
const OTHER_SHOWS = {
  cue_type_groups: [
    {
      id: 101,
      name: 'Hamlet',
      cue_types: [
        { id: 1001, show_id: 101, prefix: 'LX', description: 'Lighting', colour: '#ffd23f' },
        { id: 1002, show_id: 101, prefix: 'PYRO', description: 'Pyrotechnics', colour: '#b3261e' },
        {
          id: 1003,
          show_id: 101,
          prefix: 'SM',
          description: 'Stage management',
          colour: '#adb5bd',
        },
      ],
    },
    {
      id: 102,
      name: 'Summer Revue',
      cue_types: [
        { id: 1004, show_id: 102, prefix: 'SND', description: 'Sound', colour: '#2563c9' },
        {
          id: 1005,
          show_id: 102,
          prefix: 'SMOKE',
          description: 'Haze and smoke',
          colour: '#6f42c1',
        },
      ],
    },
  ],
};

test('imports cue types chosen from other shows', async () => {
  const importUrl = '**/api/v1/show/cues/types/import';
  await page.route(importUrl, (route) => route.fulfill({ json: OTHER_SHOWS }));
  try {
    await page.locator('.tab-pane.active button:has-text("Import from Another Show")').click();
    await waitForModal(page, 'Import Cue Types');
    const dialog = page.locator('.modal.show');
    const row = (prefix: string) => dialog.locator('.import-row').filter({ hasText: prefix });

    await expect(dialog.locator('.import-row')).toHaveCount(5);
    // LX is already in this show, so it starts unticked, with a note.
    await expect(row('LX')).toContainText('This show already has LX');
    await expect(row('LX').locator('input')).not.toBeChecked();
    await expect(row('PYRO').locator('input')).toBeChecked();
    await expect(dialog.getByRole('button', { name: 'Import 4 Cue Types' })).toBeEnabled();
    await docShot(page, 'config_show/cue_type_import');

    await row('SND').locator('input').uncheck();
    await row('SMOKE').locator('input').uncheck();
    await dialog.getByRole('button', { name: 'Import 2 Cue Types' }).click();
    await waitForModalClosed(page);
  } finally {
    // The route must not outlive this step, even if an assertion above failed.
    await page.unroute(importUrl);
  }
  await expect(page.getByRole('cell', { name: 'PYRO', exact: true })).toBeVisible();
  await expect(page.getByRole('cell', { name: 'SM', exact: true })).toBeVisible();
  // The two that were unticked, and LX (already here), were not added.
  await expect(page.getByRole('cell', { name: 'SND', exact: true })).toHaveCount(0);
  await expect(page.getByRole('cell', { name: 'SMOKE', exact: true })).toHaveCount(0);
  await expect(page.getByRole('cell', { name: 'LX', exact: true })).toHaveCount(1);
});

test('the imported cue types can be deleted again', async () => {
  for (const prefix of ['PYRO', 'SM']) {
    await page.getByRole('button', { name: `Delete ${prefix}` }).click();
    await waitForModal(page, 'Delete Cue Type');
    const dialog = page.locator('.modal.show');
    await dialog.getByLabel('I want to delete these cues').check();
    await dialog.getByRole('button', { name: `Delete ${prefix} and Its Cues` }).click();
    await waitForModalClosed(page);
    await expect(page.getByRole('button', { name: `Delete ${prefix}` })).toHaveCount(0);
  }
});

test('opens the New Cue Type panel, which cannot be saved until it has a prefix and colour', async () => {
  await page.click('.tab-pane.active button:has-text("New Cue Type")');
  const panel = typePanel('New Cue Type');
  await expect(panel).toBeVisible();
  await expect(saveType()).toBeDisabled();
  await panel.getByLabel(/Prefix/).fill('SQ');
  await expect(saveType()).toBeDisabled();
  await panel.getByRole('button', { name: 'Green' }).click();
  await expect(saveType()).toBeEnabled();
});

test('asks for a prefix and colour once the fields have been left', async () => {
  const panel = typePanel('New Cue Type');
  await panel.getByLabel(/Prefix/).fill('');
  await panel.getByLabel(/Description/).click();
  await expect(panel).toContainText('Enter a prefix.');
});

test('creates a cue type SQ', async () => {
  const panel = typePanel('New Cue Type');
  await panel.getByLabel(/Prefix/).fill('SQ');
  await saveType().click();
  await expect(panel).toHaveCount(0);
  await expect(page.getByRole('cell', { name: 'SQ', exact: true }).first()).toBeVisible();
  await docShot(page, 'config_show/cue_types');
});

test('edits a cue type in the side panel', async () => {
  await page.getByRole('button', { name: 'Edit SQ' }).click();
  const panel = typePanel('Edit SQ');
  await expect(panel).toBeVisible();
  await expect(panel.getByLabel(/Prefix/)).toHaveValue('SQ');
  await expect(panel.getByRole('button', { name: 'Green' })).toHaveAttribute(
    'aria-pressed',
    'true'
  );
  await panel.getByLabel(/Prefix/).fill('SFX');
  await panel.getByRole('button', { name: 'Purple' }).click();
  await docShot(page, 'config_show/cue_type_edit');
  await saveType().click();
  await expect(panel).toHaveCount(0);
  await expect(page.getByRole('cell', { name: 'SFX', exact: true }).first()).toBeVisible();
});

test('Cancel closes the panel without saving', async () => {
  await page.getByRole('button', { name: 'Edit SFX' }).click();
  const panel = typePanel('Edit SFX');
  await panel.getByLabel(/Prefix/).fill('NOPE');
  await panel.getByRole('button', { name: 'Cancel' }).click();
  await expect(panel).toHaveCount(0);
  await expect(page.getByRole('cell', { name: 'NOPE', exact: true })).toHaveCount(0);
  await expect(page.getByRole('cell', { name: 'SFX', exact: true }).first()).toBeVisible();
});

test('deleting a cue type shows its cue count and needs the tick box', async () => {
  await page.getByRole('button', { name: 'Delete SFX' }).click();
  await waitForModal(page, 'Delete Cue Type');
  const dialog = page.locator('.modal.show');
  await expect(dialog).toContainText('0 cues in the current script revision will be deleted.');
  await expect(dialog).toContainText(
    'SFX cues and cue groups in every other revision are deleted too.'
  );
  const remove = dialog.getByRole('button', { name: 'Delete SFX and Its Cues' });
  await expect(remove).toBeDisabled();
  await docShot(page, 'config_show/cue_type_delete');
  await dialog.getByLabel('I want to delete these cues').check();
  await expect(remove).toBeEnabled();
  await remove.click();
  await waitForModalClosed(page);
  await expect(page.getByRole('cell', { name: 'SFX', exact: true })).toHaveCount(0, {
    timeout: 5_000,
  });
});

// ── Script Cues ───────────────────────────────────────────────────────────

test('switches to the Script Cues tab', async () => {
  await page.click('.nav-link:has-text("Script Cues")');
  // The editor loads the script view — shows page navigation
  await expect(page.locator('button:has-text("Go to Page")')).toBeVisible({ timeout: 10_000 });
});

test('the toolbar has page navigation, a find box and a cue type filter', async () => {
  await expect(page.locator('button:has-text("Next Page")')).toBeVisible();
  await expect(page.locator('button:has-text("Prev Page")')).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Find a cue' })).toBeVisible();
  const filter = page.getByRole('group', { name: 'Show cue types' });
  await expect(filter.getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true');
  await expect(filter.getByRole('button', { name: 'LX' })).toHaveAttribute('aria-pressed', 'false');
});

test('can open the Go to Page dialog in the cue editor', async () => {
  await page.click('button:has-text("Go to Page")');
  await waitForModal(page, 'Go to Page');
  await expect(page.locator('.modal.show .modal-title')).toHaveText('Go to Page');
  // Leave without going anywhere.
  await page.click(
    '.modal.show .modal-footer button.btn-secondary, .modal.show button:has-text("Cancel")'
  );
  await waitForModalClosed(page);
});

test('Go to Page submits and navigates to the requested page', async () => {
  await page.click('button:has-text("Go to Page")');
  await waitForModal(page, 'Go to Page');
  await page.fill('.modal.show input[type="number"]', '1');
  await confirmModal(page);
  // If the fix is working, clicking OK closes the modal; previously Vuelidate prevented this
  await waitForModalClosed(page);
  await expect(page.getByText('Current Page: 1')).toBeVisible();
});

test('leaves LX as the only cue type, which the later specs rely on', async () => {
  await page.click('.nav-link:has-text("Cue Types")');
  const rows = page.locator('.tab-pane.active tbody tr');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('LX');
  await page.click('.nav-link:has-text("Script Cues")');
});

// ── Cue Counts ────────────────────────────────────────────────────────────

test('Cue Counts shows the cue types with no cues yet, and a way to the script', async () => {
  await page.click('.nav-link:has-text("Cue Counts")');
  const pane = page.locator('.tab-pane.active');
  const table = page.getByRole('table', { name: 'Cue counts' });
  await expect(table).toBeVisible({ timeout: 10_000 });
  await expect(table.getByRole('columnheader', { name: 'Act 1' })).toBeVisible();
  await expect(table.getByRole('columnheader', { name: 'Scene 1' })).toBeVisible();
  // The type has no cues: a dash for the scene and a total of 0.
  const lxRow = table
    .getByRole('row')
    .filter({ has: page.getByRole('rowheader', { name: /^LX/ }) });
  await expect(lxRow.getByRole('cell')).toHaveText(['–', '0']);
  await expect(pane).toContainText('No cues in the script yet.');
  await pane.getByRole('button', { name: 'Go to Script Cues' }).click();
  await expect(page.locator('.nav-tabs .nav-link.active')).toHaveText('Script Cues');
});
