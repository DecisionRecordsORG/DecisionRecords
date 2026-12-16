import { test, expect, request, APIRequestContext, Page } from '@playwright/test';
import { loginAsUser } from '../fixtures/auth';

/**
 * The decision list's toolbar: one row above the list with the search, the
 * status segments, "My decisions", the type menu, the count and "Clear
 * filters"; on a phone the filters open from one "Filters" button. The page
 * title is the organisation's name.
 *
 * The test makes its own organisation (an admin and a member) and its
 * decisions through the API, so the counts are exact.
 */

const API_URL = process.env.E2E_API_URL || 'http://localhost:5002';
const PASSWORD = 'TestPass123';

interface Org {
  domain: string;
  admin: string;
  member: string;
}

async function createUser(email: string, role: string, domain: string): Promise<void> {
  const context = await request.newContext({ baseURL: API_URL });
  const response = await context.post('/api/test/create-user', {
    data: { email, password: PASSWORD, name: role === 'admin' ? 'Toolbar Admin' : 'Toolbar Member', role, domain },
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

async function createDecision(
  context: APIRequestContext,
  title: string,
  extra: Record<string, unknown> = {}
): Promise<number> {
  const response = await context.post('/api/decisions', {
    data: {
      title,
      context: `Context of ${title}.`,
      decision: `Decision of ${title}.`,
      consequences: `Consequences of ${title}.`,
      allow_duplicate: true,
      ...extra,
    },
    headers: await csrf(context),
  });
  expect(response.status(), `create "${title}": ${await response.text()}`).toBe(201);
  return (await response.json()).id;
}

/**
 * A new organisation with four decisions:
 * - Adopt a travel policy: admin, accepted, type Policy
 * - Raise the hardware budget: admin, proposed, type Spending
 * - Retire the old intranet: admin, archived, no type
 * - Move the stand-up to ten: member, proposed, no type
 */
async function createOrganisation(): Promise<Org> {
  const domain = `toolbar-${Date.now()}.test`;
  const org = { domain, admin: `admin@${domain}`, member: `member@${domain}` };
  await createUser(org.admin, 'admin', domain);
  await createUser(org.member, 'user', domain);

  const admin = await apiAs(org.admin);
  await createDecision(admin, 'Adopt a travel policy', { status: 'accepted', decision_type: 'Policy' });
  await createDecision(admin, 'Raise the hardware budget', { decision_type: 'Spending' });
  const intranet = await createDecision(admin, 'Retire the old intranet');
  const archived = await admin.post(`/api/decisions/${intranet}/status`, {
    data: { status: 'archived', note: 'Replaced by the new site.' },
    headers: await csrf(admin),
  });
  expect(archived.ok(), `archive: ${await archived.text()}`).toBeTruthy();
  await admin.dispose();

  const member = await apiAs(org.member);
  await createDecision(member, 'Move the stand-up to ten');
  await member.dispose();
  return org;
}

/** Sign in as the organisation's member and wait for its list. */
async function openList(page: Page, org: Org): Promise<void> {
  await loginAsUser(page, org.member, PASSWORD);
  await page.goto(`/${org.domain}`);
  await expect(page.getByTestId('decision-list-toolbar')).toBeVisible({ timeout: 15000 });
  await expect(page.locator('.decision-card')).toHaveCount(4, { timeout: 15000 });
}

function cards(page: Page) {
  return page.locator('.decision-card');
}

function count(page: Page) {
  return page.getByTestId('decision-count');
}

test.describe('Decision list toolbar', () => {
  let org: Org;

  test.beforeAll(async () => {
    org = await createOrganisation();
  });

  test('page-title: the title is the organisation name and the filters are one row above the list', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openList(page, org);

    const label = org.domain.split('.')[0];
    const expectedName = `${label.charAt(0).toUpperCase()}${label.slice(1)} Organization`;
    await expect(page.getByTestId('decision-list-title')).toHaveText(expectedName);
    await expect(page.getByText('Track and manage your decision records')).toHaveCount(0);
    await expect(count(page)).toHaveText(/^\s*4 decisions\s*$/);

    // One row: search, segments, my decisions, type and count share one line
    const toolbar = await page.getByTestId('decision-list-toolbar').boundingBox();
    expect(toolbar!.height).toBeLessThanOrEqual(48);
    const firstCard = await cards(page).first().boundingBox();
    expect(firstCard!.y - (toolbar!.y + toolbar!.height)).toBeLessThanOrEqual(32);
    await expect(page.getByTestId('filters-toggle')).toBeHidden();
  });

  test('status-filter: each status segment narrows the list and the count follows', async ({ page }) => {
    await openList(page, org);
    const expected: Record<string, number> = { proposed: 2, accepted: 1, archived: 1, superseded: 0 };

    for (const [status, number] of Object.entries(expected)) {
      await page.getByTestId(`status-filter-${status}`).click();
      await expect(page.getByTestId(`status-filter-${status}`).locator('button')).toHaveAttribute('aria-checked', 'true');
      if (number === 0) {
        await expect(cards(page)).toHaveCount(0);
        await expect(page.getByTestId('decision-list-empty')).toContainText('No matching decisions');
      } else {
        await expect(cards(page)).toHaveCount(number);
        for (const card of await cards(page).all()) {
          await expect(card.locator('.status-chip')).toContainText(new RegExp(status, 'i'));
        }
      }
      await expect(count(page)).toContainText(`${number} of 4 decisions`);
    }

    await page.getByTestId('status-filter-all').click();
    await expect(cards(page)).toHaveCount(4);
    await expect(page.getByTestId('clear-filters')).toHaveCount(0);
  });

  test('search: narrows the list, echoes a search with no result, and Escape clears it', async ({ page }) => {
    await openList(page, org);
    const search = page.getByTestId('decision-search');

    await search.fill('budget');
    await expect(cards(page)).toHaveCount(1);
    await expect(cards(page).first()).toContainText('Raise the hardware budget');
    await expect(count(page)).toContainText('1 of 4 decisions');

    await search.fill('zebra crossing');
    await expect(cards(page)).toHaveCount(0);
    await expect(page.getByTestId('decision-list-empty')).toContainText('“zebra crossing”');

    await search.press('Escape');
    await expect(search).toHaveValue('');
    await expect(cards(page)).toHaveCount(4);
  });

  test('my-decisions-and-type: the toggle and the type menu narrow the list, and Clear filters resets everything at once', async ({ page }) => {
    await openList(page, org);

    await page.getByTestId('my-decisions-filter').click();
    await expect(page.getByTestId('my-decisions-filter').locator('button')).toHaveAttribute('aria-pressed', 'true');
    await expect(cards(page)).toHaveCount(1);
    await expect(cards(page).first()).toContainText('Move the stand-up to ten');
    await page.getByTestId('my-decisions-filter').click();
    await expect(cards(page)).toHaveCount(4);

    await page.getByTestId('type-filter').click();
    await page.getByRole('menuitemradio', { name: 'Spending' }).click();
    await expect(page.getByTestId('type-filter')).toContainText('Spending');
    await expect(page.getByTestId('type-filter')).toHaveClass(/active/);
    await expect(cards(page)).toHaveCount(1);
    await expect(cards(page).first()).toContainText('Raise the hardware budget');

    await page.getByTestId('type-filter').click();
    await page.getByRole('menuitemradio', { name: 'No type' }).click();
    await expect(cards(page)).toHaveCount(2);

    await page.getByTestId('status-filter-proposed').click();
    await page.getByTestId('decision-search').fill('stand-up');
    await expect(cards(page)).toHaveCount(1);

    await page.getByTestId('clear-filters').click();
    await expect(cards(page)).toHaveCount(4);
    await expect(page.getByTestId('decision-search')).toHaveValue('');
    await expect(page.getByTestId('status-filter-all').locator('button')).toHaveAttribute('aria-checked', 'true');
    await expect(page.getByTestId('type-filter')).toContainText('All');
    await expect(page.getByTestId('clear-filters')).toHaveCount(0);
  });

  test('keyboard: "/" goes to the search, arrow keys move between statuses, and the type menu works from the keyboard', async ({ page }) => {
    await openList(page, org);
    await page.locator('body').click({ position: { x: 5, y: 300 } });

    await page.keyboard.press('/');
    await expect(page.getByTestId('decision-search')).toBeFocused();

    // Tab from the search reaches the status segments; arrows move and select, as in a radio group
    await page.keyboard.press('Tab');
    const all = page.getByTestId('status-filter-all').locator('button');
    await expect(all).toBeFocused();
    const outline = await all.evaluate(element => getComputedStyle(element).outlineStyle);
    expect(outline).not.toBe('none');
    await page.keyboard.press('ArrowRight');
    await expect(page.getByTestId('status-filter-proposed').locator('button')).toBeFocused();
    await page.keyboard.press('Space');
    await expect(cards(page)).toHaveCount(2);

    // The type menu opens with Enter and a type is chosen with the arrow keys
    await page.getByTestId('type-filter').focus();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('menuitemradio', { name: 'All types' })).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    await expect(page.getByRole('menuitemradio', { name: 'Policy' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page.getByTestId('type-filter')).toContainText('Policy');
    // Proposed and Policy: nothing matches
    await expect(page.getByTestId('decision-list-empty')).toBeVisible();
  });

  test('phone: the filters open from one button that counts the active ones, and nothing is wider than the screen', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 780 });
    await openList(page, org);

    const toggle = page.getByTestId('filters-toggle');
    await expect(toggle).toBeVisible();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await expect(page.getByTestId('status-filter')).toBeHidden();

    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByTestId('status-filter')).toBeVisible();
    await page.getByTestId('status-filter-accepted').click();
    await page.getByTestId('my-decisions-filter').click();
    await expect(toggle).toHaveAttribute('aria-label', 'Filters, 2 active');
    await expect(toggle).toContainText('2');

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(overflow).toBeFalsy();

    await toggle.click();
    await expect(page.getByTestId('status-filter')).toBeHidden();
    await page.getByTestId('clear-filters').click();
    await expect(toggle).toHaveAttribute('aria-label', 'Filters');
    await expect(cards(page)).toHaveCount(4);
  });
});
