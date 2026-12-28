/**
 * User Settings (/me): personal settings, stage direction style overrides,
 * password change, API token management.
 */
import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import {
  UI_BASE,
  ADMIN_PASSWORD,
  loginAsAdmin,
  waitForAppReady,
  waitForModal,
  confirmModal,
  waitForModalClosed,
  confirmDialog,
  waitForToastsToClear,
  expectUnreachableToast,
  apiLogin,
  networkSwitch,
  ADMIN_USERNAME,
} from '../helpers.js';
import { registerRetryHooks } from '../db-snapshot.js';
import { newContext, docShot } from '../docs-shots.js';

test.describe.configure({ mode: 'serial' });

registerRetryHooks();

let ctx: BrowserContext;
let page: Page;

const NEW_PASSWORD = 'newpassword123';

/**
 * Submit the open modal while the server is made to reject the save, then check that the
 * server's message is shown and the modal stays open. The UI can't produce invalid input.
 */
async function submitRejectedSave(url: string, method: string): Promise<void> {
  const message = `Rejected ${method} for testing`;
  const pattern = `**${url}`;
  await page.route(pattern, (route) =>
    route.request().method() === method
      ? route.fulfill({ status: 400, json: { message } })
      : route.continue()
  );
  try {
    await confirmModal(page);
    await expect(page.locator('.v-toast__item', { hasText: message })).toBeVisible();
    await expect(page.locator('.modal.show')).toBeVisible();
  } finally {
    await page.unroute(pattern);
  }
  await waitForToastsToClear(page);
  await expect(page.locator('.modal.show')).toBeVisible();
}

test.beforeAll(async ({ browser }) => {
  ctx = await newContext(browser);
  page = await ctx.newPage();
  await loginAsAdmin(page);
  await page.goto(`${UI_BASE}/me`);
  await waitForAppReady(page);
});

test.afterAll(async () => {
  await ctx.close();
});

// ── About ─────────────────────────────────────────────────────────────────

test('Settings page renders the About tab', async () => {
  await expect(page.locator('button[role="tab"]:has-text("About")')).toBeVisible();
  await docShot(page, 'user_settings/about_tab', {
    fixText: [
      {
        locator: page
          .locator('.tab-pane.active tr')
          .filter({ has: page.locator('th', { hasText: /Created On|Last Login|Last Seen/ }) })
          .locator('td'),
        text: '2025-01-06 09:30:12',
      },
    ],
  });
});

// ── Settings ──────────────────────────────────────────────────────────────

test('switches to Settings tab', async () => {
  await page.click('.nav-link:has-text("Settings"), button[role="tab"]:has-text("Settings")');
  await expect(page.locator('button:has-text("Submit")')).toBeVisible({ timeout: 5_000 });
  await docShot(page, 'user_settings/settings_tab');
});

test('Submit button is disabled until a setting is changed', async () => {
  await expect(page.locator('button:has-text("Submit")')).toBeDisabled();
});

test('changing a toggle enables the Submit button', async () => {
  const toggle = page.locator('input[type="checkbox"]').first();
  if ((await toggle.count()) > 0) {
    await toggle.click();
    await expect(page.locator('button:has-text("Submit")')).toBeEnabled();
    // Reset back
    await page.click('button:has-text("Reset")');
  }
});

test('current cue footer setting defaults on and persists after being toggled off', async () => {
  const checkbox = page.locator('#show-current-cue-footer-input');
  await expect(checkbox).toBeChecked();

  await checkbox.click();
  await expect(checkbox).not.toBeChecked();
  await page.click('button:has-text("Submit")');
  // Not the button, which is also disabled while the save is in flight
  await expect(page.locator('.v-toast__item', { hasText: 'Saved settings' })).toBeVisible();

  await page.reload();
  await waitForAppReady(page);
  await page.click('.nav-link:has-text("Settings"), button[role="tab"]:has-text("Settings")');
  await expect(page.locator('#show-current-cue-footer-input')).not.toBeChecked({
    timeout: 5_000,
  });

  // Restore default state so it doesn't affect any later tests
  await page.locator('#show-current-cue-footer-input').click();
  await page.click('button:has-text("Submit")');
  await expect(page.locator('#show-current-cue-footer-input')).toBeChecked({ timeout: 5_000 });
});

