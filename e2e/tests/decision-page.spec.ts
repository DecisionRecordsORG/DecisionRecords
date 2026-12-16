import { test, expect, request, APIRequestContext, Locator, Page } from '@playwright/test';
import { loginAsUser, loginAsSuperAdmin } from '../fixtures/auth';

/**
 * The decision page and the decision form.
 *
 * A decision card on the list is a link to the decision page (/:tenant/decision/:id),
 * a read view with no form fields. Edit is the deliberate second step
 * (/:tenant/decision/:id/edit); New decision opens the same form empty
 * (/:tenant/decision/new). Save returns to the read view; Cancel goes back,
 * asking first when something typed would be lost. Status changes, Replace with a new decision and
 * Delete happen on the read view.
 *
 * Decisions and organisation rules are prepared through the API as the test
 * admin; every test that changes the rules puts the defaults back afterwards.
 */

const API_URL = process.env.E2E_API_URL || 'http://localhost:5002';
const TENANT = 'test-org.com';
const PASSWORD = 'TestPass123';
const ADMIN = 'admin@test-org.com';
const MEMBER = 'user@test-org.com';

const DEFAULT_RULES = {
  status_change_authority: 'members',
  status_change_note_required: false,
  accepted_text_policy: 'editable'
};

const CONTEXT = 'Context written when the decision was proposed.';
const DECISION = 'What was decided.';
const CONSEQUENCES = 'What follows from it.';

