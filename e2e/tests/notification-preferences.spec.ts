import { test, expect, request as playwrightRequest, APIRequestContext, Page } from '@playwright/test';
import { loginAsUser } from '../fixtures/auth';

// E2E tests use port 5002 to avoid conflicts with development backend on 5001
const API_URL = process.env.E2E_API_URL || 'http://localhost:5002';
const PASSWORD = 'TestPass123';

/**
 * Notification preferences on the profile page. Someone who never saved them
 * is emailed with the defaults (new decisions and status changes, not edits),
 * and the page shows exactly that before anything is saved. A change is
 * saved at once and kept after a reload.
 *
 * Each test creates its own organisation and member, so nobody has saved
 * preferences before.
 */

let counter = 0;

async function createMember(request: APIRequestContext): Promise<{ email: string; domain: string }> {
  counter += 1;
  const domain = `prefs-${Date.now()}-${counter}.test`;
  const email = `member@${domain}`;
  const response = await request.post(`${API_URL}/api/test/create-user`, {
    data: { email, password: PASSWORD, name: 'Prefs Member', role: 'user', domain },
  });
  expect(response.ok()).toBeTruthy();
  return { email, domain };
}

function toggle(page: Page, testId: string) {
  return page.getByTestId(testId).getByRole('switch');
}

async function openProfile(page: Page, domain: string): Promise<void> {
  await page.goto(`/${domain}/profile`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('notify-create-toggle')).toBeVisible({ timeout: 15000 });
}

test.describe('Notification preferences', () => {
  test('notification-defaults: new decisions and status changes are on before anything is saved, and a change is kept', async ({ page, request }) => {
    const member = await createMember(request);
    await loginAsUser(page, member.email, PASSWORD);
    await openProfile(page, member.domain);

    await expect(toggle(page, 'notify-create-toggle')).toBeChecked();
    await expect(toggle(page, 'notify-update-toggle')).not.toBeChecked();
    await expect(toggle(page, 'notify-status-toggle')).toBeChecked();

    const saved = page.waitForResponse(response =>
      response.url().includes('/api/user/subscription') && response.request().method() === 'PUT');
    await toggle(page, 'notify-create-toggle').click();
    const response = await saved;
    expect(response.ok()).toBeTruthy();
    expect((await response.json()).notify_on_create).toBe(false);

    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('notify-create-toggle')).toBeVisible({ timeout: 15000 });
    await expect(toggle(page, 'notify-create-toggle')).not.toBeChecked();
    await expect(toggle(page, 'notify-update-toggle')).not.toBeChecked();
    await expect(toggle(page, 'notify-status-toggle')).toBeChecked();
  });
});

/**
 * The "Spaces" part under the three switches: "All spaces" (the default) or
 * "Only the spaces I choose" with the organisation's spaces as checkboxes.
 * Hidden when the organisation has only its default space. When every chosen
 * space has been deleted, the profile says so and shows nothing ticked.
 */

async function createSpacedOrganisation(spaceNames: string[]): Promise<{
  domain: string; admin: string; member: string; spaces: Record<string, number>;
}> {
  counter += 1;
  const domain = `prefs-spaces-${Date.now()}-${counter}.test`;
  const admin = `admin@${domain}`;
  const member = `member@${domain}`;
  const setup = await playwrightRequest.newContext({ baseURL: API_URL });
  for (const [email, role, name] of [[admin, 'admin', 'Spaces Admin'], [member, 'user', 'Spaces Member']]) {
    const created = await setup.post('/api/test/create-user', { data: { email, password: PASSWORD, name, role, domain } });
    expect(created.ok(), `create ${email}: ${await created.text()}`).toBeTruthy();
  }
  await setup.dispose();

  const context = await apiAs(admin);
  for (const name of spaceNames) {
    const created = await context.post('/api/spaces', { data: { name }, headers: await csrf(context) });
    expect(created.status(), `create space ${name}: ${await created.text()}`).toBe(201);
  }
  const spaces: Record<string, number> = {};
  for (const space of await (await context.get('/api/spaces')).json()) {
    spaces[space.name] = space.id;
  }
  await context.dispose();
  return { domain, admin, member, spaces };
}

async function apiAs(email: string): Promise<APIRequestContext> {
  const context = await playwrightRequest.newContext({ baseURL: API_URL });
  const login = await context.post('/api/auth/login', { data: { email, password: PASSWORD } });
  expect(login.ok(), `log in ${email}: ${await login.text()}`).toBeTruthy();
  return context;
}

async function csrf(context: APIRequestContext): Promise<Record<string, string>> {
  const response = await context.get('/api/auth/csrf-token');
  const body = await response.json().catch(() => ({}));
  return { 'X-CSRF-Token': body.csrf_token || response.headers()['x-csrf-token'] || '' };
}

function savedPreferences(page: Page) {
  return page.waitForResponse(response =>
    response.url().includes('/api/user/subscription') && response.request().method() === 'PUT');
}