test('Settings tab no longer offers a Preferred UI Version field', async () => {
  // Removed when the legacy Vue 2 UI was retired — there's only one UI now.
  await expect(page.locator('#preferred-ui-input')).toHaveCount(0);
});

test('unsaved changes survive the settings being saved elsewhere', async () => {
  const interval = page.locator('#autosave-interval-input');
  const logLevel = page.locator('#console-log-level-input');
  // As another tab or device would, which makes this page fetch the settings again
  const saveElsewhere = async (level: string) => {
    const saved = await page.evaluate(async (console_log_level) => {
      // Absolute, as only such a request is given the token
      const response = await fetch(`${window.location.origin}/api/v1/user/settings`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ console_log_level }),
      });
      return response.ok;
    }, level);
    expect(saved).toBe(true);
  };
  const savedInterval = await interval.inputValue();

  await interval.fill('42');
  await saveElsewhere('DEBUG');
  await expect(logLevel).toHaveValue('DEBUG', { timeout: 5_000 });
  await expect(interval).toHaveValue('42');

  await page.click('button:has-text("Reset")');
  await expect(interval).toHaveValue(savedInterval);
  await saveElsewhere('WARN');
  await expect(logLevel).toHaveValue('WARN', { timeout: 5_000 });
});

test('settings saved while a client is disconnected are loaded when it reconnects', async ({
  browser,
  request,
}) => {
  const token = await apiLogin(request, ADMIN_USERNAME, ADMIN_PASSWORD);
  const saveElsewhere = async (console_log_level: string) => {
    const response = await request.patch(`${UI_BASE}/api/v1/user/settings`, {
      headers: { Authorization: `Bearer ${token}` },
      data: { console_log_level },
    });
    expect(response.ok()).toBe(true);
  };

  const awayCtx = await newContext(browser);
  try {
    const away = await awayCtx.newPage();
    const network = await networkSwitch(away);
    await loginAsAdmin(away);
    await away.goto(`${UI_BASE}/me`);
    await waitForAppReady(away);
    await away.click('.nav-link:has-text("Settings"), button[role="tab"]:has-text("Settings")');
    const interval = away.locator('#autosave-interval-input');
    const logLevel = away.locator('#console-log-level-input');
    await expect(logLevel).toHaveValue('WARN');
    await interval.fill('42');

    await network.disconnect();
    await saveElsewhere('DEBUG');
    await network.reconnect();

    await expect(logLevel).toHaveValue('DEBUG');
    // The unsaved edit is kept
    await expect(interval).toHaveValue('42');
  } finally {
    await saveElsewhere('WARN');
    await awayCtx.close();
  }
});

test('settings which cannot be loaded are not offered for editing, and are retried', async () => {
  // Long enough to see the background retry, whose waits double from 5 seconds
  test.setTimeout(90_000);
  const settingsUrl = '**/api/v1/user/settings';
  const activeTab = page.locator('.tab-pane.active');
  const error = activeTab.getByText('Your settings could not be loaded');
  await page.route(settingsUrl, (route) =>
    route.request().method() === 'GET' ? route.fulfill({ status: 500 }) : route.continue()
  );
  try {
    await page.reload();
    await waitForAppReady(page);
    await page.click('.nav-link:has-text("Stage Direction")');
    await expect(error).toBeVisible({ timeout: 5_000 });
    await expect(activeTab.locator('button:has-text("Customise")')).toHaveCount(0);

    await page.click('.nav-link:has-text("Settings"), button[role="tab"]:has-text("Settings")');
    await expect(error).toBeVisible({ timeout: 5_000 });
    await expect(page.locator('#autosave-interval-input')).toHaveCount(0);
    await activeTab.locator('button:has-text("Retry")').click();
    await expect(
      page.locator('.v-toast__item', { hasText: 'Unable to load your settings' })
    ).toBeVisible();
  } finally {
    await page.unroute(settingsUrl);
  }

  // Nothing is clicked: the background retry brings the form back
  await expect(page.locator('#autosave-interval-input')).toBeVisible({ timeout: 45_000 });
  await expect(page.getByText('Your settings could not be loaded')).toHaveCount(0);
});

