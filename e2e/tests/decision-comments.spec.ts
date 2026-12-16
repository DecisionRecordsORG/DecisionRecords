import { test, expect, request, APIRequestContext, Locator, Page } from '@playwright/test';
import { loginAsUser } from '../fixtures/auth';

/**
 * Comments on the decision page.
 *
 * Under the three text sections, a "Comments" section lists the decision's comments
 * oldest first, each with its author, its date and, when it was not written in the web
 * app, where it came from ("via an AI client"). Anyone who can open the decision can
 * comment. The author can delete their own comment; admins and stewards can delete
 * anyone's. test-org.com is a mature organisation, so a member is not a moderator there.
 *
 * Decisions and comments by other people are prepared through the API.
 */

const API_URL = process.env.E2E_API_URL || 'http://localhost:5002';
const TENANT = 'test-org.com';
const PASSWORD = 'TestPass123';
const ADMIN = 'admin@test-org.com';
const MEMBER = 'user@test-org.com';

interface CreatedDecision {
  id: number;
  display_id: string;
  title: string;
}

async function apiAs(email: string): Promise<APIRequestContext> {
  const context = await request.newContext({ baseURL: API_URL });
  const login = await context.post('/api/auth/login', { data: { email, password: PASSWORD } });
  expect(login.ok(), `log in ${email}: ${await login.text()}`).toBeTruthy();
  return context;
}

async function csrfHeaders(context: APIRequestContext): Promise<Record<string, string>> {
  const response = await context.get('/api/auth/csrf-token');
  const body = await response.json().catch(() => ({}));
  return { 'X-CSRF-Token': body.csrf_token || response.headers()['x-csrf-token'] || '' };
}

async function createDecision(context: APIRequestContext, title: string): Promise<CreatedDecision> {
  const response = await context.post('/api/decisions', {
    data: { title, context: 'Why it came up.', decision: 'What was agreed.', consequences: 'What follows.',
            allow_duplicate: true },
    headers: await csrfHeaders(context)
  });
  expect(response.status(), `create "${title}": ${await response.text()}`).toBe(201);
  return response.json();
}

async function addComment(context: APIRequestContext, decisionId: number, body: string): Promise<number> {
  const response = await context.post(`/api/decisions/${decisionId}/comments`, {
    data: { body }, headers: await csrfHeaders(context)
  });
  expect(response.status(), `comment: ${await response.text()}`).toBe(201);
  return (await response.json()).id;
}

async function answerConsent(page: Page): Promise<void> {
  const reject = page.locator('[data-testid="analytics-notice-reject"]');
  if (await reject.isVisible().catch(() => false)) {
    await reject.click();
    await expect(reject).toBeHidden();
  }
}

