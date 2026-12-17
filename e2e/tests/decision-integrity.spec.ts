import { test, expect, request, APIRequestContext, Page, Locator } from '@playwright/test';
import { loginAsUser, dismissOverlays, fillFormUntilReady } from '../fixtures/auth';

/**
 * Decision integrity in the web app: Change status on the decision page, the
 * superseded line with Undo, the lock line on agreed decisions, the history
 * summaries, the duplicate dialog, and the Governance settings that switch the
 * rules on. The decision page (/:tenant/decision/:id) is a read view; its text,
 * owner and spaces are edited on the form behind Edit (/:tenant/decision/:id/edit).
 *
 * Decisions and settings are prepared through the API as the test admin; every
 * test that changes the organisation's rules puts the defaults back afterwards.
 */

const API_URL = process.env.E2E_API_URL || 'http://localhost:5002';
const TENANT = 'test-org.com';
const PASSWORD = 'TestPass123';
const ADMIN = 'admin@test-org.com';
const MEMBER = 'user@test-org.com';
const STEWARD = 'steward@test-org.com';

const DEFAULT_RULES = {
  status_change_authority: 'members',
  status_change_note_required: false,
  accepted_text_policy: 'editable'
};

interface CreatedDecision {
  id: number;
  display_id: string;
  title: string;
  status: string;
}

/** An API session as one of the test users, straight to the test backend. */
async function apiAs(email: string): Promise<APIRequestContext> {
  const context = await request.newContext({ baseURL: API_URL });
  const login = await context.post('/api/auth/login', { data: { email, password: PASSWORD } });
  expect(login.ok(), `log in ${email}: ${await login.text()}`).toBeTruthy();
  return context;
}

async function csrfHeaders(context: APIRequestContext): Promise<Record<string, string>> {
  const response = await context.get('/api/auth/csrf-token');
  const body = await response.json().catch(() => ({}));
  const token = body.csrf_token || response.headers()['x-csrf-token'] || '';
  return { 'X-CSRF-Token': token };
}

async function createDecision(
  context: APIRequestContext,
  title: string,
  extra: Record<string, unknown> = {}
): Promise<CreatedDecision> {
  const response = await context.post('/api/decisions', {
    data: {
      title,
      context: 'Context written when the decision was proposed.',
      decision: 'What was decided.',
      consequences: 'What follows from it.',
      allow_duplicate: true,
      ...extra
    },
    headers: await csrfHeaders(context)
  });
  expect(response.status(), `create "${title}": ${await response.text()}`).toBe(201);
  return response.json();
}

async function setStatus(context: APIRequestContext, id: number, status: string, note?: string): Promise<void> {
  const response = await context.post(`/api/decisions/${id}/status`, {
    data: note ? { status, note } : { status },
    headers: await csrfHeaders(context)
  });
  expect(response.ok(), `status of ${id}: ${await response.text()}`).toBeTruthy();
}

async function setRules(context: APIRequestContext, rules: Record<string, unknown>): Promise<void> {
  const response = await context.put('/api/tenant/governance', { data: rules, headers: await csrfHeaders(context) });
  expect(response.ok(), `governance: ${await response.text()}`).toBeTruthy();
}