// ── Stage Direction Styles ────────────────────────────────────────────────

test('creates a stage direction style for override testing', async () => {
  // spec-10 cleaned up after itself, so we need a fresh style here
  await page.goto(`${UI_BASE}/show-config/script`);
  await waitForAppReady(page);
  await page.click('.nav-link:has-text("Stage Direction Styles")');
  await expect(page.locator('button:has-text("New Style")')).toBeVisible({ timeout: 5_000 });
  await page.click('button:has-text("New Style")');
  await waitForModal(page, 'Add New Style');
  await page.fill('.modal.show input[type="text"]', 'Action');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('td:has-text("Action")')).toBeVisible();
  await page.goto(`${UI_BASE}/me`);
  await waitForAppReady(page);
});

test('switches to Stage Direction Styles tab', async () => {
  await page.click('.nav-link:has-text("Stage Direction")');
  // Use the component-specific table ID to avoid matching hidden tab-panel elements
  await expect(page.locator('#stage-directions-table')).toBeVisible({ timeout: 5_000 });
});

// ── Default Stage Direction Style ─────────────────────────────────────────

test('"Default Stage Direction Style" section is visible', async () => {
  await expect(page.locator('.card:has-text("Default Stage Direction Style")')).toBeVisible();
});

test('default preview uses darkslateblue before any override', async () => {
  // The card's example element should reflect the built-in fallback colour
  const preview = page
    .locator('.card:has-text("Default Stage Direction Style")')
    .locator('.example-stage-direction');
  await expect(preview).toHaveCSS('background-color', 'rgb(72, 61, 139)'); // darkslateblue
});

test('accepting the default style unchanged saves nothing', async () => {
  const card = page.locator('.card:has-text("Default Stage Direction Style")');
  await card.locator('button:has-text("Customise")').click();
  await waitForModal(page, 'Customise Default Stage Direction Style');
  await confirmModal(page);
  await waitForModalClosed(page);
  // The fallback colour has not been stored as an override
  await page.reload();
  await waitForAppReady(page);
  await page.click('.nav-link:has-text("Stage Direction")');
  await expect(card.locator('button:has-text("Reset to Default")')).toBeDisabled({
    timeout: 5_000,
  });
});

test('"Customise" button opens the default style modal', async () => {
  await page
    .locator('.card:has-text("Default Stage Direction Style") button:has-text("Customise")')
    .click();
  await waitForModal(page, 'Customise Default Stage Direction Style');
  await expect(page.locator('#default-bg-colour-input')).toBeVisible();
});

test('a rejected default style save keeps the modal and the entered colour', async () => {
  await page.locator('#default-bg-colour-input').fill('#123456');
  await submitRejectedSave('/api/v1/user/settings', 'PATCH');
  await expect(page.locator('#default-bg-colour-input')).toHaveValue('#123456');
});

test('an unreachable server during a default style save is reported', async () => {
  await expectUnreachableToast(
    page,
    '/api/v1/user/settings',
    'PATCH',
    'Unable to update default stage direction style',
    () => confirmModal(page)
  );
  await expect(page.locator('#default-bg-colour-input')).toHaveValue('#123456');
});

