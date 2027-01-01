import {
  errors,
  expect,
  type APIRequestContext,
  type Locator,
  type Page,
  type Route,
  type WebSocketRoute,
} from '@playwright/test';

import { BASE_URL } from './env.js';

export const UI_BASE = BASE_URL;
export const ADMIN_USERNAME = 'admin';
export const ADMIN_PASSWORD = 'testpassword';

/** Wait until the WebSocket is connected and the app has finished its startup sequence. */
export async function waitForAppReady(page: Page): Promise<void> {
  await page.waitForSelector('#connection-status.healthy', { timeout: 15_000 });
}

/**
 * Lets a test cut a page off from the server and bring it back, as a network drop would. Call
 * it before the page navigates, as only sockets opened afterwards can be cut.
 */
export async function networkSwitch(
  page: Page
): Promise<{ disconnect: () => Promise<void>; reconnect: () => Promise<void> }> {
  let online = true;
  let socket: WebSocketRoute | undefined;
  await page.routeWebSocket('**/api/v1/ws', (ws) => {
    if (!online) {
      void ws.close();
      return;
    }
    socket = ws;
    ws.connectToServer();
  });
  // Requests too, so that the page cannot fetch anything while it is meant to be cut off
  await page.route('**/api/**', (route) => (online ? route.fallback() : route.abort()));

  return {
    async disconnect() {
      online = false;
      await socket!.close();
      await expect(page.locator('#connection-status.healthy')).toHaveCount(0);
    },
    async reconnect() {
      online = true;
      await waitForAppReady(page);
    },
  };
}

/**
 * Dismiss every toast on screen and wait for them to go. A toast stays for a few seconds, so one
 * from an earlier step can still be there and satisfy (or, in strict mode, collide with) a check
 * on the next. Dismissing rather than waiting out the timer keeps the suite fast.
 */
export async function waitForToastsToClear(page: Page): Promise<void> {
  const toasts = page.locator('.v-toast__item');
  // Retried, as another toast can arrive while the last ones are leaving
  await expect(async () => {
    // A click from script, as moving the mouse onto a toast pauses its timer
    await toasts.evaluateAll((items) => items.forEach((item) => (item as HTMLElement).click()));
    await expect(toasts).toHaveCount(0, { timeout: 1_000 });
  }).toPass({ timeout: 10_000 });
}

/** Navigate to the login page, fill the given credentials, and wait for redirect to home. */
export async function loginAs(page: Page, username: string, password: string): Promise<void> {
  await page.goto(`${UI_BASE}/login`);
  await waitForAppReady(page);
  await page.fill('#login-username-input', username);
  await page.fill('#login-password-input', password);
  await page.click('button:has-text("Login")');
  await page.waitForURL(`${UI_BASE}/`);
  await waitForAppReady(page);
}

/** Navigate to the login page, fill credentials, and wait for redirect to home. */
export async function loginAsAdmin(page: Page): Promise<void> {
  await loginAs(page, ADMIN_USERNAME, ADMIN_PASSWORD);
}

/**
 * Log in via the REST API (no browser page involved) and return the JWT access token.
 * Useful for setup/teardown API calls, e.g. creating a second test user as admin.
 */
export async function apiLogin(
  request: APIRequestContext,
  username: string,
  password: string
): Promise<string> {
  const response = await request.post(`${UI_BASE}/api/v1/auth/login`, {
    data: { username, password },
  });
  if (!response.ok()) {
    throw new Error(
      `apiLogin failed for ${username}: ${response.status()} ${await response.text()}`
    );
  }
  const body = await response.json();
  return body.access_token as string;
}

/** Create a user via the admin-only auth/create endpoint. Requires an admin bearer token. */
export async function createUser(
  request: APIRequestContext,
  adminToken: string,
  username: string,
  password: string,
  isAdmin = false
): Promise<void> {
  const response = await request.post(`${UI_BASE}/api/v1/auth/create`, {
    headers: { Authorization: `Bearer ${adminToken}` },
    data: { username, password, is_admin: isAdmin },
  });
  if (!response.ok()) {
    throw new Error(
      `createUser failed for ${username}: ${response.status()} ${await response.text()}`
    );
  }
}