/** Open the decision page and wait until the app shows the decision. */
async function openDecisionPage(page: Page, id: number): Promise<void> {
  await page.goto(`/${TENANT}/decision/${id}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible({ timeout: 20000 });
  await expect(page.locator('[data-testid="decision-status"]')).toBeVisible();
}

/** From the decision page, Edit opens the form. */
async function openEditForm(page: Page, id: number): Promise<void> {
  await page.locator('[data-testid="edit-decision-button"]').click();
  await page.waitForURL(`**/${TENANT}/decision/${id}/edit`, { timeout: 10000 });
  await expect(page.locator('[data-testid="form-title"]')).toHaveText('Edit decision', { timeout: 20000 });
  await answerConsent(page);
}

function historyEntries(page: Page): Locator {
  return page.locator('app-decision-history-list [data-testid="history-entry"]');
}

/** The words of a locator, with single spaces (the summary is laid out with gaps, not spaces). */
async function words(locator: Locator): Promise<string> {
  return (await locator.evaluate((element) => {
    const parts: string[] = [];
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const value = (walker.currentNode.textContent || '').trim();
      if (value) {
        parts.push(value);
      }
    }
    return parts.join(' ');
  })).replace(/\s+/g, ' ');
}

/** Fill the title on the full-page form once the app runs (it is rendered on the server first), then create. */
async function fillTitleAndCreate(page: Page, title: string): Promise<void> {
  // The usage statistics question sits over the bottom of the page until it is answered
  await answerConsent(page);
  const createButton = page.locator('[data-testid="save-decision-button"]');
  await fillFormUntilReady([[page.locator('[data-testid="title-input"]'), title]], createButton);
  await createButton.click();
}

/** Answer the usage statistics question if it is shown: it sits over the bottom of the page. */
async function answerConsent(page: Page): Promise<void> {
  const consent = page.locator('[data-testid="analytics-notice-reject"]');
  if (await consent.isVisible().catch(() => false)) {
    await consent.click();
    await expect(consent).toBeHidden();
  }
}

async function openStatusDialog(page: Page): Promise<Locator> {
  await page.locator('[data-testid="change-status-button"]').click();
  const dialog = page.locator('mat-dialog-container:has([data-testid="status-dialog"])');
  await expect(dialog).toBeVisible({ timeout: 10000 });
  return dialog;
}

test.describe('Decision integrity', () => {
  let admin: APIRequestContext;

  test.beforeAll(async () => {
    admin = await apiAs(ADMIN);
    await setRules(admin, DEFAULT_RULES);
  });

  test.afterEach(async () => {
    await setRules(admin, DEFAULT_RULES);
  });

  test.afterAll(async () => {
    await admin.dispose();
  });

  test('change-status-with-note: the dialog offers only the allowed statuses and records the note', async ({ page }) => {
    const created = await createDecision(admin, 'Integrity status with note ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Proposed');
    // The decision page has no form fields: the status changes in its own dialog
    await expect(page.locator('app-decision-view').locator('input, textarea:not(#new-comment), mat-select')).toHaveCount(0);

    const dialog = await openStatusDialog(page);
    await expect(dialog.locator('mat-radio-button')).toHaveCount(2);
    await expect(dialog.locator('[data-testid="status-option-accepted"]')).toBeVisible();
    await expect(dialog.locator('[data-testid="status-option-archived"]')).toBeVisible();
    await expect(dialog).not.toContainText('Superseded');
    await expect(dialog).toContainText('Note (optional)');

    await dialog.locator('[data-testid="status-option-accepted"]').click();
    await dialog.locator('[data-testid="status-note"]').fill('Agreed at the review on 28 November');
    await dialog.locator('[data-testid="status-dialog-submit"]').click();

    await expect(dialog).toBeHidden({ timeout: 10000 });
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Accepted');
    const newest = historyEntries(page).first();
    expect(await words(newest.locator('[data-testid="history-summary"]'))).toBe('Proposed → to Accepted');
    await expect(newest.locator('[data-testid="history-who"]')).toContainText('Test User');
    // The note is marked, and shown when the entry is opened
    await expect(newest.locator('[data-testid="history-note-hint"]')).toBeVisible();
    await expect(newest.locator('[data-testid="history-note"]')).toHaveCount(0);
    await newest.locator('[data-testid="history-toggle"]').click();
    await expect(newest.locator('[data-testid="history-note"]')).toContainText('Agreed at the review on 28 November');
  });

  test('change-status-without-note: a status can be changed without a note by default', async ({ page }) => {
    const created = await createDecision(admin, 'Integrity status without note ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    const dialog = await openStatusDialog(page);
    await dialog.locator('[data-testid="status-option-archived"]').click();
    await expect(dialog.locator('[data-testid="status-dialog-submit"]')).toBeEnabled();
    await dialog.locator('[data-testid="status-dialog-submit"]').click();

    await expect(dialog).toBeHidden({ timeout: 10000 });
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Archived');
    const newest = historyEntries(page).first();
    expect(await words(newest.locator('[data-testid="history-summary"]'))).toBe('Proposed → to Archived');
    await expect(newest.locator('[data-testid="history-note-hint"]')).toHaveCount(0);
  });

  test('refused-change-shows-message: a refusal by the server is shown in the dialog', async ({ page }) => {
    const created = await createDecision(admin, 'Integrity refused change ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    const dialog = await openStatusDialog(page);
    await dialog.locator('[data-testid="status-option-accepted"]').click();
    // Meanwhile an admin allows only admins and stewards to change a status
    await setRules(admin, { status_change_authority: 'stewards' });
    await dialog.locator('[data-testid="status-dialog-submit"]').click();

    const refusal = dialog.locator('[data-testid="status-dialog-error"]');
    await expect(refusal).toBeVisible({ timeout: 10000 });
    await expect(refusal).toContainText('only admins and stewards may');
    await expect(refusal).toContainText('Ask one of them');
    await expect(dialog.locator('[data-testid="status-dialog-submit"]')).toBeDisabled();
    await dialog.locator('button:has-text("Cancel")').click();
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Proposed');
  });

  test('superseded-line-and-undo: a superseded decision links its successor and can be restored', async ({ page }) => {
    const older = await createDecision(admin, 'Integrity older decision ' + Date.now(), { status: 'accepted' });
    const newer = await createDecision(admin, 'Integrity newer decision ' + Date.now(), {
      relationships: [{ target_decision_id: older.id, relationship_type: 'supersedes' }]
    });
    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, older.id);

    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Superseded');
    const line = page.locator('[data-testid="superseded-line"]');
    await expect(line).toContainText(`Replaced by ${newer.display_id}`);
    await expect(line.locator('[data-testid="superseded-by-link"]')).toHaveAttribute('href', `/${TENANT}/decision/${newer.id}`);
    // Behind a link, the status is changed by removing the link (Undo), not with Change status;
    // the Undo button says so, so the sentence is not repeated
    await expect(page.locator('[data-testid="change-status-button"]')).toHaveCount(0);
    await expect(line.locator('[data-testid="undo-supersede-button"]')).toBeVisible();
    await expect(page.locator('[data-testid="change-status-reason"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="decision-read-view"]')).not.toContainText('Remove that link');
    const supersededEntry = historyEntries(page).first();
    expect(await words(supersededEntry.locator('[data-testid="history-summary"]')))
      .toBe(`Replaced by ${newer.display_id}`);
    await supersededEntry.locator('[data-testid="history-toggle"]').click();
    await expect(supersededEntry.locator('[data-testid="history-related-link"]'))
      .toHaveAttribute('href', `/${TENANT}/decision/${newer.id}`);

    await line.locator('[data-testid="undo-supersede-button"]').click();
    const dialog = page.locator('mat-dialog-container:has([data-testid="status-dialog"])');
    await expect(dialog).toContainText(`replaced by ${newer.display_id}`);
    await expect(dialog.locator('h2')).toHaveText('Undo the replacement');
    await dialog.locator('[data-testid="status-note"]').fill('Linked by mistake');
    await dialog.locator('[data-testid="status-dialog-submit"]').click();

    await expect(dialog).toBeHidden({ timeout: 10000 });
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Accepted');
    await expect(line).toHaveCount(0);
    const undone = historyEntries(page).first();
    expect(await words(undone.locator('[data-testid="history-summary"]')))
      .toBe(`Replacement by ${newer.display_id} undone`);
    await undone.locator('[data-testid="history-toggle"]').click();
    await expect(undone.locator('[data-testid="history-note"]')).toContainText('Linked by mistake');
  });

  test('locked-text-line-with-reopen: an agreed decision is reopened from the lock line', async ({ page }) => {
    await setRules(admin, { accepted_text_policy: 'locked' });
    const created = await createDecision(admin, 'Integrity locked decision ' + Date.now(), { status: 'accepted' });
    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, created.id);

    const notice = page.locator('[data-testid="text-lock-notice"]');
    await expect(notice).toContainText(`${created.display_id} is accepted and locked`);
    await expect(notice).toContainText('The owner, spaces, type and relationships can still be changed');

    await notice.locator('[data-testid="lock-reopen-button"]').click();
    const dialog = page.locator('mat-dialog-container:has([data-testid="status-dialog"])');
    await expect(dialog).toBeVisible();
    await expect(dialog.locator('[data-testid="status-option-proposed"] input')).toBeChecked();
    await dialog.locator('[data-testid="status-note"]').fill('Reopened to correct the consequences');
    await dialog.locator('[data-testid="status-dialog-submit"]').click();

    await expect(dialog).toBeHidden({ timeout: 10000 });
    await expect(notice).toHaveCount(0);
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Proposed');
    // Reopened, the text can be edited again
    await openEditForm(page, created.id);
    await expect(page.locator('[data-testid="title-input"]')).toBeEditable();
    await expect(page.locator('[data-testid="locked-text"]')).toHaveCount(0);
  });

  test('locked-supersede-starts-new-decision: Supersede opens the form with the link filled in', async ({ page }) => {
    await setRules(admin, { accepted_text_policy: 'locked' });
    const created = await createDecision(admin, 'Integrity supersede start ' + Date.now(), { status: 'accepted' });
    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, created.id);

    await page.locator('[data-testid="lock-supersede-button"]').click();
    await page.waitForURL(`**/${TENANT}/decision/new?supersedes=${created.id}`, { timeout: 10000 });
    await expect(page.locator('[data-testid="supersede-notice"]')).toContainText(`supersedes ${created.display_id}`, { timeout: 20000 });

    const title = 'Integrity successor ' + Date.now();
    await fillTitleAndCreate(page, title);
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 15000 });

    await openDecisionPage(page, created.id);
    await expect(page.locator('[data-testid="superseded-line"]')).toContainText('Replaced by');
  });

  test('history-card-summaries: creation, edit and status change read without expanding', async ({ page }) => {
    const created = await createDecision(admin, 'Integrity history ' + Date.now());
    const edit = await admin.put(`/api/decisions/${created.id}`, {
      data: { context: 'A better account of the problem.', consequences: 'Fewer surprises.' },
      headers: await csrfHeaders(admin)
    });
    expect(edit.ok(), await edit.text()).toBeTruthy();
    await setStatus(admin, created.id, 'accepted', 'Ratified at the architecture review');

    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    const entries = historyEntries(page);
    await expect(entries).toHaveCount(3);
    expect(await words(entries.nth(0).locator('[data-testid="history-summary"]'))).toBe('Proposed → to Accepted');
    await expect(entries.nth(0).locator('[data-testid="history-note-hint"]')).toBeVisible();
    await expect(entries.nth(0).locator('[data-testid="history-who"]')).toContainText('Test Admin');
    expect(await words(entries.nth(1).locator('[data-testid="history-summary"]'))).toBe('Edited');
    expect(await words(entries.nth(2).locator('[data-testid="history-summary"]'))).toBe('Recorded as Proposed');
    // Made in the web app: no channel is named
    await expect(entries.nth(2).locator('[data-testid="history-who"]')).not.toContainText('via');

    // Opening an entry shows the note, the fields edited, the channel and the snapshot
    await entries.nth(0).locator('[data-testid="history-toggle"]').click();
    await expect(entries.nth(0).locator('[data-testid="history-note"]')).toContainText('Ratified at the architecture review');
    await entries.nth(1).locator('[data-testid="history-toggle"]').click();
    await expect(entries.nth(1).locator('[data-testid="history-fields"]')).toHaveText('Context, Consequences');
    await expect(entries.nth(1).locator('[data-testid="history-toggle"]')).toHaveAttribute('aria-expanded', 'true');
    await expect(entries.nth(1).locator('.history-snapshot')).toContainText('Context written when the decision was proposed.');
  });

  test('create-form-status-choices: a new decision is proposed or accepted', async ({ page }) => {
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}/decision/new`, { waitUntil: 'domcontentloaded' });
    const select = page.locator('[data-testid="create-status-select"]');
    await expect(select).toBeVisible({ timeout: 20000 });
    await select.click();
    const options = page.locator('mat-option');
    await expect(options).toHaveCount(2);
    await expect(options.nth(0)).toContainText('Proposed');
    await expect(options.nth(1)).toContainText('Accepted');
    await page.keyboard.press('Escape');
  });

  test('duplicate-dialog-open-it: a double create offers the existing decision', async ({ page }) => {
    const title = 'Integrity duplicate open ' + Date.now();
    const existing = await createDecision(admin, title);
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}/decision/new`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-testid="create-status-select"]')).toBeVisible({ timeout: 20000 });

    await fillTitleAndCreate(page, title);

    const dialog = page.locator('mat-dialog-container:has([data-testid="duplicate-dialog"])');
    await expect(dialog.locator('[data-testid="duplicate-dialog-title"]'))
      .toHaveText(`${existing.display_id} with this title was created a moment ago`, { timeout: 10000 });
    await dialog.locator('[data-testid="duplicate-open-it"]').click();

    await page.waitForURL(`**/${TENANT}/decision/${existing.id}`, { timeout: 10000 });
    await expect(page.locator('[data-testid="decision-id"]')).toHaveText(existing.display_id, { timeout: 20000 });
    await expect(page.locator('[data-testid="decision-title"]')).toHaveText(title);
  });

  test('duplicate-dialog-create-anyway: Create anyway records a second decision', async ({ page }) => {
    const title = 'Integrity duplicate anyway ' + Date.now();
    const existing = await createDecision(admin, title);
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}/decision/new`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-testid="create-status-select"]')).toBeVisible({ timeout: 20000 });

    await fillTitleAndCreate(page, title);
    const dialog = page.locator('mat-dialog-container:has([data-testid="duplicate-dialog"])');
    await expect(dialog).toBeVisible({ timeout: 10000 });
    await dialog.locator('[data-testid="duplicate-create-anyway"]').click();

    await page.waitForURL(/\/decision\/\d+$/, { timeout: 15000 });
    const createdId = Number(new URL(page.url()).pathname.split('/').pop());
    expect(createdId).not.toBe(existing.id);
    await expect(page.locator('[data-testid="decision-title"]')).toHaveText(title, { timeout: 20000 });
  });

  test('page-change-status: the status is changed on the decision page opened from the list, and the list follows', async ({ page }) => {
    const title = 'Integrity page status ' + Date.now();
    await createDecision(admin, title);
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.waitForLoadState('networkidle');
    await dismissOverlays(page);

    const card = page.locator(`.decision-card:has-text("${title}")`);
    await expect(card).toBeVisible({ timeout: 20000 });
    await card.locator('[data-testid="decision-card-open"]').click();
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Proposed', { timeout: 20000 });

    const dialog = await openStatusDialog(page);
    await dialog.locator('[data-testid="status-option-accepted"]').click();
    await dialog.locator('[data-testid="status-dialog-submit"]').click();
    await expect(dialog).toBeHidden({ timeout: 10000 });
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Accepted');

    await page.locator('[data-testid="back-to-decisions"]').click();
    await expect(card.locator('.status-chip')).toContainText('Accepted', { timeout: 10000 });
  });
});

