/**
 * Show Config — Acts & Scenes tab: full CRUD for acts and scenes.
 * Creates Act 1 + Scene 1 that later specs (characters, script) depend on.
 */
import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import {
  UI_BASE,
  loginAsAdmin,
  waitForAppReady,
  waitForModal,
  confirmModal,
  waitForModalClosed,
  confirmDialog,
  expectRejectedToast,
  expectUnreachableToast,
  waitForToastsToClear,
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
  await page.goto(`${UI_BASE}/show-config/acts`);
  await waitForAppReady(page);
});

test.afterAll(async () => {
  await ctx.close();
});

/** Add 'Temp Act', leaving the Acts sub-tab open. */
async function createTempAct() {
  await page.getByRole('tab', { name: 'Acts' }).click();
  await page.click('button:has-text("New Act")');
  await waitForModal(page, 'New Act');
  await page.fill('.modal.show input[type="text"]', 'Temp Act');
  await confirmModal(page);
  await waitForModalClosed(page);
}

/** Delete 'Temp Act', so later specs see only Act 1. */
async function deleteTempAct() {
  await page.getByRole('tab', { name: 'Acts' }).click();
  const actRow = page.locator('#acts-table tbody tr', {
    has: page.locator('td:first-child:text-is("Temp Act")'),
  });
  await actRow.locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(actRow).toHaveCount(0);
}

// ── Acts ───────────────────────────────────────────────────────────────────

test('Acts tab is visible', async () => {
  await expect(page.locator('button:has-text("New Act")')).toBeVisible();
  await docShot(page, 'config_show/acts_overview_empty');
});

test('creates Act 1', async () => {
  // Another client on the show page is told that the show now has a first act (#1716)
  const watcher = await ctx.newPage();
  await watcher.goto(`${UI_BASE}/show-config`);
  await waitForAppReady(watcher);
  const firstAct = watcher.locator('tr', { has: watcher.locator('th:text-is("First Act Id")') });
  await expect(firstAct).toBeVisible();
  const before = await firstAct.locator('td').innerText();

  await page.click('button:has-text("New Act")');
  await waitForModal(page, 'New Act');
  await page.fill('.modal.show input[type="text"]', 'Act 1');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Act 1")').first()).toBeVisible();
  await expect(firstAct.locator('td')).not.toHaveText(before);
  await watcher.close();
});

test('creates Act 2', async () => {
  await page.click('button:has-text("New Act")');
  await waitForModal(page, 'New Act');
  await page.fill('.modal.show input[type="text"]', 'Act 2');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Act 2")').first()).toBeVisible();
  await docShot(page, 'config_show/acts_overview');
});

test('edits Act 2 name', async () => {
  const actRow = page.locator('tr', { has: page.locator('td:has-text("Act 2")') });
  await actRow.locator('button:has-text("Edit")').click();
  await waitForModal(page, 'Edit Act');
  await page.fill('.modal.show input[type="text"]', 'Act 2 (Edited)');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Act 2 (Edited)")').first()).toBeVisible();
});

test('a delete which cannot reach the server says so', async () => {
  const actRow = page.locator('tr', { has: page.locator('td:has-text("Act 2 (Edited)")') });
  await expectUnreachableToast(
    page,
    '/api/v1/show/act?*', // the id is in the query string
    'DELETE',
    'Unable to delete act',
    async () => {
      await actRow.locator('button:has-text("Delete")').click();
      await confirmDialog(page);
    }
  );
  await expect(actRow.first()).toBeVisible();
});

test('deletes Act 2', async () => {
  const actRow = page.locator('tr', { has: page.locator('td:has-text("Act 2 (Edited)")') });
  await actRow.locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(page.locator('td:has-text("Act 2 (Edited)")').first()).not.toBeVisible({
    timeout: 5_000,
  });
});

// ── Scenes ────────────────────────────────────────────────────────────────