/** Delete a user by username via the admin-only auth/delete endpoint (looked up via auth/users). */
export async function deleteUserByUsername(
  request: APIRequestContext,
  adminToken: string,
  username: string
): Promise<void> {
  const listResponse = await request.get(`${UI_BASE}/api/v1/auth/users`, {
    headers: { Authorization: `Bearer ${adminToken}` },
  });
  if (!listResponse.ok()) {
    throw new Error(`deleteUserByUsername: listing users failed: ${listResponse.status()}`);
  }
  const { users } = (await listResponse.json()) as { users: { id: number; username: string }[] };
  const match = users.find((u) => u.username === username);
  if (!match) return;
  const deleteResponse = await request.post(`${UI_BASE}/api/v1/auth/delete`, {
    headers: { Authorization: `Bearer ${adminToken}` },
    data: { id: match.id },
  });
  if (!deleteResponse.ok()) {
    throw new Error(
      `deleteUserByUsername failed for ${username}: ${deleteResponse.status()} ${await deleteResponse.text()}`
    );
  }
}

/** Wait for a Bootstrap modal with the given title to be visible. */
export async function waitForModal(page: Page, title: string | RegExp): Promise<void> {
  await page
    .locator('.modal.show .modal-title')
    .filter({ hasText: title })
    .waitFor({ timeout: 5_000 });
}

/**
 * Wait until a modal has taken focus, which BootstrapVueNext does once its open transition ends.
 * Use before filling a field that is then captured with `docShot()`: filling earlier lets the
 * modal take focus back, so the field's focus ring is in the screenshot on some runs only.
 */
export async function waitForModalFocus(page: Page, title: string | RegExp): Promise<void> {
  await expect(
    page.locator('.modal.show', { has: page.locator('.modal-title', { hasText: title }) })
  ).toBeFocused();
}

/** Click the OK/confirm button in the currently open Bootstrap modal. */
export async function confirmModal(page: Page): Promise<void> {
  await page.click('.modal.show .modal-footer button.btn-primary');
}

/** Click the Cancel button in the currently open Bootstrap modal. */
export async function cancelModal(page: Page): Promise<void> {
  await page.click('.modal.show .modal-footer button:has-text("Cancel")');
}

/**
 * Wait for the currently-open Bootstrap modal to fully close. Modals that save on OK stay open
 * until the server replies, so this allows for a slow save.
 */
export async function waitForModalClosed(page: Page, timeout = 10_000): Promise<void> {
  await page.waitForSelector('.modal.show', { state: 'detached', timeout });
}

/** Click OK on a ConfirmDialog (the app-level confirm dialog, not a BModal). */
export async function confirmDialog(page: Page): Promise<void> {
  await page.waitForSelector('.modal.show', { timeout: 5_000 });
  // Confirmation buttons may be btn-primary, btn-danger, or btn-warning depending on context
  await page.locator('.modal.show .modal-footer button:not(.btn-secondary)').first().click();
  await page.waitForSelector('.modal.show', { state: 'detached', timeout: 5_000 });
}

/**
 * Fill in the first currently-open line editor (classic or collaborative — both render
 * the same Done/Delete row) with an act, scene, optional character and text, leaving it
 * open (the caller clicks Done). Returns the editor's own locator in case the caller
 * needs it again (e.g. to add a second line before the first is done).
 *
 * Design E: the Act/Scene selects only render when this line has no previous line to
 * inherit them from (the very first line of an empty page/draft) — every later line
 * inherits them automatically, so `act`/`scene` are silently unused for those.
 */
export async function fillOpenLineEditor(
  page: Page,
  { act, scene, character, text }: { act: string; scene: string; character?: string; text?: string }
): Promise<Locator> {
  await page.waitForSelector('button:has-text("Done")', { timeout: 5_000 });
  const lineEditor = page
    .locator('div.row')
    .filter({ has: page.locator('button:has-text("Done")') })
    .first();
  // `count()` doesn't auto-wait, so checking for the act select straight away can race
  // the card's own render and silently skip act/scene. The act select and the card's
  // other controls render in the same pass, so once any control is present the act
  // select's presence is settled. A card with no controls at all (e.g. a cue line that
  // inherits its act/scene) has nothing to race, hence the swallowed timeout.
  await lineEditor
    .locator('select, input[type="text"]')
    .first()
    .waitFor({ timeout: 2_000 })
    .catch((error: unknown) => {
      if (!(error instanceof errors.TimeoutError)) throw error;
    });
  const actSelect = lineEditor.getByTestId('line-act-select');
  if ((await actSelect.count()) > 0) {
    await actSelect.selectOption({ label: act });
    await lineEditor.getByTestId('line-scene-select').selectOption({ label: scene });
  }
  if (character) {
    await lineEditor
      .locator('select')
      .filter({ hasText: character })
      .selectOption({ label: character });
  }
  if (text) {
    await page.locator('input[type="text"]:visible').last().fill(text);
  }
  return lineEditor;
}