test.describe('Governance settings', () => {
  let admin: APIRequestContext;

  test.beforeAll(async () => {
    admin = await apiAs(ADMIN);
    await setRules(admin, DEFAULT_RULES);
  });

  test.afterEach(async () => {
    await setRules(admin, DEFAULT_RULES);
  });

  test.afterAll(async () => {
    await admin.dispose();
  });

  async function openGovernance(page: Page): Promise<Locator> {
    await page.goto(`/${TENANT}/admin?tab=governance`, { waitUntil: 'domcontentloaded' });
    const card = page.locator('[data-testid="governance-card"]');
    await expect(card).toBeVisible({ timeout: 20000 });
    await expect(card.locator('[data-testid="governance-authority"]')).toBeVisible({ timeout: 10000 });
    return card;
  }

  async function save(page: Page, card: Locator): Promise<void> {
    await card.locator('[data-testid="governance-save"]').click();
    await expect(page.locator('.mat-mdc-snack-bar-label:has-text("Decision rules saved")').first()).toBeVisible({ timeout: 10000 });
  }

  test('governance-visible-to-admin: an admin sees the three settings and the recommendation', async ({ page }) => {
    await loginAsUser(page, ADMIN, PASSWORD);
    const card = await openGovernance(page);

    await expect(card).toContainText("Who may change a decision's status");
    await expect(card).toContainText('Require a reason for every status change');
    await expect(card).toContainText('Agreed decisions');
    await expect(card.locator('[data-testid="governance-recommendation"]')).toContainText('record approvals');
    await expect(card.locator('[data-testid="governance-authority-members"] input')).toBeChecked();
    await expect(card.locator('[data-testid="governance-text-editable"] input')).toBeChecked();
    await expect(card.locator('[data-testid="governance-save"]')).toBeDisabled();
  });

  test('governance-hidden-from-steward: a steward sees Organisation settings without Governance', async ({ page }) => {
    await loginAsUser(page, STEWARD, PASSWORD);
    await page.goto(`/${TENANT}/admin`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('.mat-mdc-tab:has-text("Spaces")').first()).toBeVisible({ timeout: 20000 });
    await expect(page.locator('.mat-mdc-tab:has-text("Governance")')).toHaveCount(0);
  });

  test('governance-hidden-from-member: a member cannot open Organisation settings', async ({ page }) => {
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}/admin?tab=governance`, { waitUntil: 'domcontentloaded' });
    await page.waitForURL((url) => !url.pathname.endsWith('/admin'), { timeout: 20000 });
    await expect(page.locator('[data-testid="governance-card"]')).toHaveCount(0);
  });

  test('governance-authority-takes-effect: a plain member cannot change the status under admins and stewards', async ({ page }) => {
    const created = await createDecision(admin, 'Integrity authority ' + Date.now());
    await loginAsUser(page, ADMIN, PASSWORD);
    const card = await openGovernance(page);
    await card.locator('[data-testid="governance-authority-stewards"]').click();
    await save(page, card);

    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);
    // No Change status for this member; the page says why instead
    await expect(page.locator('[data-testid="change-status-button"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="change-status-reason"]')).toContainText('only admins and stewards may');
  });

  test('governance-note-required-takes-effect: the dialog demands a note', async ({ page }) => {
    const created = await createDecision(admin, 'Integrity note required ' + Date.now());
    await loginAsUser(page, ADMIN, PASSWORD);
    const card = await openGovernance(page);
    await card.locator('[data-testid="governance-note-required"] button').click();
    await save(page, card);

    await openDecisionPage(page, created.id);
    const dialog = await openStatusDialog(page);
    await expect(dialog).toContainText('Note (required)');
    await dialog.locator('[data-testid="status-option-accepted"]').click();
    await expect(dialog.locator('[data-testid="status-dialog-submit"]')).toBeDisabled();
    await dialog.locator('[data-testid="status-note"]').fill('Agreed by the board');
    await expect(dialog.locator('[data-testid="status-dialog-submit"]')).toBeEnabled();
    await dialog.locator('[data-testid="status-dialog-submit"]').click();
    await expect(dialog).toBeHidden({ timeout: 10000 });
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Accepted');
  });

  test('governance-locked-takes-effect: editing an agreed decision is replaced by the lock line', async ({ page }) => {
    const created = await createDecision(admin, 'Integrity lock setting ' + Date.now(), { status: 'accepted' });
    await loginAsUser(page, ADMIN, PASSWORD);
    const card = await openGovernance(page);
    await card.locator('[data-testid="governance-text-locked"]').click();
    await save(page, card);

    await openDecisionPage(page, created.id);
    await expect(page.locator('[data-testid="text-lock-notice"]')).toContainText('accepted and locked');
    await expect(page.locator('[data-testid="lock-reopen-button"]')).toBeEnabled();
    await expect(page.locator('[data-testid="lock-supersede-button"]')).toBeEnabled();
    // The edit form shows the text as text, not in boxes
    await openEditForm(page, created.id);
    await expect(page.locator('[data-testid="locked-text"]')).toContainText(created.title);
    await expect(page.locator('[data-testid="title-input"]')).toHaveCount(0);
  });
  test('superseded-line-who-can-undo: a member who may not undo is told who can', async ({ page }) => {
    const older = await createDecision(admin, 'Integrity who can undo older ' + Date.now(), { status: 'accepted' });
    const newer = await createDecision(admin, 'Integrity who can undo newer ' + Date.now(), {
      relationships: [{ target_decision_id: older.id, relationship_type: 'supersedes' }]
    });
    await setRules(admin, { status_change_authority: 'stewards' });
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, older.id);

    await expect(page.locator('[data-testid="superseded-line"]')).toContainText(`Replaced by ${newer.display_id}`);
    await expect(page.locator('[data-testid="undo-supersede-button"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="undo-supersede-who"]'))
      .toHaveText(`Only an admin or a steward can undo this by removing the link from ${newer.display_id}.`);
    await expect(page.locator('[data-testid="decision-read-view"]')).not.toContainText('Remove that link');
  });

  test('create-accepted-follows-the-server: under admins and stewards a member creates only proposed', async ({ page }) => {
    await setRules(admin, { status_change_authority: 'stewards' });
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}/decision/new`, { waitUntil: 'domcontentloaded' });
    const select = page.locator('[data-testid="create-status-select"]');
    await expect(select).toBeVisible({ timeout: 20000 });
    await expect(page.locator('[data-testid="create-accepted-hint"]')).toContainText('admins and stewards may record it as accepted', { timeout: 10000 });
    await select.click();
    await expect(page.locator('mat-option:has-text("Accepted")')).toHaveAttribute('aria-disabled', 'true');
    await page.keyboard.press('Escape');

    // A steward may
    await loginAsUser(page, STEWARD, PASSWORD);
    // Wait until the rules have arrived before checking that nothing is refused
    const rulesLoaded = page.waitForResponse((response) => response.url().includes('/api/decisions/creation-rules'));
    await page.goto(`/${TENANT}/decision/new`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-testid="create-status-select"]')).toBeVisible({ timeout: 20000 });
    expect((await (await rulesLoaded).json()).allowed_statuses).toEqual(['proposed', 'accepted']);
    await expect(page.locator('[data-testid="create-accepted-hint"]')).toHaveCount(0);
    await page.locator('[data-testid="create-status-select"]').click();
    await expect(page.locator('mat-option:has-text("Accepted")')).not.toHaveAttribute('aria-disabled', 'true');
    await page.keyboard.press('Escape');
  });

  test('owner-field-needs-authority: the owner fields are closed to a member under admins and stewards', async ({ page }) => {
    const created = await createDecision(admin, 'Integrity owner closed ' + Date.now());
    await setRules(admin, { status_change_authority: 'stewards' });
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);
    await openEditForm(page, created.id);

    await expect(page.locator('[data-testid="owner-locked-reason"]'))
      .toContainText(`You cannot change the owner of ${created.display_id}: in this organisation only admins and stewards may.`);
    await expect(page.locator('[data-testid="owner-email-input"]')).toBeDisabled();
    await expect(page.locator('mat-select[data-testid="owner-select"]')).toHaveAttribute('aria-disabled', 'true');
    // The rest of the form still saves
    await page.locator('[data-testid="consequences-input"]').fill('Edited by a member without owner authority.');
    await page.locator('[data-testid="save-decision-button"]').click();
    await expect(page.locator('.mat-mdc-snack-bar-label:has-text("Changes saved")').first()).toBeVisible({ timeout: 10000 });
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    await expect(page.locator('[data-testid="section-consequences"]')).toContainText('Edited by a member without owner authority.');
  });

  test('owner-change-refused-keeps-edits: a refusal by the server keeps the other edits', async ({ page }) => {
    const created = await createDecision(admin, 'Integrity owner refused ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);
    await openEditForm(page, created.id);
    await expect(page.locator('[data-testid="owner-email-input"]')).toBeEnabled();

    const consequences = 'Kept after the refusal ' + Date.now();
    await page.locator('[data-testid="consequences-input"]').fill(consequences);
    await page.locator('[data-testid="owner-email-input"]').fill('someone@partner.example');
    // Meanwhile an admin allows only admins and stewards
    await setRules(admin, { status_change_authority: 'stewards' });
    await page.locator('[data-testid="save-decision-button"]').click();

    await expect(page.locator('.mat-mdc-snack-bar-label').filter({ hasText: 'You cannot change the owner of' }).first())
      .toBeVisible({ timeout: 10000 });
    // Nothing was saved: the form stays, with the edit
    expect(new URL(page.url()).pathname).toBe(`/${TENANT}/decision/${created.id}/edit`);
    await expect(page.locator('[data-testid="consequences-input"]')).toHaveValue(consequences);
    await expect(page.locator('[data-testid="owner-email-input"]')).toHaveValue('');
    await expect(page.locator('[data-testid="owner-email-input"]')).toBeDisabled();

    // Saving again keeps the edit and leaves the owner as it was
    await page.locator('[data-testid="save-decision-button"]').click();
    await expect(page.locator('.mat-mdc-snack-bar-label:has-text("Changes saved")').first()).toBeVisible({ timeout: 10000 });
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    const stored = await (await admin.get(`/api/decisions/${created.id}`)).json();
    expect(stored.consequences).toBe(consequences);
    expect(stored.owner_email || null).toBeNull();
  });

  test('owner-at-creation-needs-authority: under the owner setting a member creates without naming an owner', async ({ page }) => {
    await setRules(admin, { status_change_authority: 'owner_and_stewards' });
    await loginAsUser(page, MEMBER, PASSWORD);
    const rulesLoaded = page.waitForResponse((response) => response.url().includes('/api/decisions/creation-rules'));
    await page.goto(`/${TENANT}/decision/new`, { waitUntil: 'domcontentloaded' });
    expect((await (await rulesLoaded).json()).can_set_owner).toBe(false);
    await expect(page.locator('[data-testid="owner-locked-reason"]'))
      .toContainText('an admin or a steward assigns the owner', { timeout: 20000 });
    await expect(page.locator('[data-testid="owner-email-input"]')).toBeDisabled();
    await expect(page.locator('mat-select[data-testid="owner-select"]')).toHaveAttribute('aria-disabled', 'true');

    const title = 'Integrity ownerless by a member ' + Date.now();
    await fillTitleAndCreate(page, title);
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 15000 });
    const id = Number(page.url().split('/').pop());
    const stored = await (await admin.get(`/api/decisions/${id}`)).json();
    expect(stored.owner_id || null).toBeNull();
    // Nobody with authority owns it, so the member cannot accept it either: no Change status, and why
    await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible({ timeout: 20000 });
    await expect(page.locator('[data-testid="change-status-reason"]')).toBeVisible();
    await expect(page.locator('[data-testid="change-status-button"]')).toHaveCount(0);

    // A steward may name the owner
    await loginAsUser(page, STEWARD, PASSWORD);
    const stewardRules = page.waitForResponse((response) => response.url().includes('/api/decisions/creation-rules'));
    await page.goto(`/${TENANT}/decision/new`, { waitUntil: 'domcontentloaded' });
    expect((await (await stewardRules).json()).can_set_owner).toBe(true);
    await expect(page.locator('[data-testid="owner-email-input"]')).toBeEnabled({ timeout: 20000 });
    await expect(page.locator('[data-testid="owner-locked-reason"]')).toHaveCount(0);
  });

  test('lock-notice-for-a-member: Reopen says why it is closed and Supersede is not offered', async ({ page }) => {
    await setRules(admin, { status_change_authority: 'stewards', accepted_text_policy: 'locked' });
    const created = await createDecision(admin, 'Integrity lock notice member ' + Date.now(), { status: 'accepted' });
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    const notice = page.locator('[data-testid="text-lock-notice"]');
    await expect(notice).toBeVisible();
    const reopen = notice.locator('[data-testid="lock-reopen-button"]');
    await expect(reopen).toBeDisabled();
    const reason = notice.locator('[data-testid="lock-reopen-reason"]');
    await expect(reason).toBeVisible();
    await expect(reason).toContainText(`You cannot change the status of ${created.display_id}`);
    await expect(reopen).toHaveAttribute('aria-describedby', (await reason.getAttribute('id'))!);
    await expect(notice.locator('[data-testid="lock-supersede-button"]')).toHaveCount(0);
    // The member may not change the owner, so the notice does not say it can be changed
    await expect(notice.locator('[data-testid="text-lock-detail"]')).toHaveText('The spaces, type and relationships can still be changed.');
  });

  test('edit-then-change-status: text saved on the form stays when the status then changes on the decision page', async ({ page }) => {
    await setRules(admin, { accepted_text_policy: 'locked' });
    const created = await createDecision(admin, 'Integrity edit then accept ' + Date.now());
    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, created.id);
    await openEditForm(page, created.id);

    // The form has no Change status: the status changes on the decision page, where nothing is unsaved
    await expect(page.locator('[data-testid="change-status-button"]')).toHaveCount(0);
    const typed = 'Typed before accepting ' + Date.now();
    await page.locator('[data-testid="context-input"]').fill(typed);
    await page.locator('[data-testid="save-decision-button"]').click();
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    await expect(page.locator('[data-testid="section-context"]')).toContainText(typed);

    const dialog = await openStatusDialog(page);
    await dialog.locator('[data-testid="status-option-accepted"]').click();
    await dialog.locator('[data-testid="status-dialog-submit"]').click();
    await expect(dialog).toBeHidden({ timeout: 10000 });

    await expect(page.locator('[data-testid="text-lock-notice"]')).toBeVisible();
    await expect(page.locator('[data-testid="section-context"]')).toContainText(typed);
    const stored = await (await admin.get(`/api/decisions/${created.id}`)).json();
    expect(stored.status).toBe('accepted');
    expect(stored.context).toBe(typed);
  });

  test('discarded-text-then-change-status: Discard changes keeps the stored text, then the status changes', async ({ page }) => {
    await setRules(admin, { accepted_text_policy: 'locked' });
    const created = await createDecision(admin, 'Integrity discard then accept ' + Date.now());
    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, created.id);
    await openEditForm(page, created.id);

    await page.locator('[data-testid="context-input"]').fill('Typed and thrown away');
    await page.locator('[data-testid="cancel-edit-button"]').click();
    const question = page.locator('mat-dialog-container', { hasText: 'Leave without saving?' });
    await expect(question).toBeVisible({ timeout: 10000 });
    await question.locator('button', { hasText: 'Discard changes' }).click();

    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    await expect(page.locator('[data-testid="section-context"]')).toContainText('Context written when the decision was proposed.');
    const dialog = await openStatusDialog(page);
    await dialog.locator('[data-testid="status-option-accepted"]').click();
    await dialog.locator('[data-testid="status-dialog-submit"]').click();
    await expect(dialog).toBeHidden({ timeout: 10000 });
    const stored = await (await admin.get(`/api/decisions/${created.id}`)).json();
    expect(stored.status).toBe('accepted');
    expect(stored.context).toBe('Context written when the decision was proposed.');
  });
});
