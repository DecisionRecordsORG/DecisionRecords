import { test, expect, request, APIRequestContext, Page, Locator } from '@playwright/test';
import { loginAsUser } from '../fixtures/auth';

/**
 * "New space…" where people already find spaces: at the end of the decision
 * list's Space menu and of the Spaces field on the decision form. Admins and
 * stewards create a space there in a small dialog; a member sees the entry
 * greyed, with the reason on a second line, and cannot create one.
 *
 * The test makes its own organisation (an admin, a steward and a member, with
 * only the default space and one decision) through the API.
 */

// E2E_API_URL: a backend on another port, for a run beside other local servers
const API_URL = process.env.E2E_API_URL || 'http://localhost:5002';
const PASSWORD = 'TestPass123';
const NOT_ALLOWED = 'Admins and stewards can create spaces.';

interface Org {
  domain: string;
  admin: string;
  steward: string;
  member: string;
}

async function createUser(email: string, role: string, domain: string, name: string): Promise<void> {
  const context = await request.newContext({ baseURL: API_URL });
  const response = await context.post('/api/test/create-user', {
    data: { email, password: PASSWORD, name, role, domain },
  });
  expect(response.ok(), `create ${email}: ${await response.text()}`).toBeTruthy();
  await context.dispose();
}

async function apiAs(email: string): Promise<APIRequestContext> {
  const context = await request.newContext({ baseURL: API_URL });
  const login = await context.post('/api/auth/login', { data: { email, password: PASSWORD } });
  expect(login.ok(), `log in ${email}: ${await login.text()}`).toBeTruthy();
  return context;
}

async function csrf(context: APIRequestContext): Promise<Record<string, string>> {
  const response = await context.get('/api/auth/csrf-token');
  const body = await response.json().catch(() => ({}));
  return { 'X-CSRF-Token': body.csrf_token || response.headers()['x-csrf-token'] || '' };
}

async function createOrganisation(): Promise<Org> {
  const domain = `newspace-${Date.now()}.test`;
  const org = { domain, admin: `admin@${domain}`, steward: `steward@${domain}`, member: `member@${domain}` };
  await createUser(org.admin, 'admin', domain, 'Amara Mensah');
  await createUser(org.steward, 'steward', domain, 'Sam Okoye');
  await createUser(org.member, 'user', domain, 'Joyce Lindqvist');

  // The admin's welcome dialog would cover the list; these people have seen it
  for (const email of [org.admin, org.steward]) {
    const context = await apiAs(email);
    const dismissed = await context.post('/api/user/dismiss-admin-onboarding', { headers: await csrf(context) });
    expect(dismissed.ok(), `dismiss onboarding: ${await dismissed.text()}`).toBeTruthy();
    await context.dispose();
  }

  const admin = await apiAs(org.admin);
  const created = await admin.post('/api/decisions', {
    data: {
      title: 'Use one supplier checklist for every new contract',
      context: 'Each team was keeping its own list.',
      decision: 'One checklist, kept by procurement.',
      consequences: 'Teams drop their own lists.',
      allow_duplicate: true,
    },
    headers: await csrf(admin),
  });
  expect(created.status(), `create decision: ${await created.text()}`).toBe(201);
  await admin.dispose();
  return org;
}

async function openList(page: Page, org: Org, email: string): Promise<void> {
  await loginAsUser(page, email, PASSWORD);
  await page.goto(`/${org.domain}`);
  await expect(page.getByTestId('decision-list-toolbar')).toBeVisible({ timeout: 15000 });
  await expect(page.locator('.decision-card').first()).toBeVisible({ timeout: 15000 });
}

async function openNewForm(page: Page, org: Org): Promise<void> {
  await page.goto(`/${org.domain}/decision/new`);
  await expect(page.locator('[data-testid="title-input"]')).toBeEditable({ timeout: 20000 });
  await expect(page.locator('mat-select[data-testid="spaces-select"]')).toContainText('General', { timeout: 10000 });
}