async function openDecisionPage(page: Page, id: number): Promise<void> {
  await page.goto(`/${TENANT}/decision/${id}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible({ timeout: 20000 });
  await answerConsent(page);
}

function comments(page: Page): Locator {
  return page.locator('[data-testid="decision-comments"] [data-testid="comment"]');
}

/** Today as the page writes dates: "16 December 2026". */
function today(): string {
  return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }).format(new Date());
}

test.describe('Decision comments', () => {
  let admin: APIRequestContext;
  let member: APIRequestContext;

  test.beforeAll(async () => {
    admin = await apiAs(ADMIN);
    member = await apiAs(MEMBER);
  });

  test.afterAll(async () => {
    await admin.dispose();
    await member.dispose();
  });

  test('empty-state: a decision without comments says so in one line, under the text', async ({ page }) => {
    const created = await createDecision(admin, 'Comments empty ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    const section = page.locator('[data-testid="decision-document"] [data-testid="decision-comments"]');
    await expect(section.locator('h2')).toHaveText('Comments');
    await expect(section.locator('[data-testid="comments-empty"]')).toHaveText('No comments yet.');
    await expect(section.locator('[data-testid="comments-count"]')).toHaveCount(0);
    await expect(page.locator('aside [data-testid="decision-comments"]')).toHaveCount(0);
    await expect(page.getByLabel('Add a comment')).toBeVisible();
  });

  test('add-comment: a member posts a comment and sees it with their name, the date and its line breaks', async ({ page }) => {
    const created = await createDecision(admin, 'Comments add ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    const box = page.getByLabel('Add a comment');
    await box.fill('We checked this with the night shift.\nThey agree, with one change to the rota.');
    await page.locator('[data-testid="comment-submit"]').click();

    await expect(comments(page)).toHaveCount(1);
    const item = comments(page).first();
    await expect(item.locator('[data-testid="comment-author"]')).toHaveText('Test User');
    await expect(item.locator('[data-testid="comment-date"]')).toHaveText(today());
    await expect(item.locator('[data-testid="comment-channel"]')).toHaveCount(0);
    const body = await item.locator('[data-testid="comment-text"]').evaluate((element) => (element as HTMLElement).innerText);
    expect(body).toBe('We checked this with the night shift.\nThey agree, with one change to the rota.');
    await expect(page.locator('[data-testid="comments-count"]')).toContainText('1');
    await expect(page.locator('[data-testid="comments-empty"]')).toHaveCount(0);

    // The box is empty and keeps the focus; the new comment is announced politely
    await expect(box).toHaveValue('');
    await expect(box).toBeFocused();
    await expect(page.locator('[data-testid="comments-announcement"]')).toHaveText('Comment posted.');
    await expect(page.locator('[data-testid="comments-announcement"]')).toHaveAttribute('aria-live', 'polite');

    // It is there after a reload, and the list counts it
    await openDecisionPage(page, created.id);
    await expect(comments(page)).toHaveCount(1);
    const list = await (await member.get('/api/decisions')).json();
    expect(list.find((d: { id: number }) => d.id === created.id).comment_count).toBe(1);
  });

  test('empty-comment: posting an empty box says what to do and sends nothing', async ({ page }) => {
    const created = await createDecision(admin, 'Comments empty post ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    await page.locator('[data-testid="comment-submit"]').click();
    await expect(page.locator('[data-testid="comment-error"]')).toHaveText('Write something before posting the comment.');
    await expect(page.getByLabel('Add a comment')).toBeFocused();
    await expect(comments(page)).toHaveCount(0);
  });

  test('delete-own: the author deletes their own comment after confirming', async ({ page }) => {
    const created = await createDecision(admin, 'Comments delete own ' + Date.now());
    await addComment(member, created.id, 'A comment I will take back.');
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    await expect(comments(page)).toHaveCount(1);
    await comments(page).first().locator('[data-testid="comment-delete"]').click();
    const dialog = page.locator('mat-dialog-container', { hasText: 'Delete this comment?' });
    await expect(dialog).toContainText('Your comment will be removed');
    await dialog.getByRole('button', { name: 'Delete comment' }).click();

    await expect(comments(page)).toHaveCount(0);
    await expect(page.locator('[data-testid="comments-empty"]')).toHaveText('No comments yet.');
    await expect(page.locator('[data-testid="comments-announcement"]')).toHaveText('Comment deleted.');
    await expect(page.locator('[data-testid="decision-comments"] h2')).toBeFocused();
  });

  test("member-cannot-delete: a member sees no Delete on someone else's comment", async ({ page }) => {
    const created = await createDecision(admin, 'Comments member ' + Date.now());
    await addComment(admin, created.id, 'Written by the admin.');
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    await expect(comments(page)).toHaveCount(1);
    await expect(comments(page).first().locator('[data-testid="comment-author"]')).toHaveText('Test Admin');
    await expect(comments(page).first().locator('[data-testid="comment-delete"]')).toHaveCount(0);
  });

  test("admin-deletes: an admin deletes a member's comment, and the dialog says it is recorded", async ({ page }) => {
    const created = await createDecision(admin, 'Comments admin ' + Date.now());
    await addComment(member, created.id, 'Written by a member.');
    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, created.id);

    await expect(comments(page)).toHaveCount(1);
    const remove = comments(page).first().locator('[data-testid="comment-delete"]');
    await expect(remove).toHaveAttribute('aria-label', `Delete comment by Test User, ${today()}`);
    await remove.click();
    const dialog = page.locator('mat-dialog-container', { hasText: 'Delete this comment?' });
    await expect(dialog).toContainText("Test User's comment will be removed");
    await expect(dialog).toContainText('audit log');
    await dialog.getByRole('button', { name: 'Delete comment' }).click();
    await expect(comments(page)).toHaveCount(0);

    const left = await (await member.get(`/api/decisions/${created.id}/comments`)).json();
    expect(left).toEqual([]);
  });

  test('other-channel: a comment written through an AI client says so', async ({ page }) => {
    const created = await createDecision(admin, 'Comments channel ' + Date.now());
    const response = await (await request.newContext({ baseURL: API_URL })).post('/api/test/add-comment', {
      data: { decision_id: created.id, email: ADMIN, body: 'Summary of the supplier review.', channel: 'mcp' }
    });
    expect(response.status(), await response.text()).toBe(201);
    await addComment(member, created.id, 'Thanks, that helps.');

    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);
    await expect(comments(page)).toHaveCount(2);
    // Oldest first
    await expect(comments(page).nth(0).locator('[data-testid="comment-author"]')).toHaveText('Test Admin');
    await expect(comments(page).nth(0).locator('[data-testid="comment-channel"]')).toHaveText('via an AI client');
    await expect(comments(page).nth(1).locator('[data-testid="comment-channel"]')).toHaveCount(0);
  });

  test('formatting: stored formatting in a comment shows as formatting, and hostile markup does nothing', async ({ page }) => {
    const created = await createDecision(admin, 'Comments formatting ' + Date.now());
    const dialogs: string[] = [];
    page.on('dialog', (dialog) => { dialogs.push(dialog.message()); void dialog.dismiss(); });
    const response = await (await request.newContext({ baseURL: API_URL })).post('/api/test/add-comment', {
      data: {
        decision_id: created.id, email: ADMIN, channel: 'web',
        body: 'Agreed, <b>with one change</b>:\n<ul><li>night team first</li><li>review in March</li></ul>'
          + 'See <a href="https://example.org/rota">the rota</a> and <code>rota.csv</code>.'
          + '<img src=x onerror="alert(1)"><a href="javascript:alert(1)">not a link</a>'
      }
    });
    expect(response.status(), await response.text()).toBe(201);

    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);
    const body = comments(page).first().locator('[data-testid="comment-text"]');
    await expect(body.locator('b')).toHaveText('with one change');
    await expect(body.locator('ul > li')).toHaveText(['night team first', 'review in March']);
    await expect(body.locator('a')).toHaveCount(1);
    await expect(body.locator('a')).toHaveAttribute('href', 'https://example.org/rota');
    await expect(body.locator('code')).toHaveText('rota.csv');
    await expect(body.locator('img, script, [onerror]')).toHaveCount(0);
    await expect(body).toContainText('not a link');
    await expect(body).not.toContainText('<b>');
    expect(dialogs).toEqual([]);
  });
});