test.describe('Notification preferences: spaces', () => {
  test('spaces-choice: all spaces by default; choosing spaces is saved once one is ticked and kept', async ({ page }) => {
    const org = await createSpacedOrganisation(['Finance', 'People']);
    await loginAsUser(page, org.member, PASSWORD);
    await openProfile(page, org.domain);

    const part = page.getByTestId('notify-spaces');
    await expect(part).toBeVisible();
    await expect(part.getByRole('group', { name: 'Spaces to hear about' })).toHaveCount(0);
    await expect(part.getByRole('radio', { name: 'All spaces' })).toBeChecked();
    await expect(part.getByRole('radio', { name: 'Only the spaces I choose' })).not.toBeChecked();

    // Choosing spaces with nothing ticked saves nothing yet
    await part.getByRole('radio', { name: 'Only the spaces I choose' }).check();
    await expect(page.getByTestId('notify-spaces-none')).toBeVisible();
    const list = part.getByRole('group', { name: 'Spaces to hear about' });
    await expect(list.getByRole('checkbox')).toHaveCount(3);

    // By keyboard: Tab to the Finance box and tick it with the space bar
    const saved = savedPreferences(page);
    await list.getByRole('checkbox', { name: 'Finance' }).focus();
    await page.keyboard.press('Space');
    const response = await saved;
    expect(response.ok()).toBeTruthy();
    const body = await response.json();
    expect(body.space_scope).toBe('selected');
    expect(body.space_ids).toEqual([org.spaces['Finance']]);
    await expect(page.getByTestId('notify-spaces-none')).toHaveCount(0);

    // Switching an event off keeps the space choice
    const switched = savedPreferences(page);
    await toggle(page, 'notify-create-toggle').click();
    expect((await (await switched).json()).space_ids).toEqual([org.spaces['Finance']]);

    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('notify-create-toggle')).toBeVisible({ timeout: 15000 });
    await expect(part.getByRole('radio', { name: 'Only the spaces I choose' })).toBeChecked();
    await expect(list.getByRole('checkbox', { name: 'Finance' })).toBeChecked();
    await expect(list.getByRole('checkbox', { name: 'People' })).not.toBeChecked();
    await expect(toggle(page, 'notify-create-toggle')).not.toBeChecked();

    // Unticking the last space saves nothing and says what still applies
    await list.getByRole('checkbox', { name: 'Finance' }).uncheck();
    await expect(page.getByTestId('notify-spaces-none')).toHaveText(
      'You still get emails about Finance until you tick another space or choose all spaces.');

    // Back to all spaces
    const all = savedPreferences(page);
    await part.getByRole('radio', { name: 'All spaces' }).check();
    const allBody = await (await all).json();
    expect(allBody.space_scope).toBe('all');
    expect(allBody.space_ids).toEqual([]);
    await expect(list).toHaveCount(0);
  });

  test('spaces-hidden: an organisation with only its default space shows no spaces part', async ({ page, request }) => {
    const member = await createMember(request);
    await loginAsUser(page, member.email, PASSWORD);
    await openProfile(page, member.domain);

    await expect(page.getByTestId('notify-status-toggle')).toBeVisible();
    await expect(page.getByTestId('notify-spaces')).toHaveCount(0);
  });

  test('spaces-deleted: when every chosen space is deleted the profile says so and nothing is ticked', async ({ page }) => {
    const org = await createSpacedOrganisation(['Finance']);
    const member = await apiAs(org.member);
    const chosen = await member.put('/api/user/subscription', {
      data: { space_scope: 'selected', space_ids: [org.spaces['Finance']] }, headers: await csrf(member),
    });
    expect(chosen.ok(), await chosen.text()).toBeTruthy();
    await member.dispose();
    const admin = await apiAs(org.admin);
    const deleted = await admin.delete(`/api/spaces/${org.spaces['Finance']}`, { headers: await csrf(admin) });
    expect(deleted.ok(), await deleted.text()).toBeTruthy();
    await admin.dispose();

    await loginAsUser(page, org.member, PASSWORD);
    await openProfile(page, org.domain);

    // Still shown, though only the default space is left, so the person can see why
    const part = page.getByTestId('notify-spaces');
    await expect(part).toBeVisible();
    await expect(page.getByTestId('notify-spaces-gone')).toContainText('The spaces you chose have been deleted');
    await expect(part.getByRole('radio', { name: 'Only the spaces I choose' })).toBeChecked();
    const list = part.getByRole('group', { name: 'Spaces to hear about' });
    await expect(list.getByRole('checkbox')).toHaveCount(1);
    await expect(list.getByRole('checkbox', { name: 'Finance' })).toHaveCount(0);
    await expect(list.getByRole('checkbox').first()).not.toBeChecked();

    // Ticking the remaining space ends the notice
    const saved = savedPreferences(page);
    await list.getByRole('checkbox').first().check();
    expect((await (await saved).json()).spaces_no_longer_exist).toBe(false);
    await expect(page.getByTestId('notify-spaces-gone')).toHaveCount(0);
  });
});