test('a failed token refresh fails the save without logging the user out', async () => {
  const save = '**/api/v1/user/settings';
  const refresh = '**/api/v1/auth/refresh-token';
  await page.route(save, (route) =>
    route.request().method() === 'PATCH' ? route.fulfill({ status: 401 }) : route.continue()
  );
  let refreshAttempts = 0;
  await page.route(refresh, (route) => {
    refreshAttempts++;
    return route.abort();
  });
  try {
    await confirmModal(page);
    await expect(
      page.locator('.v-toast__item', { hasText: 'Unable to update default stage direction style' })
    ).toBeVisible();
    await expect(page.locator('.v-toast__item', { hasText: 'session has expired' })).toHaveCount(0);
    // The 401 must have been answered by a refresh, not just handed back
    expect(refreshAttempts).toBeGreaterThan(0);
  } finally {
    await page.unroute(save);
    await page.unroute(refresh);
  }
  await waitForToastsToClear(page);
  // Logging out would have left this page
  await expect(page).toHaveURL(`${UI_BASE}/me`);
  await expect(page.locator('#default-bg-colour-input')).toHaveValue('#123456');
});

test('setting a custom background colour saves and updates the card preview', async () => {
  await page.locator('#default-bg-colour-input').fill('#FF0000');
  await confirmModal(page);
  await waitForModalClosed(page);
  // Reset button becomes enabled (verifies PATCH /api/v1/user/settings was persisted)
  await expect(
    page.locator(
      '.card:has-text("Default Stage Direction Style") button:has-text("Reset to Default")'
    )
  ).toBeEnabled({ timeout: 5_000 });
  // Card preview reflects saved colour (verifies WS GET_USER_SETTINGS sync updated the store)
  const preview = page
    .locator('.card:has-text("Default Stage Direction Style")')
    .locator('.example-stage-direction');
  await expect(preview).toHaveCSS('background-color', 'rgb(255, 0, 0)');
});

test('custom colour persists after page reload', async () => {
  await page.reload();
  await waitForAppReady(page);
  await page.click('.nav-link:has-text("Stage Direction")');
  await expect(page.locator('#stage-directions-table')).toBeVisible({ timeout: 5_000 });
  // Reset button enabled (colour was persisted to DB via GET /api/v1/user/settings)
  await expect(
    page.locator(
      '.card:has-text("Default Stage Direction Style") button:has-text("Reset to Default")'
    )
  ).toBeEnabled({ timeout: 5_000 });
  const preview = page
    .locator('.card:has-text("Default Stage Direction Style")')
    .locator('.example-stage-direction');
  await expect(preview).toHaveCSS('background-color', 'rgb(255, 0, 0)');
});

test('text colour override can be enabled and saved', async () => {
  await page
    .locator('.card:has-text("Default Stage Direction Style") button:has-text("Customise")')
    .click();
  await waitForModal(page, 'Customise Default Stage Direction Style');
  // Enable text colour override
  await page.locator('.modal.show').getByText('Override text colour').click();
  await expect(page.locator('#default-text-colour-input')).toBeVisible();
  await page.locator('#default-text-colour-input').fill('#FFFFFF');
  await confirmModal(page);
  await waitForModalClosed(page);
  // Preview text colour should update (white text on red background)
  const preview = page
    .locator('.card:has-text("Default Stage Direction Style")')
    .locator('.example-stage-direction');
  await expect(preview).toHaveCSS('color', 'rgb(255, 255, 255)', { timeout: 5_000 });
});

test('an unreachable server during a default style reset is reported', async () => {
  const reset = page.locator(
    '.card:has-text("Default Stage Direction Style") button:has-text("Reset to Default")'
  );
  await expectUnreachableToast(
    page,
    '/api/v1/user/settings',
    'PATCH',
    'Unable to reset default stage direction style',
    () => reset.click()
  );
  await expect(reset).toBeEnabled();
});

