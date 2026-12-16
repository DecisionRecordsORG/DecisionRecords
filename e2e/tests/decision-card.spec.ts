import { test, expect, request, APIRequestContext, Page } from '@playwright/test';
import { loginAsUser } from '../fixtures/auth';

/**
 * The decision card on the list: the id and type on the first line, the title
 * (two lines at most), a two-line preview and one line of facts (status,
 * author, date). The status appears once. Cards in a row are the same height
 * with the facts on the bottom edge, and the title link opens the decision page,
 * by click or keyboard.
 */

const API_URL = process.env.E2E_API_URL || 'http://localhost:5002';
const PASSWORD = 'TestPass123';
const LONG_TITLE =
  'Consolidate the booking, payment reconciliation and partner notification services behind one internal gateway with per-region rate limits and a shared retry policy';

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

async function createDecision(context: APIRequestContext, title: string, extra: Record<string, unknown> = {}): Promise<void> {
  const response = await context.post('/api/decisions', {
    data: {
      title,
      context: `Context of ${title}. `.repeat(6),
      decision: `Decision of ${title}.`,
      consequences: `Consequences of ${title}.`,
      allow_duplicate: true,
      ...extra,
    },
    headers: await csrf(context),
  });
  expect(response.status(), `create "${title}": ${await response.text()}`).toBe(201);
}

/** A new organisation with a member and three decisions, one with a long title and a long type. */
async function createOrganisation(): Promise<{ domain: string; member: string }> {
  const domain = `cards-${Date.now()}.test`;
  const member = `member@${domain}`;
  const setup = await request.newContext({ baseURL: API_URL });
  const created = await setup.post('/api/test/create-user', {
    data: { email: member, password: PASSWORD, name: 'Card Member', role: 'user', domain },
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  await setup.dispose();

  const api = await apiAs(member);
  await createDecision(api, 'Adopt a travel policy', { status: 'accepted', decision_type: 'Policy' });
  await createDecision(api, LONG_TITLE, { decision_type: 'Pricing and commercial terms' });
  await createDecision(api, 'Move the stand-up to ten');
  await api.dispose();
  return { domain, member };
}

async function openList(page: Page, org: { domain: string; member: string }): Promise<void> {
  await loginAsUser(page, org.member, PASSWORD);
  await page.goto(`/${org.domain}`);
  await expect(page.locator('.decision-card')).toHaveCount(3, { timeout: 15000 });
}

test.describe('Decision card', () => {
  let org: { domain: string; member: string };

  test.beforeAll(async () => {
    org = await createOrganisation();
  });

  test('card-content: id and type first, the status once with its word, author and date on one line', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openList(page, org);
    const card = page.locator('.decision-card', { hasText: 'Adopt a travel policy' });

    await expect(card.locator('.card-kicker [data-testid="decision-card-type"]')).toHaveText('Policy');
    await expect(card.locator('[data-testid="decision-card-id"]')).toHaveText(/\S+-\d+/);
    await expect(card.locator('.status-chip')).toHaveCount(1);
    await expect(card.locator('.status-chip')).toContainText('Accepted');
    await expect(card.locator('[data-testid="decision-card-author"]')).toHaveText('Card Member');
    await expect(card.locator('[data-testid="decision-card-date"]')).toHaveAttribute('datetime', /\d{4}-\d{2}-\d{2}/);

    // The facts are one line, and the long type does not push into it
    const facts = await card.locator('[data-testid="decision-card-facts"]').boundingBox();
    expect(facts!.height).toBeLessThanOrEqual(24 + 14 + 2);
  });

  test('card-layout: titles and previews stop at two lines, and cards in a row share height and footer line', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openList(page, org);
    const long = page.locator('.decision-card', { hasText: 'Consolidate the booking' });

    const lines = async (selector: string) => long.locator(selector).evaluate(element => {
      const style = getComputedStyle(element);
      return Math.round(element.getBoundingClientRect().height / parseFloat(style.lineHeight));
    });
    expect(await lines('.card-open')).toBeLessThanOrEqual(2);
    expect(await lines('.context-preview')).toBeLessThanOrEqual(2);
    // The type is in full in its tooltip
    await expect(long.locator('[data-testid="decision-card-type"]')).toHaveAttribute('title', 'Pricing and commercial terms');

    const boxes = await page.locator('.decision-card').evaluateAll(cards => cards.map(card => {
      const box = card.getBoundingClientRect();
      const facts = card.querySelector('[data-testid="decision-card-facts"]')!.getBoundingClientRect();
      return { top: Math.round(box.top), height: Math.round(box.height), factsBottom: Math.round(box.bottom - facts.bottom) };
    }));
    const firstRow = boxes.filter(box => box.top === boxes[0].top);
    expect(firstRow.length).toBe(3);
    expect(new Set(firstRow.map(box => box.height)).size).toBe(1);
    expect(new Set(firstRow.map(box => box.factsBottom)).size).toBe(1);
  });

  test('card-open: a click anywhere on the card and Enter on its title open the decision page', async ({ page }) => {
    await openList(page, org);
    const card = page.locator('.decision-card', { hasText: 'Move the stand-up to ten' });
    const title = page.locator('[data-testid="decision-title"]');

    // Near the bottom-left corner, on the facts line: the title link covers the whole card
    const box = await card.boundingBox();
    await card.click({ position: { x: 24, y: box!.height - 20 } });
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
    await expect(title).toHaveText('Move the stand-up to ten', { timeout: 20000 });
    await expect(page.locator('mat-dialog-container')).toHaveCount(0);
    await page.goBack();
    await expect(page.locator('.decision-card')).toHaveCount(3, { timeout: 15000 });

    const open = card.locator('[data-testid="decision-card-open"]');
    await expect(open).toHaveAttribute('href', /\/decision\/\d+$/);
    // The last input was a mouse click: a key press first, so the browser treats the
    // focus as keyboard focus and shows the focus ring (:focus-visible), as for a Tab
    await page.keyboard.press('Shift');
    await open.focus();
    const outline = await card.evaluate(element => getComputedStyle(element).outlineStyle);
    expect(outline).toBe('solid');
    await page.keyboard.press('Enter');
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
    await expect(title).toHaveText('Move the stand-up to ten', { timeout: 20000 });
  });

  test('card-phone: at 360 px the card fits and the facts stay on one line', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 780 });
    await openList(page, org);

    expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBeFalsy();
    for (const facts of await page.locator('[data-testid="decision-card-facts"]').all()) {
      const box = await facts.boundingBox();
      expect(box!.height).toBeLessThanOrEqual(24 + 14 + 2);
    }
  });
});