/**
 * Clicks "Add Dialogue", fills the editor it opens, and clicks Done — which now (Design
 * E) just closes the line; only Enter chains into another blank one, and this never
 * presses it, so there is nothing left open to clean up afterwards.
 */
export async function addDialogueLine(
  page: Page,
  fields: { act: string; scene: string; character?: string; text?: string }
): Promise<void> {
  await page.click('button:has-text("Add Dialogue")');
  await fillOpenLineEditor(page, fields);
  await page.locator('button:has-text("Done")').first().click();
  await page.waitForSelector('button:has-text("Done")', { state: 'hidden', timeout: 5_000 });
}

/**
 * Selects exactly the script lines whose text matches `lineTexts`, in on-screen order
 * (top to bottom, contiguous — the selection model only supports one contiguous block),
 * by ticking each line's checkbox. Clears any selection left over from an earlier test
 * first, so each test using it is self-contained rather than inheriting selection state.
 */
export async function selectLines(page: Page, lineTexts: string[]): Promise<void> {
  const clear = page.getByRole('button', { name: 'Clear Selection' });
  if (await clear.isVisible()) {
    await clear.click();
    await clear.waitFor({ state: 'hidden', timeout: 3_000 });
  }
  for (const text of lineTexts) {
    // Sequential on purpose: the first click sets the selection anchor and later ones
    // extend the range, so running them in parallel would break the selection.
    const row = page.locator('.script-line-row').filter({ hasText: text });
    await row.hover(); // NOSONAR sequential UI interactions
    await row.getByRole('checkbox').click(); // NOSONAR sequential UI interactions
  }
  const expected = `${lineTexts.length} line${lineTexts.length === 1 ? '' : 's'} selected`;
  await page.getByRole('toolbar', { name: 'Selected lines' }).getByText(expected).waitFor({
    timeout: 5_000,
  });
}

/**
 * Keyboard navigation on a Cue or Gap line, which has no text input to hold focus
 * (#1545 collab, #1562 classic): the editor card itself takes focus so Up/Down/Esc keep
 * working and the card-focus keyboard hint shows. Shared by the classic (spec 10) and
 * collaborative (spec 15) editors, which use the same card markup and class names.
 *
 * Expects an open script editor whose last row is a saved single-part dialogue line
 * (so the one text input Up opens onto is unambiguous). Always leaves the script as it
 * found it, even when an assertion fails part-way, so a failure here cannot cascade into
 * later serial specs.
 *
 * @param via `'add'` opens the line with its Add Cue/Add Gap footer button; `'switch'`
 *   adds a Dialogue line and switches it to Cue/Gap with the line type buttons, which
 *   changes the type of an already-open card (the classic editor does it in place, the
 *   collaborative one remounts it).
 */