test('"Reset to Default" disables the Reset button and reverts the preview', async () => {
  await page
    .locator('.card:has-text("Default Stage Direction Style") button:has-text("Reset to Default")')
    .click();
  // Reset button becomes disabled once both overrides are cleared
  await expect(
    page.locator(
      '.card:has-text("Default Stage Direction Style") button:has-text("Reset to Default")'
    )
  ).toBeDisabled({ timeout: 5_000 });
  // Preview reverts to darkslateblue
  const preview = page
    .locator('.card:has-text("Default Stage Direction Style")')
    .locator('.example-stage-direction');
  await expect(preview).toHaveCSS('background-color', 'rgb(72, 61, 139)', { timeout: 5_000 });
});

test('"New Override" button is enabled when stage direction styles exist', async () => {
  // Scope to thead to avoid matching the "New Override" button in the Cue Colour Preferences tab
  // (BVN BTabs without lazy mounts all tab panels, so inactive tab content stays in the DOM)
  await expect(
    page.locator('#stage-directions-table thead button:has-text("New Override")')
  ).toBeEnabled();
});

test('clicking "New Override" opens the style selection modal', async () => {
  await page.click('#stage-directions-table thead button:has-text("New Override")');
  await waitForModal(page, 'Add New Override');
  // OK is disabled until a style is selected
  await expect(page.locator('.modal.show .modal-footer button.btn-primary')).toBeDisabled();
});

test('selecting a style and clicking OK opens the configuration modal', async () => {
  await page.locator('.modal.show select').selectOption({ index: 1 });
  await confirmModal(page);
  // The config modal is identified by an input unique to it (both modals share the same title)
  await expect(page.locator('#new-text-colour-input')).toBeVisible({ timeout: 5_000 });
});

test('a rejected new override keeps the modal and the entered values', async () => {
  const colourInput = page.locator('#new-text-colour-input');
  const styleColour = await colourInput.inputValue();
  await colourInput.fill('#123456');
  await submitRejectedSave('/api/v1/user/settings/stage_direction_overrides', 'POST');
  await expectUnreachableToast(
    page,
    '/api/v1/user/settings/stage_direction_overrides',
    'POST',
    'Unable to add new stage direction style override',
    () => confirmModal(page)
  );
  await expect(colourInput).toHaveValue('#123456');
  // The next test saves and screenshots this override, so put the style's own colour back
  await colourInput.fill(styleColour);
});

test('submitting the configuration creates the override', async () => {
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('#stage-directions-table td:has-text("Action")')).toBeVisible({
    timeout: 5_000,
  });
  await docShot(page, 'user_settings/stage_direction_styles_tab');
});

test('a rejected edit of the override keeps the modal and the entered values', async () => {
  await page.locator('#stage-directions-table tbody button:has-text("Edit")').click();
  await waitForModal(page, 'Edit Override');
  const colourInput = page.locator('#edit-text-colour-input');
  const savedColour = await colourInput.inputValue();
  await colourInput.fill('#654321');
  await submitRejectedSave('/api/v1/user/settings/stage_direction_overrides', 'PATCH');
  await expectUnreachableToast(
    page,
    '/api/v1/user/settings/stage_direction_overrides',
    'PATCH',
    'Unable to edit stage direction style override',
    () => confirmModal(page)
  );
  await expect(colourInput).toHaveValue('#654321');
  // Then save for real, so that a successful edit is covered too
  await colourInput.fill(savedColour);
  await confirmModal(page);
  await waitForModalClosed(page);
});

test('deletes the stage direction override', async () => {
  const row = page.locator('#stage-directions-table tr', {
    has: page.locator('td:has-text("Action")'),
  });
  await expectUnreachableToast(
    page,
    '/api/v1/user/settings/stage_direction_overrides*',
    'DELETE',
    'Unable to delete stage direction style override',
    async () => {
      await row.locator('button:has-text("Delete")').click();
      await confirmDialog(page);
    }
  );
  await expect(row).toBeVisible();

  await row.locator('button:has-text("Delete")').click();
  await confirmDialog(page);
  await expect(page.locator('#stage-directions-table td:has-text("Action")')).not.toBeVisible({
    timeout: 5_000,
  });
});

