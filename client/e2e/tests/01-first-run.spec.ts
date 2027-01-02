/**
 * First-run: covers the admin-creation flow that appears when has_admin_user is false.
 */
import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import { UI_BASE, ADMIN_USERNAME, ADMIN_PASSWORD, apiLogin, waitForAppReady } from '../helpers.js';
import { useBaseline } from '../baselines.js';
import { newContext, docShot } from '../docs-shots.js';

test.describe.configure({ mode: 'serial' });

useBaseline('empty');

let ctx: BrowserContext;
let page: Page;

test.beforeAll(async ({ browser }) => {
  ctx = await newContext(browser);
  page = await ctx.newPage();
});

test.afterAll(async () => {
  await ctx.close();
});

test('shows the first-run admin creation form', async () => {
  await page.goto(`${UI_BASE}/`);
  await waitForAppReady(page);
  await expect(page.locator('h2')).toHaveText('Welcome to DigiScript');
  await expect(page.locator('text=To get started, please create an admin user!')).toBeVisible();
  await docShot(page, 'getting_started/first_look');
});

test('form does not overflow the viewport on a wide screen', async () => {
  const originalViewport = page.viewportSize();
  await page.setViewportSize({ width: 2000, height: 1100 });
  const overflowX = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth
  );
  expect(overflowX).toBe(false);
  if (originalViewport) await page.setViewportSize(originalViewport);
});

test('username field is pre-filled with "admin" and disabled', async () => {
  const usernameInput = page.getByLabel('Username');
  await expect(usernameInput).toHaveValue('admin');
  await expect(usernameInput).toBeDisabled();
});

test('Save button is disabled until form is valid', async () => {
  await expect(page.locator('button:has-text("Save")')).toBeDisabled();
});

test('telemetry checkbox is visible and checked by default', async () => {
  const telemetryCheckbox = page.getByLabel('Send anonymous usage statistics');
  await expect(telemetryCheckbox).toBeVisible();
  await expect(telemetryCheckbox).toBeChecked();
});

test('creates the admin user and transitions to the main UI', async () => {
  await page.getByLabel('Password', { exact: true }).fill(ADMIN_PASSWORD);
  await page.getByLabel('Confirm Password').fill(ADMIN_PASSWORD);
  // Unchecked deliberately: the next tests check that this reached the saved setting, which
  // only proves anything if it differs from telemetry_enabled's own default (true)
  await page.getByLabel('Send anonymous usage statistics').uncheck();
  await page.click('button:has-text("Save")');

  // After creation the settings update via WS and the router view replaces the form
  await page.waitForSelector('h2:has-text("Welcome to DigiScript")', {
    state: 'detached',
    timeout: 10_000,
  });
  await waitForAppReady(page);

  // The user is not yet logged in — Login link should appear in the navbar
  await expect(page.locator('a:has-text("Login")')).toBeVisible();
});

test('can log in with the newly created admin credentials', async () => {
  await page.click('a:has-text("Login")');
  await page.waitForURL(`${UI_BASE}/login`);

  await page.fill('#login-username-input', 'admin');
  await page.fill('#login-password-input', ADMIN_PASSWORD);
  await page.click('button:has-text("Login")');

  await page.waitForURL(`${UI_BASE}/`);
  await waitForAppReady(page);

  // Logged-in username appears in the navbar dropdown
  await expect(page.locator('nav').getByText('admin')).toBeVisible();
});

test('the telemetry choice made on the first-run form was saved', async ({ request }) => {
  const token = await apiLogin(request, ADMIN_USERNAME, ADMIN_PASSWORD);
  const response = await request.get(`${UI_BASE}/api/v1/settings`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  expect(response.ok()).toBe(true);
  expect(await response.json()).toMatchObject({ telemetry_enabled: false });
});