test('a rejected new act keeps the modal open with its values', async () => {
  await page.click('button:has-text("New Act")');
  await waitForModal(page, 'New Act');
  await page.fill('.modal.show input[type="text"]', 'Rejected Act');

  await expectRejectedToast(page, '/api/v1/show/act', 'POST', () => confirmModal(page));

  await expect(page.locator('.modal.show input[type="text"]')).toHaveValue('Rejected Act');
  await page.locator('.modal.show .modal-header .btn-close').click();
  await waitForModalClosed(page);
});

test('a failed list refresh after a good save warns, and saves only once', async () => {
  const acts = '**/api/v1/show/act';
  await waitForToastsToClear(page);
  await page.route(acts, (route) =>
    route.request().method() === 'GET' ? route.abort() : route.continue()
  );
  try {
    await page.click('button:has-text("New Act")');
    await waitForModal(page, 'New Act');
    await page.fill('.modal.show input[type="text"]', 'Unrefreshed Act');
    await confirmModal(page);
    await waitForModalClosed(page);
    await expect(
      page.locator('.v-toast__item', { hasText: 'the list could not be refreshed' })
    ).toBeVisible();
    await expect(page.locator('.v-toast__item', { hasText: 'Added new act!' })).toBeVisible();
  } finally {
    await page.unroute(acts);
  }

  await page.reload();
  await waitForAppReady(page);
  // The hidden Scenes tab lists the acts too
  const row = page.locator('#acts-table tbody tr', { hasText: 'Unrefreshed Act' });
  await expect(row).toHaveCount(1);
  await row.locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(row).toHaveCount(0);
  await waitForToastsToClear(page);
});

test('switches to the Scenes sub-tab', async () => {
  await page.click('.nav-link:has-text("Scenes"), button[role="tab"]:has-text("Scenes")');
  await expect(page.locator('button:has-text("New Scene")')).toBeVisible();
  await docShot(page, 'config_show/scenes_overview_empty');
});

test('creates Scene 1 in Act 1', async () => {
  await page.click('button:has-text("New Scene")');
  await waitForModal(page, 'New Scene');
  await page.selectOption('#new-act-input', { index: 1 });
  await page.fill('.modal.show input[type="text"]', 'Scene 1');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Scene 1")').first()).toBeVisible();
});

test('submits the Set First Scene modal', async () => {
  const actRow = page.locator('#first-scenes-table tr', { hasText: 'Act 1' });
  // Creating the act's first scene already set it, so change it and then set it back.
  for (const [option, shown] of [
    ['None', 'N/A'],
    ['Act 1: Scene 1', 'Scene 1'],
  ]) {
    await actRow.getByRole('button', { name: 'Set', exact: true }).click();
    await waitForModal(page, 'Set First Scene');
    await page.locator('.modal.show select').selectOption({ label: option });
    await confirmModal(page);
    await waitForModalClosed(page);
    await expect(actRow).toContainText(shown);
  }
});

test('creates Scene 2 in Act 1', async () => {
  await page.click('button:has-text("New Scene")');
  await waitForModal(page, 'New Scene');
  await page.selectOption('#new-act-input', { index: 1 });
  await page.fill('.modal.show input[type="text"]', 'Scene 2');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Scene 2")').first()).toBeVisible();
  // One row each: Scene 1 starts the act's chain, Scene 2 is not linked to it.
  await expect(page.locator('#scene-table tbody tr td:first-child')).toHaveText([
    'Scene 1',
    'Scene 2',
  ]);
  await docShot(page, 'config_show/scenes_overview');
});

test('edits Scene 2 name', async () => {
  const sceneRow = page.locator('tr', { has: page.locator('td:has-text("Scene 2")') });
  await sceneRow.locator('button:has-text("Edit")').click();
  await waitForModal(page, 'Edit Scene');
  await page.fill('.modal.show input[type="text"]', 'Scene 2 (Edited)');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Scene 2 (Edited)")').first()).toBeVisible();
});