// ── Cue Colour Preferences ────────────────────────────────────────────────

test('switches to Cue Colour Preferences tab', async () => {
  await page.click('.nav-link:has-text("Cue Colour Preferences")');
  await expect(page.locator('.tab-pane.active')).toContainText(/cue/i);
});

test('creates a cue colour override, which is then listed', async () => {
  // Spec 08 leaves LX as the only cue type of the main show
  const newButton = page.locator('#cue-colour-table thead button:has-text("New Override")');
  await newButton.click();
  await waitForModal(page, 'Add New Cue Colour Override');
  await page.locator('.modal.show select').selectOption({ index: 1 });
  await confirmModal(page);
  await expect(page.locator('#new-colour-input')).toBeVisible({ timeout: 5_000 });
  await page.fill('#new-colour-input', '#00ff00');
  await expectUnreachableToast(
    page,
    '/api/v1/user/settings/cue_colour_overrides',
    'POST',
    'Unable to add new cue colour override',
    () => confirmModal(page)
  );
  await confirmModal(page);
  await waitForModalClosed(page);

  await expect(page.locator('#cue-colour-table tbody .cue-button-example')).toHaveCSS(
    'background-color',
    'rgb(0, 255, 0)'
  );
  // Nothing is left to override, so another one can't be added
  await expect(newButton).toBeDisabled();
  await docShot(page, 'user_settings/cue_colour_preferences_tab');
});

test('the cue colour override is applied to the cue type', async () => {
  await page.goto(`${UI_BASE}/show-config/cues`);
  await waitForAppReady(page);
  await page.getByRole('tab', { name: 'Cue Types' }).click();
  await expect(page.locator('#cue-types-table .chip')).toHaveCSS(
    'background-color',
    'rgb(0, 255, 0)',
    { timeout: 10_000 }
  );
});

test('edits the cue colour override', async () => {
  await page.goto(`${UI_BASE}/me`);
  await waitForAppReady(page);
  await page.click('.nav-link:has-text("Cue Colour Preferences")');
  await page.locator('#cue-colour-table tbody button:has-text("Edit")').click();
  await waitForModal(page, 'Edit Cue Colour Override');
  await expect(page.locator('#edit-colour-input')).toHaveValue('#00ff00');
  await page.fill('#edit-colour-input', '#0000ff');
  await submitRejectedSave('/api/v1/user/settings/cue_colour_overrides', 'PATCH');
  await expectUnreachableToast(
    page,
    '/api/v1/user/settings/cue_colour_overrides',
    'PATCH',
    'Unable to edit cue colour override',
    () => confirmModal(page)
  );
  await expect(page.locator('#edit-colour-input')).toHaveValue('#0000ff');
  await confirmModal(page);
  await waitForModalClosed(page);
  await expect(page.locator('#cue-colour-table tbody .cue-button-example')).toHaveCSS(
    'background-color',
    'rgb(0, 0, 255)'
  );
});

test('deletes the cue colour override', async () => {
  const deleteOverride = async () => {
    await page.locator('#cue-colour-table tbody button:has-text("Delete")').click();
    await waitForModal(page, 'Delete Override');
    await page.click('.modal.show .modal-footer button:has-text("Delete")');
    await waitForModalClosed(page);
  };
  await expectUnreachableToast(
    page,
    '/api/v1/user/settings/cue_colour_overrides*',
    'DELETE',
    'Unable to delete cue colour override',
    deleteOverride
  );
  await expect(page.locator('#cue-colour-table tbody .cue-button-example')).toHaveCount(1);

  await page.locator('#cue-colour-table tbody button:has-text("Delete")').click();
  await waitForModal(page, 'Delete Override');
  await page.click('.modal.show .modal-footer button:has-text("Delete")');
  await waitForModalClosed(page);
  await expect(page.locator('#cue-colour-table tbody .cue-button-example')).toHaveCount(0);
});