async function openSpacesSelect(page: Page): Promise<void> {
  await page.locator('mat-form-field', { has: page.locator('[data-testid="spaces-select"]') }).click();
  await expect(page.locator('mat-option').first()).toBeVisible({ timeout: 5000 });
}

function dialog(page: Page): Locator {
  return page.getByRole('dialog');
}

async function fillDialog(page: Page, name: string, description: string): Promise<void> {
  await expect(dialog(page)).toBeVisible();
  await expect(dialog(page).getByRole('heading', { name: 'New space' })).toBeVisible();
  await page.getByTestId('new-space-name').fill(name);
  await page.getByTestId('new-space-description').fill(description);
}

function snackbar(page: Page, text: string): Locator {
  return page.locator('.mat-mdc-snack-bar-label').filter({ hasText: text }).first();
}

test.describe('New space from the list and the form', () => {
  let org: Org;

  test.beforeAll(async () => {
    org = await createOrganisation();
  });

  test('admin-from-list: an admin creates a space from the Space menu and the list shows it, empty', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await openList(page, org, org.admin);
    const filter = page.getByTestId('space-filter');
    // Shown although the organisation has only its default space
    await expect(filter).toBeVisible();
    await filter.click();
    const entry = page.getByTestId('space-filter-new');
    await expect(entry).toHaveText(/New space…/);
    await expect(entry).toHaveAttribute('aria-disabled', 'false');
    await expect(page.getByTestId('space-filter-new-why')).toHaveCount(0);

    // Cancel: focus goes back to the Space button
    await entry.click();
    await expect(dialog(page)).toBeVisible();
    await page.getByTestId('new-space-cancel').click();
    await expect(dialog(page)).toHaveCount(0);
    await expect(filter).toBeFocused();

    await filter.click();
    await entry.click();

    // A name that is taken: the server's reason shows and the dialog stays open
    await fillDialog(page, 'General', '');
    await page.getByTestId('new-space-submit').click();
    await expect(page.getByTestId('new-space-error')).toContainText('A space with this name already exists');
    await expect(dialog(page)).toBeVisible();

    await fillDialog(page, 'Suppliers', 'Contracts, onboarding and reviews of the companies we buy from.');
    await page.getByTestId('new-space-submit').click();
    await expect(dialog(page)).toHaveCount(0);
    // Created: focus goes back to the Space button too
    await expect(filter).toBeFocused();

    await expect(snackbar(page, 'Space created')).toBeVisible();
    await expect(filter).toContainText('Suppliers');
    await expect(filter).toHaveClass(/active/);
    const empty = page.getByTestId('decision-list-empty');
    await expect(empty.getByRole('heading')).toHaveText('No decisions in Suppliers yet.');
    await expect(empty).toContainText('When you add a decision, choose this space in the Spaces field and it will appear here.');

    // The message does not cover the Clear filters button
    const clear = page.getByTestId('empty-clear-filters');
    const clearBox = await clear.boundingBox();
    const snackBox = await page.locator('.mat-mdc-snack-bar-container').first().boundingBox();
    expect(clearBox && snackBox).toBeTruthy();
    const overlaps = clearBox!.y < snackBox!.y + snackBox!.height && snackBox!.y < clearBox!.y + clearBox!.height &&
      clearBox!.x < snackBox!.x + snackBox!.width && snackBox!.x < clearBox!.x + clearBox!.width;
    expect(overlaps).toBeFalsy();

    await clear.click();
    await expect(page.locator('.decision-card')).toHaveCount(1);
    await expect(filter).not.toHaveClass(/active/);
  });

  test('admin-from-form: an admin creates a space from the Spaces field, without losing what was typed', async ({ page }) => {
    await loginAsUser(page, org.admin, PASSWORD);
    await openNewForm(page, org);
    const title = `Hold the monthly review on the first Tuesday ${Date.now()}`;
    await page.locator('[data-testid="title-input"]').fill(title);
    await page.locator('[data-testid="context-input"]').fill('Trustees asked for a fixed date.');

    await openSpacesSelect(page);
    const entry = page.getByTestId('spaces-select-new');
    await expect(page.locator('mat-option').last()).toHaveAttribute('data-testid', 'spaces-select-new');
    await expect(entry).toHaveAttribute('aria-disabled', 'false');
    await entry.click();

    await fillDialog(page, 'Trustees', 'Meetings, papers and votes of the board of trustees.');
    await page.getByTestId('new-space-submit').click();
    await expect(dialog(page)).toHaveCount(0);
    await expect(snackbar(page, 'Space created')).toBeVisible();

    const select = page.locator('mat-select[data-testid="spaces-select"]');
    // Focus goes back to the Spaces field
    await expect(select).toBeFocused();
    await expect(select).toContainText('General');
    await expect(select).toContainText('Trustees');
    await expect(page.locator('[data-testid="title-input"]')).toHaveValue(title);
    await expect(page.locator('[data-testid="context-input"]')).toHaveValue('Trustees asked for a fixed date.');

    // Cancelling the dialog changes nothing
    await openSpacesSelect(page);
    await page.getByTestId('spaces-select-new').click();
    await page.getByTestId('new-space-cancel').click();
    await expect(dialog(page)).toHaveCount(0);
    await expect(select).toBeFocused();
    await expect(select).toContainText('General');
    await expect(select).toContainText('Trustees');

    await page.locator('[data-testid="save-decision-button"]').click();
    await expect(snackbar(page, 'Decision created')).toBeVisible({ timeout: 10000 });
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
    const spaces = page.locator('[data-testid="decision-spaces"]');
    await expect(spaces).toContainText('General', { timeout: 20000 });
    await expect(spaces).toContainText('Trustees');
  });

  test('in-flight: Escape and a click beside the dialog do not close it while the space is being created', async ({ page }) => {
    await openList(page, org, org.admin);
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/spaces', async route => {
      if (route.request().method() === 'POST') {
        await held;
      }
      await route.continue();
    });

    await page.getByTestId('space-filter').click();
    await page.getByTestId('space-filter-new').click();
    await fillDialog(page, `Volunteers ${Date.now()}`, '');
    await page.getByTestId('new-space-submit').click();
    await expect(page.getByTestId('new-space-submit')).toBeDisabled();

    await page.keyboard.press('Escape');
    await page.mouse.click(10, 400);
    await expect(dialog(page)).toBeVisible();

    release();
    await expect(dialog(page)).toHaveCount(0);
    await expect(page.getByTestId('space-filter')).toContainText('Volunteers');
    await page.unroute('**/api/spaces');
  });

  test('form-keys: Ctrl+A ticks all spaces and then none, Shift+arrow passes over New space…, Enter opens it', async ({ page }) => {
    // At least two spaces, whatever ran before
    const admin = await apiAs(org.admin);
    const extra = await admin.post('/api/spaces', { data: { name: `Allotments ${Date.now()}` }, headers: await csrf(admin) });
    expect(extra.status(), await extra.text()).toBe(201);
    await admin.dispose();

    await loginAsUser(page, org.admin, PASSWORD);
    await openNewForm(page, org);
    const select = page.locator('mat-select[data-testid="spaces-select"]');
    const realOptions = page.locator('mat-option:not([data-testid="spaces-select-new"])');
    await openSpacesSelect(page);
    const count = await realOptions.count();
    expect(count).toBeGreaterThan(1);

    await page.keyboard.press('Control+a');
    await expect(page.locator('mat-option[aria-selected="true"]')).toHaveCount(count);
    await expect(page.getByTestId('spaces-select-new')).toHaveAttribute('aria-selected', 'false');
    await expect(dialog(page)).toHaveCount(0);

    await page.keyboard.press('Control+a');
    await expect(page.locator('mat-option[aria-selected="true"]')).toHaveCount(0);
    await expect(dialog(page)).toHaveCount(0);

    // Shift+arrow onto New space… ticks nothing and opens nothing
    await page.keyboard.press('End');
    await page.keyboard.press('ArrowUp');
    await page.keyboard.press('Shift+ArrowDown');
    const newOptionId = await page.getByTestId('spaces-select-new').getAttribute('id');
    await expect(select).toHaveAttribute('aria-activedescendant', newOptionId!);
    await expect(page.getByTestId('spaces-select-new')).toHaveAttribute('aria-selected', 'false');
    await expect(dialog(page)).toHaveCount(0);
    await expect(page.locator('mat-option').first()).toBeVisible();

    // Enter on it opens the dialog
    await page.keyboard.press('Enter');
    await expect(dialog(page)).toBeVisible();
    await page.getByTestId('new-space-cancel').click();
    await expect(dialog(page)).toHaveCount(0);
    await expect(select).toBeFocused();
  });

  test('steward: a steward gets the active entry too', async ({ page }) => {
    await openList(page, org, org.steward);
    await page.getByTestId('space-filter').click();
    await expect(page.getByTestId('space-filter-new')).toHaveAttribute('aria-disabled', 'false');
    await page.getByTestId('space-filter-new').click();
    await expect(dialog(page)).toBeVisible();
    await page.getByTestId('new-space-cancel').click();
    await expect(dialog(page)).toHaveCount(0);
    await expect(page.getByTestId('space-filter')).toBeFocused();
  });

  test('member: a member sees the entry greyed with the reason, and cannot create a space', async ({ page }) => {
    await openList(page, org, org.member);

    // The list
    await page.getByTestId('space-filter').click();
    const entry = page.getByTestId('space-filter-new');
    await expect(entry).toHaveAttribute('aria-disabled', 'true');
    await expect(entry).toHaveAccessibleName('New space…');
    await expect(entry).toHaveAccessibleDescription(NOT_ALLOWED);
    await expect(page.getByTestId('space-filter-new-why')).toBeVisible();
    await expect(page.getByTestId('space-filter-new-why')).toHaveText(NOT_ALLOWED);
    // Once the menu has opened and put focus in itself, as it is before a person can click.
    // Playwright waits for an aria-disabled element to be enabled; a person can still click it
    await expect(page.getByRole('menuitemradio', { name: 'All spaces' })).toBeFocused();
    // force skips Playwright's wait for the menu's opening animation to end, so wait for it here
    await page.waitForTimeout(300);
    await entry.click({ force: true });
    await expect(dialog(page)).toHaveCount(0);
    // The menu stays open; the entry can be reached with the arrow keys
    await expect(entry).toBeVisible();
    // Focus stays in the open menu after the click
    await expect(entry).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(entry).toHaveCount(0);

    // The keyboard reaches the entry, and Enter on it does nothing
    await page.getByTestId('space-filter').focus();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('menuitemradio', { name: 'All spaces' })).toBeFocused();
    await page.keyboard.press('End');
    await expect(entry).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(dialog(page)).toHaveCount(0);
    await expect(entry).toBeVisible();
    await page.keyboard.press('Escape');

    // The form
    await openNewForm(page, org);
    await openSpacesSelect(page);
    const option = page.getByTestId('spaces-select-new');
    await expect(option).toHaveAttribute('aria-disabled', 'true');
    await expect(page.getByTestId('spaces-select-new-why')).toBeVisible();
    await expect(page.getByTestId('spaces-select-new-why')).toHaveText(NOT_ALLOWED);
    await page.waitForTimeout(300);
    await option.click({ force: true });
    await expect(dialog(page)).toHaveCount(0);
    // The arrow keys reach it, so a screen reader reads it with its reason; Enter does nothing
    await page.keyboard.press('End');
    const optionId = await option.getAttribute('id');
    await expect(page.locator('mat-select[data-testid="spaces-select"]')).toHaveAttribute('aria-activedescendant', optionId!);
    await page.keyboard.press('Enter');
    await expect(dialog(page)).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(page.locator('mat-select[data-testid="spaces-select"]')).toHaveText(/General/);

    // And the server refuses it too
    const member = await apiAs(org.member);
    const refused = await member.post('/api/spaces', { data: { name: 'Not allowed' }, headers: await csrf(member) });
    expect(refused.status()).toBe(403);
    await member.dispose();
  });
});