interface CreatedDecision {
  id: number;
  display_id: string;
  title: string;
  status: string;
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

async function createDecision(
  context: APIRequestContext,
  title: string,
  extra: Record<string, unknown> = {}
): Promise<CreatedDecision> {
  const response = await context.post('/api/decisions', {
    data: { title, context: CONTEXT, decision: DECISION, consequences: CONSEQUENCES, allow_duplicate: true, ...extra },
    headers: await csrfHeaders(context)
  });
  expect(response.status(), `create "${title}": ${await response.text()}`).toBe(201);
  return response.json();
}

async function setRules(context: APIRequestContext, rules: Record<string, unknown>): Promise<void> {
  const response = await context.put('/api/tenant/governance', { data: rules, headers: await csrfHeaders(context) });
  expect(response.ok(), `governance: ${await response.text()}`).toBeTruthy();
}

/** Answer the usage statistics question if it is shown: it sits over the bottom of the page. */
async function answerConsent(page: Page): Promise<void> {
  const reject = page.locator('[data-testid="analytics-notice-reject"]');
  if (await reject.isVisible().catch(() => false)) {
    await reject.click();
    await expect(reject).toBeHidden();
  }
}

/** Open the decision page and wait until the decision is on it. */
async function openDecisionPage(page: Page, id: number): Promise<void> {
  await page.goto(`/${TENANT}/decision/${id}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible({ timeout: 20000 });
}

/** From the read view, Edit opens the form for this decision. */
async function openEditForm(page: Page, id: number): Promise<void> {
  await page.locator('[data-testid="edit-decision-button"]').click();
  await page.waitForURL(`**/${TENANT}/decision/${id}/edit`, { timeout: 10000 });
  await expect(page.locator('[data-testid="form-title"]')).toHaveText('Edit decision', { timeout: 20000 });
  await answerConsent(page);
}

/** From the list, New decision opens the empty form. */
async function openNewForm(page: Page): Promise<void> {
  await page.locator('[data-testid="new-decision-button"]').click();
  await page.waitForURL(`**/${TENANT}/decision/new`, { timeout: 10000 });
  await expect(page.locator('[data-testid="form-title"]')).toHaveText('New decision', { timeout: 20000 });
  await answerConsent(page);
}

/**
 * Open a Material select through its form field: while the select is empty its
 * floating label lies over it and would take a click aimed at the select itself.
 */
async function openSelect(page: Page, testId: string): Promise<void> {
  await page.locator('mat-form-field', { has: page.locator(`[data-testid="${testId}"]`) }).click();
  await expect(page.locator('mat-option').first()).toBeVisible({ timeout: 5000 });
}

function leaveDialog(page: Page): Locator {
  return page.locator('mat-dialog-container', { hasText: 'Leave without saving?' });
}

function snackbar(page: Page, text: string): Locator {
  return page.locator('.mat-mdc-snack-bar-label').filter({ hasText: text }).first();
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

test.describe('Decision page', () => {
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

  test('open-from-card: a card opens the decision page, a read view with no form fields', async ({ page }) => {
    const created = await createDecision(admin, 'Page read view ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}`);

    const card = page.locator('.decision-card', { hasText: created.title });
    await expect(card.locator('[data-testid="decision-card-open"]'))
      .toHaveAttribute('href', `/${TENANT}/decision/${created.id}`, { timeout: 20000 });
    await card.locator('[data-testid="decision-card-open"]').click();

    await page.waitForURL(`**/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    const view = page.locator('[data-testid="decision-read-view"]');
    await expect(view).toBeVisible({ timeout: 20000 });
    await expect(page.locator('mat-dialog-container')).toHaveCount(0);

    await expect(page.locator('[data-testid="decision-id"]')).toHaveText(created.display_id);
    await expect(page.locator('h1[data-testid="decision-title"]')).toHaveText(created.title);
    await expect(page.locator('[data-testid="decision-title"]')).toBeFocused();
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Proposed');
    await expect(page.locator('[data-testid="section-context"] h2')).toHaveText('Context');
    await expect(page.locator('[data-testid="section-context"]')).toContainText(CONTEXT);
    await expect(page.locator('[data-testid="section-decision"] h2')).toHaveText('Decision');
    await expect(page.locator('[data-testid="section-decision"]')).toContainText(DECISION);
    await expect(page.locator('[data-testid="section-consequences"] h2')).toHaveText('Consequences');
    await expect(page.locator('[data-testid="section-consequences"]')).toContainText(CONSEQUENCES);

    // Reading, not editing: nothing on the page is a form field but the comment box
    await expect(page.locator('app-decision-view').locator('input, textarea:not(#new-comment), select, mat-select'))
      .toHaveCount(0);
    await expect(page.locator('[data-testid="edit-decision-button"]'))
      .toHaveAttribute('href', `/${TENANT}/decision/${created.id}/edit`);

    // Back goes to the list
    await page.locator('[data-testid="back-to-decisions"]').click();
    await page.waitForURL((url) => url.pathname === `/${TENANT}`, { timeout: 10000 });
    await expect(card).toBeVisible({ timeout: 10000 });
  });

  test('facts-and-history: the read view shows who recorded it, its owner, its links and its history', async ({ page }) => {
    const created = await createDecision(admin, 'Page facts ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    await expect(page.locator('[data-testid="decision-recorded"]')).toContainText('Test Admin');
    await expect(page.locator('[data-testid="decision-owner"]')).toContainText('Not named');
    await expect(page.locator('[data-testid="linked-decisions"]')).toContainText('None');

    const entries = historyEntries(page);
    await expect(entries).toHaveCount(1);
    expect(await words(entries.first().locator('[data-testid="history-summary"]'))).toBe('Recorded as Proposed');
    await entries.first().locator('[data-testid="history-toggle"]').click();
    await expect(entries.first().locator('.history-snapshot')).toContainText(CONTEXT);
  });

  test('edit-and-save: Edit, change the text and Save return to the read view with the new text and focus on the heading', async ({ page }) => {
    const created = await createDecision(admin, 'Page edit and save ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);
    await openEditForm(page, created.id);

    await expect(page.locator('[data-testid="title-input"]')).toHaveValue(created.title);
    await expect(page.locator('[data-testid="context-input"]')).toHaveValue(CONTEXT);
    // The status is not changed in the form
    await expect(page.locator('[data-testid="create-status-select"]')).toHaveCount(0);

    const newContext = 'A clearer account of the problem, written later.';
    await page.locator('[data-testid="context-input"]').fill(newContext);
    await page.locator('[data-testid="change-reason-input"]').fill('Explained the background better');
    await expect(page.locator('[data-testid="save-decision-button"]')).toHaveText('Save changes');
    await page.locator('[data-testid="save-decision-button"]').click();

    await expect(snackbar(page, 'Changes saved')).toBeVisible({ timeout: 10000 });
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    await expect(leaveDialog(page)).toHaveCount(0);
    await expect(page.locator('[data-testid="section-context"]')).toContainText(newContext);
    await expect(page.locator('[data-testid="section-context"]')).not.toContainText(CONTEXT);
    await expect(page.locator('[data-testid="decision-title"]')).toBeFocused();
    expect(await words(historyEntries(page).first().locator('[data-testid="history-summary"]'))).toBe('Edited');
  });

  test('cancel-asks-when-unsaved: Cancel with unsaved changes asks; Keep editing stays, Discard changes returns to the old text', async ({ page }) => {
    const created = await createDecision(admin, 'Page cancel ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    // Nothing changed: Cancel goes straight back
    await openEditForm(page, created.id);
    await page.locator('[data-testid="cancel-edit-button"]').click();
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    await expect(leaveDialog(page)).toHaveCount(0);

    // Something typed: Cancel asks
    await openEditForm(page, created.id);
    const typed = 'Typed and not saved';
    await page.locator('[data-testid="context-input"]').fill(typed);
    await page.locator('[data-testid="cancel-edit-button"]').click();
    const dialog = leaveDialog(page);
    await expect(dialog).toBeVisible({ timeout: 5000 });
    await expect(dialog).toContainText('What you typed on this form has not been saved.');

    await dialog.locator('button', { hasText: 'Keep editing' }).click();
    await expect(dialog).toBeHidden({ timeout: 5000 });
    expect(new URL(page.url()).pathname).toBe(`/${TENANT}/decision/${created.id}/edit`);
    await expect(page.locator('[data-testid="context-input"]')).toHaveValue(typed);

    // The back link asks the same question
    await page.locator('[data-testid="form-back-link"]').click();
    await expect(dialog).toBeVisible({ timeout: 5000 });
    await dialog.locator('button', { hasText: 'Discard changes' }).click();

    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    await expect(page.locator('[data-testid="section-context"]')).toContainText(CONTEXT);
    await expect(page.locator('[data-testid="section-context"]')).not.toContainText(typed);
    const stored = await (await admin.get(`/api/decisions/${created.id}`)).json();
    expect(stored.context).toBe(CONTEXT);
  });

  test('create-from-list: New decision opens the form and Create decision opens the new decision', async ({ page }) => {
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}`);
    await openNewForm(page);

    const title = 'Page created decision ' + Date.now();
    await page.locator('[data-testid="title-input"]').fill(title);
    await page.locator('[data-testid="context-input"]').fill('Test context from the page');
    await page.locator('[data-testid="decision-input"]').fill('We decided on the page');
    await page.locator('[data-testid="consequences-input"]').fill('The page works');
    await expect(page.locator('[data-testid="save-decision-button"]')).toHaveText('Create decision');
    await page.locator('[data-testid="save-decision-button"]').click();

    await expect(snackbar(page, 'Decision created')).toBeVisible({ timeout: 10000 });
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
    await expect(leaveDialog(page)).toHaveCount(0);
    await expect(page.locator('[data-testid="decision-title"]')).toHaveText(title, { timeout: 20000 });
    await expect(page.locator('[data-testid="section-decision"]')).toContainText('We decided on the page');

    await page.locator('[data-testid="back-to-decisions"]').click();
    await expect(page.locator('.decision-card', { hasText: title })).toBeVisible({ timeout: 10000 });
  });

  test('nav-new-decision: New in the navigation bar opens the empty form from any page', async ({ page }) => {
    const created = await createDecision(admin, 'Page nav new ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    await page.locator('[data-testid="nav-new-decision"]').click();
    await page.waitForURL(`**/${TENANT}/decision/new`, { timeout: 10000 });
    await expect(page.locator('[data-testid="form-title"]')).toHaveText('New decision', { timeout: 20000 });
    await expect(page.locator('[data-testid="title-input"]')).toHaveValue('');
  });

  test('owner-picker-for-regular-user: a member names a colleague as owner and the page shows it', async ({ page }) => {
    // The members list must come from an endpoint a regular user is allowed to call
    const membersResponse = page.waitForResponse(
      (response) => response.url().includes('/api/tenant/members') && response.request().method() === 'GET',
      { timeout: 30000 }
    );
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}`);
    await openNewForm(page);

    const response = await membersResponse;
    expect(response.status()).toBe(200);
    const members: Array<Record<string, unknown>> = await response.json();
    expect(members.length).toBeGreaterThanOrEqual(3);
    for (const member of members) {
      expect(Object.keys(member).sort()).toEqual(['id', 'name']);
    }

    // Colleagues are listed by name, without email addresses
    await openSelect(page, 'owner-select');
    await expect(page.locator('mat-option:has-text("Test Admin")')).toBeVisible();
    await expect(page.locator('mat-option:has-text("@")')).toHaveCount(0);
    await page.locator('mat-option:has-text("Test Steward")').click();

    const title = 'Page owner picker ' + Date.now();
    await page.locator('[data-testid="title-input"]').fill(title);
    await page.locator('[data-testid="save-decision-button"]').click();
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
    await expect(page.locator('[data-testid="decision-owner"]')).toContainText('Test Steward', { timeout: 20000 });
  });

  test('unsaved-owner-only: choosing only an owner on the new form counts as unsaved', async ({ page }) => {
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}`);
    await openNewForm(page);
    await page.waitForLoadState('networkidle');

    await openSelect(page, 'owner-select');
    await page.locator('mat-option:has-text("Test Steward")').click();
    await expect(page.locator('mat-option')).toHaveCount(0);

    await page.locator('[data-testid="cancel-edit-button"]').click();
    const dialog = leaveDialog(page);
    await expect(dialog).toBeVisible({ timeout: 5000 });
    await dialog.locator('button', { hasText: 'Keep editing' }).click();
    await expect(dialog).toBeHidden({ timeout: 5000 });
    await expect(page.locator('mat-select[data-testid="owner-select"]')).toContainText('Test Steward');

    await page.locator('[data-testid="cancel-edit-button"]').click();
    await expect(dialog).toBeVisible({ timeout: 5000 });
    await dialog.locator('button', { hasText: 'Discard changes' }).click();
    // A new decision goes back to the list
    await page.waitForURL((url) => url.pathname === `/${TENANT}`, { timeout: 10000 });
  });

  test('no-question-when-nothing-entered: Cancel on an untouched new form leaves without asking', async ({ page }) => {
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}`);
    await openNewForm(page);
    // The default space is chosen for the person once the spaces arrive; that is not their input
    await page.waitForLoadState('networkidle');

    await page.locator('[data-testid="cancel-edit-button"]').click();
    await page.waitForURL((url) => url.pathname === `/${TENANT}`, { timeout: 10000 });
    await expect(leaveDialog(page)).toHaveCount(0);
  });

  test('delete-from-page: an admin deletes from More actions after a confirm that names the decision', async ({ page }) => {
    const created = await createDecision(admin, 'Page delete ' + Date.now());
    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, created.id);

    await page.locator('[data-testid="more-actions-button"]').click();
    await page.locator('[data-testid="delete-decision-button"]').click();

    const confirm = page.locator('mat-dialog-container', { hasText: `Delete ${created.display_id}?` });
    await expect(confirm).toBeVisible({ timeout: 5000 });
    // The copy describes the soft delete truthfully (30-day retention, no restore)
    await expect(confirm).toContainText('permanently erased after 30 days');
    await expect(confirm).toContainText('no restore option');
    await expect(confirm).not.toContainText('cannot be undone');
    await confirm.locator('button', { hasText: /^\s*Delete\s*$/ }).click();

    await expect(snackbar(page, `${created.display_id} deleted`)).toBeVisible({ timeout: 10000 });
    await page.waitForURL((url) => url.pathname === `/${TENANT}`, { timeout: 10000 });
    await expect(page.locator('.decision-card').first()).toBeVisible({ timeout: 10000 });
    await expect(page.locator('.decision-card', { hasText: created.title })).toHaveCount(0);
  });

  test('superseded-links-both-ways: the replaced decision links to its replacement and the replacement links back', async ({ page }) => {
    const older = await createDecision(admin, 'Page older decision ' + Date.now(), { status: 'accepted' });
    const newer = await createDecision(admin, 'Page newer decision ' + Date.now(), {
      relationships: [{ target_decision_id: older.id, relationship_type: 'supersedes' }]
    });
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, older.id);

    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Superseded');
    const line = page.locator('[data-testid="superseded-line"]');
    await expect(line).toContainText('This decision has been replaced');
    const forward = line.locator('[data-testid="superseded-by-link"]');
    await expect(forward).toHaveText(newer.display_id);
    await expect(forward).toHaveAttribute('href', `/${TENANT}/decision/${newer.id}`);
    await expect(line).toContainText(newer.title);
    // The replacement notice says what to do; there is no Change status here
    await expect(page.locator('[data-testid="change-status-button"]')).toHaveCount(0);

    // Following the link opens the replacement
    await forward.click();
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${newer.id}`, { timeout: 10000 });
    await expect(page.locator('[data-testid="decision-title"]')).toHaveText(newer.title, { timeout: 20000 });
    await expect(page.locator('[data-testid="decision-title"]')).toBeFocused();
    await expect(page.locator('[data-testid="superseded-line"]')).toHaveCount(0);
    const back = page.locator('[data-testid="supersedes-line"] [data-testid="supersedes-link"]');
    await expect(back).toHaveText(older.display_id);
    await expect(page.locator('[data-testid="supersedes-line"]')).toContainText(older.title);

    // And the link back opens the replaced decision again
    await back.click();
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${older.id}`, { timeout: 10000 });
    await expect(page.locator('[data-testid="decision-title"]')).toHaveText(older.title, { timeout: 20000 });
    await expect(page.locator('[data-testid="superseded-line"]')).toBeVisible();
  });

  test('already-replaced: a decision that is already replaced offers no second replacement, as an admin, and names Undo the replacement', async ({ page }) => {
    const older = await createDecision(admin, 'Page replaced once ' + Date.now(), { status: 'accepted' });
    await createDecision(admin, 'Page replacing ' + Date.now(), {
      relationships: [{ target_decision_id: older.id, relationship_type: 'supersedes' }]
    });
    const rules = await (await admin.get(`/api/decisions/${older.id}/status-rules`)).json();
    expect(rules.can_supersede).toBe(false);
    expect(rules.cannot_supersede_reason).toContain('Undo that replacement');

    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, older.id);
    await expect(page.locator('[data-testid="undo-supersede-button"]')).toHaveText(/Undo the replacement/);
    await page.locator('[data-testid="more-actions-button"]').click();
    await expect(page.locator('[data-testid="delete-decision-button"]')).toBeVisible();
    await expect(page.locator('[data-testid="supersede-menu-item"]')).toHaveCount(0);
  });

  test('entities-shown-as-written: a title and text with & and < read as typed and save unchanged', async ({ page }) => {
    const title = `R&D 5 < 6 ${Date.now()}`;
    const created = await createDecision(admin, title, { context: 'Fish & chips, 3 < 4' });
    const stored = await (await admin.get(`/api/decisions/${created.id}`)).json();
    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, created.id);

    await expect(page.locator('h1[data-testid="decision-title"]')).toHaveText(title);
    await expect(page.locator('[data-testid="section-context"]')).toContainText('Fish & chips, 3 < 4');
    await expect(page.locator('[data-testid="decision-read-view"]')).not.toContainText('&amp;');
    await expect(page.locator('[data-testid="decision-read-view"]')).not.toContainText('&lt;');

    await openEditForm(page, created.id);
    await expect(page.locator('[data-testid="title-input"]')).toHaveValue(title);
    await expect(page.locator('[data-testid="context-input"]')).toHaveValue('Fish & chips, 3 < 4');
    await page.locator('[data-testid="save-decision-button"]').click();
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });

    const after = await (await admin.get(`/api/decisions/${created.id}`)).json();
    expect(after.title).toBe(stored.title);
    expect(after.context).toBe(stored.context);
    await expect(page.locator('h1[data-testid="decision-title"]')).toHaveText(title);
  });

  test('formatted-text: bold, a list, a link and code show as formatting; cards show plain text; the form keeps the tags', async ({ page }) => {
    const title = 'Page formatted text ' + Date.now();
    const context = '<p>We chose <b>PostgreSQL</b> for its <a href="https://www.postgresql.org/docs/">documentation</a>.</p>'
      + '<ul><li>Run <code>make migrate</code> first</li><li>Then restart</li></ul>'
      + '<pre>psql -c "select 1"</pre>'
      + '&lt;script&gt;alert(1)&lt;/script&gt; <a href="javascript:alert(1)">not a link</a>';
    const created = await createDecision(admin, title, { context });
    const stored = await (await admin.get(`/api/decisions/${created.id}`)).json();
    await loginAsUser(page, ADMIN, PASSWORD);
    const dialogs: string[] = [];
    page.on('dialog', (dialog) => { dialogs.push(dialog.message()); dialog.dismiss(); });
    await openDecisionPage(page, created.id);

    const section = page.locator('[data-testid="section-context"]');
    await expect(section.locator('b')).toHaveText('PostgreSQL');
    await expect(section.locator('li')).toHaveText(['Run make migrate first', 'Then restart']);
    await expect(section.locator('li code')).toHaveText('make migrate');
    await expect(section.locator('pre')).toHaveText('psql -c "select 1"');
    const link = section.locator('a');
    await expect(link).toHaveCount(1);
    await expect(link).toHaveAttribute('href', 'https://www.postgresql.org/docs/');
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer nofollow');
    await expect(link).toHaveAttribute('target', '_blank');
    // What is not allowed stays text and does nothing
    await expect(section).toContainText('<script>alert(1)</script> not a link');
    await expect(section.locator('script')).toHaveCount(0);
    expect(dialogs).toEqual([]);
    // The title stays plain text
    await expect(page.locator('h1[data-testid="decision-title"] b')).toHaveCount(0);

    // The list card shows the words without tags
    await page.goto(`/${TENANT}`);
    const preview = page.locator('.decision-card', { hasText: title }).locator('[data-testid="decision-card-preview"]');
    await expect(preview).toContainText('We chose PostgreSQL for its documentation.', { timeout: 20000 });
    await expect(preview.locator('b, a, code, li')).toHaveCount(0);

    // The form shows the stored tags as typed text, and saving it unchanged stores the same text
    await openDecisionPage(page, created.id);
    await openEditForm(page, created.id);
    await expect(page.locator('[data-testid="context-input"]')).toHaveValue(/<b>PostgreSQL<\/b>/);
    // A typed "<script>" was stored escaped; it stays escaped where it would read as a tag
    await expect(page.locator('[data-testid="context-input"]')).toHaveValue(/&lt;script>alert\(1\)&lt;\/script>/);
    await page.locator('[data-testid="save-decision-button"]').click();
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    const after = await (await admin.get(`/api/decisions/${created.id}`)).json();
    expect(after.context).toBe(stored.context);
    await expect(page.locator('[data-testid="section-context"] b')).toHaveText('PostgreSQL');
  });

  test('history-log: entries are compact, open one at a time on request, and a long history shows the latest five', async ({ page }) => {
    const created = await createDecision(admin, 'Page long history ' + Date.now());
    for (let index = 1; index <= 6; index++) {
      const response = await admin.put(`/api/decisions/${created.id}`, {
        data: { context: `Context, version ${index}.`, change_reason: index === 6 ? 'Final wording agreed' : '' },
        headers: await csrfHeaders(admin)
      });
      expect(response.ok(), await response.text()).toBeTruthy();
    }
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    const entries = historyEntries(page);
    await expect(entries).toHaveCount(5);
    const showAll = page.locator('[data-testid="history-show-all"]');
    await expect(showAll).toHaveText('Show all 7');

    const newest = entries.first();
    const toggle = newest.locator('[data-testid="history-toggle"]');
    expect(await words(newest.locator('[data-testid="history-summary"]'))).toBe('Edited');
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await expect(newest).not.toContainText('Final wording agreed');
    await expect(newest.locator('[data-testid="history-note-hint"]')).toBeVisible();
    // The whole row is the button, at least 44 pixels high
    const box = await toggle.boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(44);

    await toggle.focus();
    await page.keyboard.press('Enter');
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(newest.locator('[data-testid="history-note"]')).toContainText('Final wording agreed');
    await expect(newest.locator('[data-testid="history-snapshot"]')).toContainText('Context, version 5.');
    await page.keyboard.press('Space');
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');

    await showAll.click();
    await expect(entries).toHaveCount(7);
    expect(await words(entries.last().locator('[data-testid="history-summary"]'))).toBe('Recorded as Proposed');
    await expect(showAll).toHaveText('Show the latest 5');
  });

  test('back-after-the-form: Back after Save, Cancel or Create does not reopen the form', async ({ page }) => {
    const created = await createDecision(admin, 'Page back ' + Date.now());
    await loginAsUser(page, ADMIN, PASSWORD);
    const listPath = `/${TENANT}`;
    const pagePath = `/${TENANT}/decision/${created.id}`;

    /** From the list, open the decision page from its card, then Edit. */
    async function listThenPageThenEdit(): Promise<void> {
      await page.goto(listPath);
      const open = page.locator('.decision-card', { hasText: created.title }).locator('[data-testid="decision-card-open"]');
      await open.click({ timeout: 20000 });
      await page.waitForURL((url) => url.pathname === pagePath, { timeout: 10000 });
      await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible({ timeout: 20000 });
      await openEditForm(page, created.id);
    }

    // Save from a form opened with Edit: back one step, fresh text, the message, focus on the heading,
    // no question about unsaved changes; one more Back lands on the list
    await listThenPageThenEdit();
    const savedTitle = created.title + ' (saved)';
    await page.locator('[data-testid="title-input"]').fill(savedTitle);
    await page.locator('[data-testid="save-decision-button"]').click();
    await page.waitForURL((url) => url.pathname === pagePath, { timeout: 10000 });
    await expect(page.locator('h1[data-testid="decision-title"]')).toHaveText(savedTitle, { timeout: 20000 });
    await expect(snackbar(page, 'Changes saved')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('[data-testid="decision-title"]')).toBeFocused();
    await expect(leaveDialog(page)).toHaveCount(0);
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname).toBe(listPath);

    // Cancel from a form opened with Edit: back one step; one more Back lands on the list
    await listThenPageThenEdit();
    await page.locator('[data-testid="cancel-edit-button"]').click();
    await page.waitForURL((url) => url.pathname === pagePath, { timeout: 10000 });
    await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible({ timeout: 20000 });
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname).toBe(listPath);

    // A form opened directly (deep link): the page takes its place, so Back does not reopen it
    await page.goto(`${pagePath}/edit`);
    await expect(page.locator('[data-testid="form-title"]')).toHaveText('Edit decision', { timeout: 20000 });
    await page.locator('[data-testid="save-decision-button"]').click();
    await page.waitForURL((url) => url.pathname === pagePath, { timeout: 10000 });
    await expect(snackbar(page, 'Changes saved')).toBeVisible({ timeout: 10000 });
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname).not.toMatch(/\/edit$/);

    // Create: the new decision's page takes the form's place
    await page.goto(listPath);
    await openNewForm(page);
    await page.locator('[data-testid="title-input"]').fill('Page back created ' + Date.now());
    await page.locator('[data-testid="save-decision-button"]').click();
    await page.waitForURL((url) => /\/decision\/\d+$/.test(url.pathname), { timeout: 10000 });
    await page.goBack();
    await expect.poll(() => new URL(page.url()).pathname).toBe(listPath);
  });

  test('status-change-with-required-note: when the organisation requires a note, the status changes only with one', async ({ page }) => {
    await setRules(admin, { status_change_note_required: true });
    const created = await createDecision(admin, 'Page note required ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    await page.locator('[data-testid="change-status-button"]').click();
    const dialog = page.locator('mat-dialog-container:has([data-testid="status-dialog"])');
    await expect(dialog).toBeVisible({ timeout: 10000 });
    await expect(dialog).toContainText('Note (required)');
    await dialog.locator('[data-testid="status-option-accepted"]').click();
    await expect(dialog.locator('[data-testid="status-dialog-submit"]')).toBeDisabled();
    await dialog.locator('[data-testid="status-note"]').fill('Agreed at the team meeting');
    await expect(dialog.locator('[data-testid="status-dialog-submit"]')).toBeEnabled();
    await dialog.locator('[data-testid="status-dialog-submit"]').click();

    await expect(dialog).toBeHidden({ timeout: 10000 });
    await expect(page.locator('[data-testid="decision-status"]')).toContainText('Accepted');
    const newest = historyEntries(page).first();
    expect(await words(newest.locator('[data-testid="history-summary"]'))).toBe('Proposed → to Accepted');
    await newest.locator('[data-testid="history-toggle"]').click();
    await expect(newest.locator('[data-testid="history-note"]')).toContainText('Agreed at the team meeting');
  });

  test('locked-text: the read view shows the lock notice and the form shows the text as text but still saves spaces and owner', async ({ page }) => {
    await setRules(admin, { accepted_text_policy: 'locked' });
    const created = await createDecision(admin, 'Page locked text ' + Date.now(), { status: 'accepted' });
    await loginAsUser(page, ADMIN, PASSWORD);
    await openDecisionPage(page, created.id);

    const notice = page.locator('[data-testid="text-lock-notice"]');
    await expect(notice).toContainText(`${created.display_id} is accepted and locked`);
    await expect(notice.locator('[data-testid="lock-reopen-button"]')).toBeEnabled();
    await expect(notice.locator('[data-testid="lock-supersede-button"]')).toBeEnabled();
    // Supersede is offered by the notice, so not a second time in More actions
    await page.locator('[data-testid="more-actions-button"]').click();
    await expect(page.locator('[data-testid="delete-decision-button"]')).toBeVisible();
    await expect(page.locator('[data-testid="supersede-menu-item"]')).toHaveCount(0);
    // Close the menu and wait until it has gone: a key pressed while it is still opening can be lost
    await expect(async () => {
      await page.keyboard.press('Escape');
      await expect(page.locator('.mat-mdc-menu-panel')).toHaveCount(0, { timeout: 1000 });
    }).toPass({ timeout: 10000 });

    await openEditForm(page, created.id);
    const lockedText = page.locator('[data-testid="locked-text"]');
    await expect(lockedText).toContainText(created.title);
    await expect(lockedText).toContainText(CONTEXT);
    await expect(page.locator('[data-testid="title-input"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="context-input"]')).toHaveCount(0);
    // The form says why, without the actions of the decision page
    await expect(page.locator('[data-testid="text-lock-notice"]')).toBeVisible();
    await expect(page.locator('[data-testid="lock-reopen-button"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="lock-supersede-button"]')).toHaveCount(0);

    // The spaces and the owner can still be changed
    await openSelect(page, 'spaces-select');
    await page.locator('mat-option', { hasText: 'Engineering' }).click();
    await page.locator('.cdk-overlay-transparent-backdrop').click();
    await expect(page.locator('mat-option')).toHaveCount(0);
    await openSelect(page, 'owner-select');
    await page.locator('mat-option:has-text("Test Steward")').click();
    await page.locator('[data-testid="save-decision-button"]').click();

    await expect(snackbar(page, 'Changes saved')).toBeVisible({ timeout: 10000 });
    await page.waitForURL((url) => url.pathname === `/${TENANT}/decision/${created.id}`, { timeout: 10000 });
    await expect(page.locator('[data-testid="decision-spaces"]')).toContainText('Engineering');
    await expect(page.locator('[data-testid="decision-owner"]')).toContainText('Test Steward');
    const stored = await (await admin.get(`/api/decisions/${created.id}`)).json();
    expect(stored.title).toBe(created.title);
    expect(stored.context).toBe(CONTEXT);
  });

  test('member-without-rights: under admins and stewards a member sees no Change status, and is told why', async ({ page }) => {
    await setRules(admin, { status_change_authority: 'stewards' });
    const created = await createDecision(admin, 'Page member without rights ' + Date.now());
    await loginAsUser(page, MEMBER, PASSWORD);
    await openDecisionPage(page, created.id);

    await expect(page.locator('[data-testid="change-status-button"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="change-status-reason"]')).toContainText('only admins and stewards may');
    // A plain member can neither delete nor supersede here, so there is no More actions menu
    await expect(page.locator('[data-testid="more-actions-button"]')).toHaveCount(0);
    // The text can still be edited
    await expect(page.locator('[data-testid="edit-decision-button"]')).toBeVisible();
  });

  test('super-admin-cannot-open: a super admin is sent to the dashboard and never sees Edit', async ({ page }) => {
    const created = await createDecision(admin, 'Page super admin ' + Date.now());
    await loginAsSuperAdmin(page);

    // The super admin account manages organisations and does not read their decisions
    await page.goto(`/${TENANT}/decision/${created.id}`, { waitUntil: 'domcontentloaded' });
    await page.waitForURL('**/superadmin/dashboard**', { timeout: 20000 });
    await expect(page.locator('[data-testid="decision-read-view"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="edit-decision-button"]')).toHaveCount(0);

    await page.goto(`/${TENANT}/decision/${created.id}/edit`, { waitUntil: 'domcontentloaded' });
    await page.waitForURL('**/superadmin/dashboard**', { timeout: 20000 });
    await expect(page.locator('[data-testid="save-decision-button"]')).toHaveCount(0);
  });
});

// The decision form is described in words that fit any team; the decision page
// uses the same labels as its section headings.
const FIELD_WORDING: Record<string, { placeholder: string; hint: string }> = {
  title: {
    placeholder: 'For example: Move to quarterly pricing reviews',
    hint: 'A short name people will recognise in a list.'
  },
  context: {
    placeholder: 'What prompted this decision? Describe the situation, the problem and anything that limits your options.',
    hint: 'The background someone needs to understand why this came up.'
  },
  decision: {
    placeholder: 'What did you decide? State the choice plainly and mention the options you turned down.',
    hint: 'What was decided, in words that make sense on their own.'
  },
  consequences: {
    placeholder: 'What changes because of this? Include the benefits, the costs and the risks you accept.',
    hint: 'What follows from the decision, good and bad.'
  }
};

test.describe('Decision form wording', () => {
  test('field-wording: the new decision form explains each field for any team', async ({ page }) => {
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}`);
    await openNewForm(page);

    const form = page.locator('form.decision-form');
    for (const [field, wording] of Object.entries(FIELD_WORDING)) {
      const input = form.locator(`[data-testid="${field}-input"]`);
      await expect(input).toHaveAttribute('placeholder', wording.placeholder);
      const formField = form.locator('mat-form-field', { has: page.locator(`[data-testid="${field}-input"]`) });
      await expect(formField.locator('mat-hint')).toHaveText(wording.hint);
    }
    for (const label of ['Context', 'Decision', 'Consequences']) {
      await expect(form.locator('mat-label', { hasText: new RegExp(`^${label}$`) })).toBeVisible();
    }
    await expect(form).not.toContainText(/architecture|ADR/i);
  });

  test('edit-form-wording: the edit form uses the same wording as the new form', async ({ page }) => {
    const api = await apiAs(ADMIN);
    const created = await createDecision(api, 'Page wording ' + Date.now());
    await api.dispose();
    await loginAsUser(page, MEMBER, PASSWORD);
    await page.goto(`/${TENANT}/decision/${created.id}/edit`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-testid="form-title"]')).toHaveText('Edit decision', { timeout: 20000 });

    // The fields are filled in, so their placeholders are not shown; the labels and hints are the same
    const form = page.locator('form.decision-form');
    for (const [field, wording] of Object.entries(FIELD_WORDING)) {
      const formField = form.locator('mat-form-field', { has: page.locator(`[data-testid="${field}-input"]`) });
      await expect(formField.locator('mat-hint')).toHaveText(wording.hint);
    }
    for (const label of ['Context', 'Decision', 'Consequences']) {
      await expect(form.locator('mat-label', { hasText: new RegExp(`^${label}$`) })).toBeVisible();
    }
  });
});