test('deletes Scene 2', async () => {
  const sceneRow = page.locator('tr', { has: page.locator('td:has-text("Scene 2 (Edited)")') });
  await sceneRow.locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(page.locator('td:has-text("Scene 2 (Edited)")').first()).not.toBeVisible({
    timeout: 5_000,
  });
});

test('moving a scene to another act leaves the old act in order', async () => {
  const scenesTab = page.getByRole('tab', { name: 'Scenes' });
  const sceneRow = (name: string) =>
    page.locator('#scene-table tbody tr', {
      has: page.locator(`td:first-child:text-is("${name}")`),
    });
  const firstSceneRow = (act: string) => page.locator('#first-scenes-table tr', { hasText: act });

  // A temporary act and scene, removed at the end so later specs see only Act 1 and Scene 1
  await createTempAct();

  await scenesTab.click();
  await page.click('button:has-text("New Scene")');
  await waitForModal(page, 'New Scene');
  await page.selectOption('#new-act-input', { label: 'Temp Act' });
  await page.fill('.modal.show input[type="text"]', 'Temp Scene');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(firstSceneRow('Temp Act')).toContainText('Temp Scene');
  await waitForToastsToClear(page);

  await sceneRow('Temp Scene').locator('button:has-text("Edit")').click();
  await waitForModal(page, 'Edit Scene');
  await page.locator('.modal.show select').first().selectOption({ label: 'Act 1' });
  await confirmModal(page);
  await waitForModalClosed(page);

  await expect(firstSceneRow('Temp Act')).toContainText('N/A');
  await expect(sceneRow('Scene 1')).toContainText('Temp Scene');
  await waitForToastsToClear(page);

  await sceneRow('Temp Scene').locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(sceneRow('Temp Scene')).toHaveCount(0);

  await deleteTempAct();
});

test("deleting an act's first scene promotes the next one", async () => {
  const scenesTab = page.getByRole('tab', { name: 'Scenes' });
  const sceneRow = (name: string) =>
    page.locator('#scene-table tbody tr', {
      has: page.locator(`td:first-child:text-is("${name}")`),
    });
  const firstSceneRow = page.locator('#first-scenes-table tr', { hasText: 'Temp Act' });

  // A temporary act with two linked scenes, removed at the end
  await createTempAct();

  await scenesTab.click();
  for (const [name, previous] of [
    ['Temp Scene 1', null],
    ['Temp Scene 2', 'Temp Act: Temp Scene 1'],
  ]) {
    await page.click('button:has-text("New Scene")');
    await waitForModal(page, 'New Scene');
    await page.selectOption('#new-act-input', { label: 'Temp Act' });
    if (previous) {
      await page.selectOption('#new-previous-scene-input', { label: previous });
    }
    await page.fill('.modal.show input[type="text"]', name!);
    await confirmModal(page);
    await waitForModalClosed(page);
    await expect(sceneRow(name!)).toHaveCount(1);
  }
  await expect(firstSceneRow).toContainText('Temp Scene 1');
  await waitForToastsToClear(page);

  await sceneRow('Temp Scene 1').locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(sceneRow('Temp Scene 1')).toHaveCount(0);
  await expect(firstSceneRow).toContainText('Temp Scene 2');
  await waitForToastsToClear(page);

  await sceneRow('Temp Scene 2').locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(sceneRow('Temp Scene 2')).toHaveCount(0);

  await deleteTempAct();
});

