/**
 * Authentication: login, wrong credentials error, logout, force-password-change guard.
 * Assumes the admin account was created in 01-first-run.spec.ts.
 */
import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import {
  UI_BASE,
  ADMIN_USERNAME,
  ADMIN_PASSWORD,
  waitForAppReady,
  loginAsAdmin,
  apiLogin,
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
});

test.afterAll(async () => {
  await ctx.close();
});

test('login page renders correctly', async () => {
  await page.goto(`${UI_BASE}/login`);
  await waitForAppReady(page);
  await expect(page.locator('h3')).toHaveText('Login to DigiScript');
  await expect(page.locator('#login-username-input')).toBeVisible();
  await expect(page.locator('#login-password-input')).toBeVisible();
  await expect(page.locator('button:has-text("Login")')).toBeDisabled();
});

test('Login button is enabled once both fields are filled', async () => {
  await page.fill('#login-username-input', ADMIN_USERNAME);
  await page.fill('#login-password-input', ADMIN_PASSWORD);
  await expect(page.locator('button:has-text("Login")')).toBeEnabled();
  await docShot(page, 'getting_started/user_login');
});

test('shows error message on wrong credentials', async () => {
  await page.fill('#login-password-input', 'wrongpassword');
  await page.click('button:has-text("Login")');
  await expect(page.locator('b:has-text("Login unsuccessful.")')).toBeVisible();
});

test('successful login redirects to home page', async () => {
  await page.fill('#login-password-input', ADMIN_PASSWORD);
  await page.click('button:has-text("Login")');
  await page.waitForURL(`${UI_BASE}/`);
  await waitForAppReady(page);
  await expect(page.locator('nav').getByText(ADMIN_USERNAME)).toBeVisible();
  // No show has been created yet, so this is the "no show loaded" home page.
  await docShot(page, 'getting_started/home_no_show');
});

test('redirects to login when already logged in trying to visit /login', async () => {
  await page.goto(`${UI_BASE}/login`);
  // Router guard redirects authenticated users away from /login
  await page.waitForURL(`${UI_BASE}/`);
});

test('can sign out via the navbar dropdown', async () => {
  // Open the username dropdown
  await page.locator('nav').getByText(ADMIN_USERNAME).click();
  await page.click('button:has-text("Sign Out")');
  // After logout, Login link reappears
  await expect(page.locator('a:has-text("Login")')).toBeVisible({ timeout: 5_000 });
});

test('protected routes redirect to login when not authenticated', async () => {
  await page.goto(`${UI_BASE}/config`);
  await page.waitForURL(`${UI_BASE}/login`);
});

test('can log back in after logout', async () => {
  await loginAsAdmin(page);
  // Allow extra time for user data to populate the nav after WS reconnect
  await expect(page.locator('nav').getByText(ADMIN_USERNAME)).toBeVisible({ timeout: 15_000 });
});

test('a server error during startup offers a retry', async () => {
  const roles = '**/api/v1/rbac/roles';
  await page.route(roles, (route) => route.fulfill({ status: 502 }));
  try {
    await page.reload();
    await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible({ timeout: 15_000 });
  } finally {
    await page.unroute(roles);
  }
  await page.getByRole('button', { name: 'Retry' }).click();
  // Only rendered once loaded; the button goes as soon as it is clicked
  await expect(page.locator('.home')).toBeVisible({ timeout: 15_000 });
});

test('the retired Vue 2 UI has no switch link and its URLs redirect here', async () => {
  // The "Switch to Classic UI" nav link is gone, and /ui-old/<path> now redirects to
  // the equivalent /<path> (backend behaviour added in #1498).
  await expect(page.locator('nav').getByText('Switch to Classic UI')).toHaveCount(0);

  await page.goto(`${UI_BASE}/ui-old/help`);
  await page.waitForURL(`${UI_BASE}/help`);
  await waitForAppReady(page);
});

test('each tab keeps its own connection id, and a reload resumes it', async () => {
  // The WebSocket client id lives in sessionStorage: kept by a reload of the same
  // tab (so the server resumes the same client), not shared with other tabs, and
  // never kept in localStorage.
  const readUUID = (p: Page) =>
    p.evaluate(() => JSON.parse(sessionStorage.getItem('websocket') ?? '{}').internalUUID ?? null);
  const serverOwnerOf = (p: Page, id: string) =>
    p.evaluate(async (clientId) => {
      // Absolute URLs: the app's fetch interceptor only adds the auth token to those.
      const api = (path: string) => new URL(path, window.location.origin).href;
      const me = await (await fetch(api('/api/v1/auth'))).json();
      const response = await fetch(api('/api/v1/ws/sessions'));
      if (!response.ok) return null;
      const { sessions } = await response.json();
      const row = sessions.find((s: { internal_id: string }) => s.internal_id === clientId);
      return row ? row.user_id === me.id : null;
    }, id);

  await expect.poll(() => readUUID(page)).toBeTruthy();
  const before = (await readUUID(page)) as string;

  await page.reload();
  await waitForAppReady(page);
  expect(await readUUID(page)).toBe(before);
  expect(await page.evaluate(() => localStorage.getItem('websocket'))).toBeNull();
  // Server side: the admin sessions list shows the same client, owned by admin.
  await expect.poll(() => serverOwnerOf(page, before), { timeout: 10_000 }).toBe(true);

  const page2 = await ctx.newPage();
  try {
    await page2.goto(UI_BASE);
    await waitForAppReady(page2);
    await expect.poll(() => readUUID(page2)).toBeTruthy();
    expect(await readUUID(page2)).not.toBe(before);
  } finally {
    await page2.close();
  }
});

test('repeated failed logins for an unknown user are throttled with 429', async ({ request }) => {
  // Uses a username that does not exist so no real account is ever locked.
  const attempt = () =>
    request.post(`${UI_BASE}/api/v1/auth/login`, {
      data: { username: 'throttle-probe', password: 'wrongpassword' },
    });
  for (let i = 0; i < 5; i++) {
    expect((await attempt()).status()).toBe(401);
  }
  const throttled = await attempt();
  expect(throttled.status()).toBe(429);
  expect(Number(throttled.headers()['retry-after'])).toBeGreaterThan(0);
});

test('creating a user with a password shorter than 8 characters is rejected', async ({
  request,
}) => {
  const adminToken = await apiLogin(request, ADMIN_USERNAME, ADMIN_PASSWORD);
  const response = await request.post(`${UI_BASE}/api/v1/auth/create`, {
    headers: { Authorization: `Bearer ${adminToken}` },
    data: { username: 'shortpw-probe', password: '1234567', is_admin: false },
  });
  expect(response.status()).toBe(400);
  expect((await response.json()).message).toContain('at least 8');
});