// ── Change Password ───────────────────────────────────────────────────────

test('switches to Change Password tab', async () => {
  await page.click(
    '.nav-link:has-text("Change Password"), button[role="tab"]:has-text("Password")'
  );
  // Use the form input as the visibility anchor (avoids matching the nav tab button)
  await expect(page.locator('#current-password-input')).toBeVisible();
});

test('Change Password button is disabled when fields are empty', async () => {
  await expect(page.locator('button[type="submit"]:has-text("Change Password")')).toBeDisabled();
});

test('changes the admin password', async () => {
  await page.fill('#current-password-input', ADMIN_PASSWORD);
  await page.fill('#new-password-input', NEW_PASSWORD);
  await page.fill('#confirm-password-input', NEW_PASSWORD);
  await docShot(page, 'user_settings/change_password_tab');
  await page.click('button[type="submit"]:has-text("Change Password")');
  // Form resets on success (current-password-input cleared) — toBeDisabled alone catches loading=true
  await expect(page.locator('#current-password-input')).toHaveValue('', { timeout: 10_000 });
});

test('can log in with the new password', async () => {
  // Logout first
  await page.locator('nav').getByText('admin').click();
  await page.click('button:has-text("Sign Out")');
  await expect(page.locator('a:has-text("Login")')).toBeVisible({ timeout: 5_000 });

  // Login with new password
  await page.goto(`${UI_BASE}/login`);
  await page.fill('#login-username-input', 'admin');
  await page.fill('#login-password-input', NEW_PASSWORD);
  await page.click('button:has-text("Login")');
  await page.waitForURL(`${UI_BASE}/`);
  await waitForAppReady(page);
});

test('restores the original admin password', async () => {
  await page.goto(`${UI_BASE}/me`);
  await waitForAppReady(page);
  await page.click(
    '.nav-link:has-text("Change Password"), button[role="tab"]:has-text("Password")'
  );
  await page.fill('#current-password-input', NEW_PASSWORD);
  await page.fill('#new-password-input', ADMIN_PASSWORD);
  await page.fill('#confirm-password-input', ADMIN_PASSWORD);
  await page.click('button[type="submit"]:has-text("Change Password")');
  await expect(page.locator('#current-password-input')).toHaveValue('', { timeout: 10_000 });
});

// ── API Token ─────────────────────────────────────────────────────────────

test('switches to API Token tab', async () => {
  await page.click('.nav-link:has-text("API Token"), button[role="tab"]:has-text("API")');
  await expect(page.locator('h3:has-text("API Token Management")')).toBeVisible({ timeout: 5_000 });
});

test('generates an API token', async () => {
  const generateBtn = page.locator('button:has-text("Generate API Token")');
  await expect(generateBtn).toBeVisible({ timeout: 5_000 });
  await generateBtn.click();
  // Scope to card to avoid matching the hidden modal footer "Revoke Token" button
  await expect(page.locator('.card button:has-text("Revoke Token")')).toBeVisible({
    timeout: 10_000,
  });
  await docShot(page, 'user_settings/api_token_tab', {
    // The token is random and only shown once.
    fixText: [
      {
        locator: page.locator('#api-token-display input'),
        text: 'ds_3f9a1c7e5b2d48a6b0e1c4d79a8f2e63',
      },
    ],
  });
});

test('revokes the API token', async () => {
  // Scope to card button (distinct from modal footer "Revoke Token" ok button)
  const revokeBtn = page.locator('.card button:has-text("Revoke Token")');
  await expect(revokeBtn).toBeVisible({ timeout: 5_000 });
  await revokeBtn.click();
  await confirmDialog(page);
  await expect(page.locator('button:has-text("Generate API Token")')).toBeVisible({
    timeout: 10_000,
  });
});