test("deleting the show's first act promotes the next one", async () => {
  const actsTab = page.getByRole('tab', { name: 'Acts' });
  const actRow = page.locator('#acts-table tbody tr', {
    has: page.locator('td:first-child:text-is("Act 1")'),
  });
  const firstAct = page.locator('tr', { has: page.locator('th:text-is("First Act Id")') });

  // Put a temporary act in front of Act 1. While Act 1 is the show's first act it can't be
  // given a previous act (#1717), so the new act has to be made the first act beforehand.
  await createTempAct();
  await waitForToastsToClear(page);
  await actRow.locator('button:has-text("Edit")').click();
  await waitForModal(page, 'Edit Act');
  await page.selectOption('#edit-previous-act-input', { label: 'Temp Act' });
  await confirmModal(page);
  await expect(
    page.locator('.v-toast__item', { hasText: "The show's first act cannot have a previous act" })
  ).toBeVisible();
  await page.locator('.modal.show .modal-header .btn-close').click();
  await waitForModalClosed(page);

  await page.goto(`${UI_BASE}/show-config`);
  await waitForAppReady(page);
  const originalFirstAct = await firstAct.locator('td').innerText();
  await page.click('button:has-text("Edit Show")');
  await waitForModal(page, 'Edit Show');
  await page.selectOption('#act-input', { label: 'Temp Act' });
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(firstAct.locator('td')).not.toHaveText(originalFirstAct);

  await page.goto(`${UI_BASE}/show-config/acts`);
  await waitForAppReady(page);
  await actRow.locator('button:has-text("Edit")').click();
  await waitForModal(page, 'Edit Act');
  await page.selectOption('#edit-previous-act-input', { label: 'Temp Act' });
  await confirmModal(page);
  await waitForModalClosed(page);
  await waitForToastsToClear(page);
  await deleteTempAct();
  await expect(actRow.locator('td').nth(2)).toHaveText('N/A');

  await page.goto(`${UI_BASE}/show-config`);
  await waitForAppReady(page);
  await expect(firstAct.locator('td')).toHaveText(originalFirstAct);
});

test("an act's first scene cannot be given a previous scene", async () => {
  const sceneRow = (name: string) =>
    page.locator('#scene-table tbody tr', {
      has: page.locator(`td:first-child:text-is("${name}")`),
    });

  await page.goto(`${UI_BASE}/show-config/acts`);
  await waitForAppReady(page);
  await createTempAct();
  await page.getByRole('tab', { name: 'Scenes' }).click();
  for (const name of ['Temp Scene 1', 'Temp Scene 2']) {
    await page.click('button:has-text("New Scene")');
    await waitForModal(page, 'New Scene');
    await page.selectOption('#new-act-input', { label: 'Temp Act' });
    await page.fill('.modal.show input[type="text"]', name);
    await confirmModal(page);
    await waitForModalClosed(page);
    await expect(sceneRow(name)).toHaveCount(1);
  }
  await waitForToastsToClear(page);

  await sceneRow('Temp Scene 1').locator('button:has-text("Edit")').click();
  await waitForModal(page, 'Edit Scene');
  await page.selectOption('#edit-previous-scene-input', { label: 'Temp Act: Temp Scene 2' });
  await confirmModal(page);
  await expect(
    page.locator('.v-toast__item', {
      hasText: "The act's first scene cannot have a previous scene",
    })
  ).toBeVisible();
  await page.locator('.modal.show .modal-header .btn-close').click();
  await waitForModalClosed(page);

  // Deleting the act takes its scenes with it, and another client's list follows (#1718)
  const watcher = await ctx.newPage();
  await watcher.goto(`${UI_BASE}/show-config/acts`);
  await waitForAppReady(watcher);
  await watcher.getByRole('tab', { name: 'Scenes' }).click();
  const watched = watcher.locator('#scene-table tbody tr', { hasText: 'Temp Scene' });
  await expect(watched).toHaveCount(2);

  // The rows would be hidden just by the act going, so wait for the scenes to be fetched again
  const refetched = watcher.waitForResponse(
    (response) =>
      response.url().endsWith('/api/v1/show/scene') && response.request().method() === 'GET'
  );
  await deleteTempAct();
  await refetched;
  await expect(watched).toHaveCount(0);
  await watcher.close();
});