export async function expectCardLineKeyboardNavigation(
  page: Page,
  kind: 'Cue' | 'Gap',
  via: 'add' | 'switch' = 'add'
): Promise<void> {
  const card = page.locator('.line-editor-card');
  const textInput = card.locator('input[type="text"]:visible');
  const rows = page.locator('.script-line-row');
  const rowCountBefore = await rows.count();

  // Best-effort and independent of keyboard focus (which is what is under test), so a
  // regression that strands focus cannot also strand the added line.
  async function restoreScript(): Promise<void> {
    // A stray *valid* dialogue line is closed with Done. An invalid one (the blank line a
    // failed 'switch' leaves behind) has Done disabled, so it falls through to Delete Line.
    const done = card.getByRole('button', { name: 'Done', exact: true });
    if ((await textInput.count()) > 0 && (await done.isEnabled())) {
      await done.click({ timeout: 5_000 });
      await expect(card).toHaveCount(0, { timeout: 5_000 });
    }
    if ((await card.count()) === 0 && (await rows.count()) > rowCountBefore) {
      const addedRow = rows.last();
      await addedRow.hover({ timeout: 5_000 });
      await addedRow.locator('.line-edit-trigger').click({ timeout: 5_000 });
    }
    if ((await card.count()) > 0) {
      await card
        .getByRole('button', { name: 'Delete Line', exact: true })
        .click({ timeout: 5_000 });
      await expect(card).toHaveCount(0, { timeout: 5_000 });
    }
    await expect(rows).toHaveCount(rowCountBefore);
  }

  let failed = false;
  try {
    if (via === 'add') {
      await page.getByRole('button', { name: `Add ${kind}`, exact: true }).click();
    } else {
      await page.getByRole('button', { name: 'Add Dialogue', exact: true }).click();
      await expect(textInput).toBeFocused({ timeout: 5_000 });
      await card
        .getByRole('group', { name: 'Line type' })
        .getByRole('button', { name: kind, exact: true })
        .click();
    }
    // The card itself takes focus; without that, focus fell to <body> (or stayed on the
    // clicked type button) and none of the keys below did anything. Its own hint shows
    // instead of the text-field one.
    await expect(card).toBeFocused({ timeout: 5_000 });
    await expect(card.locator('.keyboard-hint-row')).toBeVisible();
    await expect(card.locator('.keyboard-hint')).toBeHidden();

    // Up opens the line above (a dialogue line) and its text input takes focus...
    await page.keyboard.press('ArrowUp');
    await expect(textInput).toBeFocused({ timeout: 5_000 });
    await expect(card.locator('.keyboard-hint')).toBeVisible();
    await expect(card.locator('.keyboard-hint-row')).toBeHidden();
    // Losing focus hides the hint without resizing the card, so buttons stay put.
    const focusedHeight = (await card.boundingBox())!.height;
    await textInput.blur();
    await expect(card.locator('.keyboard-hint')).toBeHidden();
    expect((await card.boundingBox())!.height).toBe(focusedHeight);
    await textInput.focus();
    // ...and Down comes back to the cue/gap line, focusing its card again.
    await page.keyboard.press('ArrowDown');
    await expect(textInput).toHaveCount(0, { timeout: 5_000 });
    await expect(card).toBeFocused({ timeout: 5_000 });

    // Esc closes the (valid) line from the focused card.
    await page.keyboard.press('Escape');
    await expect(card).toHaveCount(0, { timeout: 5_000 });
  } catch (error) {
    failed = true;
    throw error;
  } finally {
    // If the test already failed, a cleanup error must not replace the informative one.
    await restoreScript().catch((cleanupError: unknown) => {
      if (!failed) throw cleanupError;
    });
  }
}

/** Run `submit` while requests with this method to `url` are failed, and check the user is told. */
async function expectFailureToast(
  page: Page,
  url: string,
  method: string,
  message: string,
  submit: () => Promise<void>,
  fail: (route: Route) => Promise<void>
): Promise<void> {
  const pattern = `**${url}`;
  await waitForToastsToClear(page);
  await page.route(pattern, (route) =>
    route.request().method() === method ? fail(route) : route.continue()
  );
  try {
    await submit();
    await expect(page.locator('.v-toast__item', { hasText: message })).toBeVisible();
  } finally {
    await page.unroute(pattern);
  }
  await waitForToastsToClear(page);
}

/**
 * Run `submit` while requests with this method to `url` fail as if the server could not be
 * reached, check that the user is told, and wait for that toast to clear.
 */
export async function expectUnreachableToast(
  page: Page,
  url: string,
  method: string,
  message: string,
  submit: () => Promise<void>
): Promise<void> {
  await expectFailureToast(page, url, method, message, submit, (route) => route.abort());
}

/**
 * Run `submit` while the server rejects requests with this method to `url`, check that its
 * reason is shown, and wait for that toast to clear.
 */
export async function expectRejectedToast(
  page: Page,
  url: string,
  method: string,
  submit: () => Promise<void>,
  /** What the app shows, if not the server's reason. */
  shown?: string
): Promise<void> {
  const message = 'Rejected by the E2E test';
  await expectFailureToast(page, url, method, shown ?? message, submit, (route) =>
    route.fulfill({ status: 400, json: { message } })
  );
}

/** Save in the classic script editor, and dismiss the "Saving Script" modal. */
export async function saveClassicScript(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await waitForModal(page, 'Saving Script');
  // The modal is ok-only; its OK button appears once the save has finished
  await expect(page.locator('.modal.show').getByText('Finished saving script.')).toBeVisible({
    timeout: 15_000,
  });
  await confirmModal(page);
  await waitForModalClosed(page);
}
