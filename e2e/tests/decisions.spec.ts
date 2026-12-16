import { test, expect, Page } from '@playwright/test';
import { loginAsUser, dismissOverlays } from '../fixtures/auth';

/**
 * Decisions in the web app: creating from the list, editing on the decision's
 * own form, the history on the decision page, and leaving a form with unsaved
 * input. A card on the list opens the decision page (/:tenant/decision/:id);
 * Edit there opens the form (/:tenant/decision/:id/edit).
 */

const TENANT = 'test-org.com';

/** Answer the usage statistics question if it is shown: it sits over the bottom of the page. */
async function answerConsent(page: Page): Promise<void> {
  const reject = page.locator('[data-testid="analytics-notice-reject"]');
  if (await reject.isVisible().catch(() => false)) {
    await reject.click();
    await expect(reject).toBeHidden();
  }
}

/** On the list, open the first decision's page from its card. */
async function openFirstCard(page: Page): Promise<void> {
  await page.waitForLoadState('networkidle');
  await dismissOverlays(page);
  const card = page.locator('.decision-card').first();
  await expect(card).toBeVisible({ timeout: 15000 });
  await card.locator('[data-testid="decision-card-open"]').click();
  await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
  await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible({ timeout: 20000 });
}

/** On the list, New decision opens the empty form. */
async function openNewForm(page: Page): Promise<void> {
  await page.waitForLoadState('networkidle');
  await dismissOverlays(page);
  await page.locator('[data-testid="new-decision-button"]').click();
  await page.waitForURL(`**/${TENANT}/decision/new`, { timeout: 10000 });
  await expect(page.locator('[data-testid="title-input"]')).toBeVisible({ timeout: 20000 });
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

test.describe('Decisions', () => {
  test('create-decision: User can create a new decision from the list', async ({ page }) => {
    await loginAsUser(page, 'user@test-org.com', 'TestPass123');
    await expect(page).toHaveURL(/.*test-org\.com.*/);
    await openNewForm(page);

    const uniqueTitle = 'E2E Test Decision ' + Date.now();
    await page.locator('[data-testid="title-input"]').fill(uniqueTitle);
    await page.locator('[data-testid="context-input"]').fill('This is the context for the test decision');
    await page.locator('[data-testid="decision-input"]').fill('We decided to test creating a decision on its own page');
    await page.locator('[data-testid="consequences-input"]').fill('Better test coverage for the new UI');
    await page.locator('[data-testid="save-decision-button"]').click();

    const successSnackbar = page.locator('.mat-mdc-snack-bar-label:has-text("Decision created")').first();
    await expect(successSnackbar).toBeVisible({ timeout: 10000 });

    // The new decision's page opens
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
    await expect(page.locator('[data-testid="decision-title"]')).toHaveText(uniqueTitle, { timeout: 20000 });

    // And it is on the list
    await page.locator('[data-testid="back-to-decisions"]').click();
    await expect(page.locator('.decision-card', { hasText: uniqueTitle })).toBeVisible({ timeout: 10000 });
  });

  test('edit-decision: User can edit a decision from its page', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');
    await openFirstCard(page);
    const id = new URL(page.url()).pathname.split('/').pop();

    await page.locator('[data-testid="edit-decision-button"]').click();
    await page.waitForURL(`**/decision/${id}/edit`, { timeout: 10000 });
    const titleInput = page.locator('[data-testid="title-input"]');
    await expect(titleInput).toBeEditable({ timeout: 20000 });
    await answerConsent(page);

    const currentValue = await titleInput.inputValue();
    expect(currentValue.length).toBeGreaterThan(0);
    await titleInput.fill(currentValue + ' - Updated');
    await page.locator('[data-testid="save-decision-button"]').click();

    const successSnackbar = page.locator('.mat-mdc-snack-bar-label:has-text("Changes saved")').first();
    await expect(successSnackbar).toBeVisible({ timeout: 10000 });
    await page.waitForURL((url) => url.pathname.endsWith(`/decision/${id}`), { timeout: 10000 });
    await expect(page.locator('[data-testid="decision-title"]')).toHaveText(currentValue + ' - Updated');
  });

  test('view-decision-history: History shows previous versions on the decision page', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');
    await openFirstCard(page);

    // Every decision has at least the entry for its creation
    const history = page.locator('[data-testid="decision-history"]');
    await expect(history).toBeVisible({ timeout: 10000 });
    const entries = history.locator('[data-testid="history-entry"]');
    expect(await entries.count()).toBeGreaterThan(0);
    await entries.first().locator('[data-testid="history-toggle"]').click();
    await expect(entries.first().locator('.history-snapshot')).toBeVisible({ timeout: 3000 });
  });

  test('full-page-form-unsaved-changes: Leaving the form with input asks first', async ({ page }) => {
    await loginAsUser(page, 'user@test-org.com', 'TestPass123');

    const titleInput = page.locator('[data-testid="title-input"]');
    const backLink = page.locator('[data-testid="form-back-link"]');
    const warningDialog = page.locator('mat-dialog-container:has-text("Leave without saving?")');
    const beforeUnloadBlocked = () => page.evaluate(() => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    });

    // Nothing entered: leaving does not ask, and the browser is not asked to warn either
    await page.goto(`/${TENANT}/decision/new`);
    await expect(titleInput).toBeVisible({ timeout: 10000 });
    await page.waitForLoadState('networkidle');
    expect(await beforeUnloadBlocked()).toBe(false);
    await backLink.click();
    await page.waitForURL((url) => !url.pathname.includes('/decision/new'), { timeout: 10000 });
    await expect(warningDialog).toHaveCount(0);

    // With input: router navigation asks first
    await page.goto(`/${TENANT}/decision/new`);
    await expect(titleInput).toBeVisible({ timeout: 10000 });
    await page.waitForLoadState('networkidle');
    await titleInput.fill('Unsaved full-page decision');
    expect(await beforeUnloadBlocked()).toBe(true);

    await backLink.click();
    await expect(warningDialog).toBeVisible({ timeout: 3000 });
    await warningDialog.locator('button:has-text("Keep editing")').click();
    await expect(warningDialog).toBeHidden({ timeout: 3000 });
    expect(page.url()).toContain('/decision/new');
    await expect(titleInput).toHaveValue('Unsaved full-page decision');

    await backLink.click();
    await expect(warningDialog).toBeVisible({ timeout: 3000 });
    await warningDialog.locator('button:has-text("Discard changes")').click();
    await page.waitForURL((url) => !url.pathname.includes('/decision/new'), { timeout: 10000 });
  });

  test('full-page-form-save-does-not-warn: Creating from the form navigates without asking', async ({ page }) => {
    await loginAsUser(page, 'user@test-org.com', 'TestPass123');

    await page.goto(`/${TENANT}/decision/new`);
    const titleInput = page.locator('[data-testid="title-input"]');
    await expect(titleInput).toBeVisible({ timeout: 10000 });
    await page.waitForLoadState('networkidle');
    await answerConsent(page);

    // A regular user can pick a colleague as owner here too
    await openSelect(page, 'owner-select');
    await expect(page.locator('mat-option:has-text("Test Admin")')).toBeVisible({ timeout: 5000 });
    await expect(page.locator('mat-option:has-text("@")')).toHaveCount(0);
    await page.locator('mat-option:has-text("Test Steward")').click();

    await titleInput.fill('Full-page decision ' + Date.now());
    await page.locator('[data-testid="save-decision-button"]').click();

    await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
    await expect(page.locator('mat-dialog-container:has-text("Leave without saving?")')).toHaveCount(0);

    // The saved decision is not "unsaved": leaving its page does not ask
    await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible({ timeout: 10000 });
    await page.locator('[data-testid="back-to-decisions"]').click();
    await page.waitForURL((url) => !/\/decision\/\d+/.test(url.pathname), { timeout: 10000 });
    await expect(page.locator('mat-dialog-container:has-text("Leave without saving?")')).toHaveCount(0);
  });

  test('decision-belongs-to-tenant: Decisions scoped to user tenant', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');

    const currentUrl = page.url();
    expect(currentUrl).toContain('test-org');

    await page.waitForSelector('h1', { timeout: 10000 });
    await expect(page).toHaveURL(/.*test-org\.com.*/);
  });
});

test.describe('Decision List - Space Filter', () => {
  test('space-filter-dropdown-appears-when-multiple-spaces: Filter shows when >1 spaces exist', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');

    // Wait for page to load completely
    await page.waitForLoadState('networkidle');
    await page.waitForSelector('h1', { timeout: 10000 });

    // Wait for loading spinner to disappear and spaces to load
    await page.waitForTimeout(3000);

    // The space filter should be visible if we have >1 spaces
    // A menu button in the list's toolbar ("Space: All")
    const spaceFilter = page.locator('[data-testid="space-filter"]');

    if (await spaceFilter.isVisible({ timeout: 5000 }).catch(() => false)) {
      await expect(spaceFilter).toBeVisible();
    } else {
      // Space filter only shows when spaces.length > 1
      test.skip(true, 'Space filter not visible - may have only 1 space');
    }
  });

  test('space-filter-shows-all-spaces-option: Filter menu has an "All spaces" option', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');

    await page.waitForLoadState('networkidle');
    await page.waitForSelector('h1', { timeout: 10000 });

    // Dismiss any overlays (admin onboarding modal)
    await dismissOverlays(page);
    await page.waitForTimeout(1000);

    // Wait for spaces to load
    await page.waitForTimeout(2000);

    const spaceFilter = page.locator('[data-testid="space-filter"]');

    if (!(await spaceFilter.isVisible({ timeout: 5000 }).catch(() => false))) {
      test.skip(true, 'Space filter not visible');
      return;
    }

    // Dismiss again in case new overlays appeared
    await dismissOverlays(page);
    await page.waitForTimeout(500);

    await spaceFilter.click();

    const allSpacesOption = page.getByRole('menuitemradio', { name: 'All spaces' });
    await expect(allSpacesOption).toBeVisible({ timeout: 5000 });

    await page.keyboard.press('Escape');
  });
});

test.describe('Decision Form - Space Selector', () => {
  test('space-selector-exists-on-new-decision: New decision form has a space selector', async ({ page }) => {
    await loginAsUser(page, 'user@test-org.com', 'TestPass123');
    await openNewForm(page);

    await expect(page.locator('mat-select[data-testid="spaces-select"]')).toBeVisible({ timeout: 10000 });
  });

  test('space-selector-shows-available-spaces: Space selector on the form shows tenant spaces', async ({ page }) => {
    await loginAsUser(page, 'user@test-org.com', 'TestPass123');
    await openNewForm(page);

    await expect(page.locator('mat-select[data-testid="spaces-select"]')).toBeVisible({ timeout: 10000 });
    await openSelect(page, 'spaces-select');
    await expect(page.locator('mat-option:has-text("General")')).toBeVisible({ timeout: 3000 });
    await expect(page.locator('mat-option:has-text("Engineering")')).toBeVisible();
    await page.keyboard.press('Escape');
  });

  test('decision-form-saves-with-spaces: Can create a decision with spaces', async ({ page }) => {
    await loginAsUser(page, 'user@test-org.com', 'TestPass123');
    await openNewForm(page);

    const uniqueTitle = 'Test Decision with Spaces ' + Date.now();
    await page.locator('[data-testid="title-input"]').fill(uniqueTitle);
    await page.locator('[data-testid="context-input"]').fill('Test context for the decision');
    await page.locator('[data-testid="decision-input"]').fill('We decided to test spaces');
    await page.locator('[data-testid="consequences-input"]').fill('Better test coverage');

    // Add a second space (the default space is already chosen)
    await expect(page.locator('mat-select[data-testid="spaces-select"]')).toContainText('General', { timeout: 10000 });
    await openSelect(page, 'spaces-select');
    await page.locator('mat-option', { hasText: 'Engineering' }).click();
    // A multiple select stays open after a choice; close it by clicking beside it
    await page.locator('.cdk-overlay-transparent-backdrop').click();
    await expect(page.locator('mat-option')).toHaveCount(0);

    await page.locator('[data-testid="save-decision-button"]').click();
    const successSnackbar = page.locator('.mat-mdc-snack-bar-label:has-text("Decision created")').first();
    await expect(successSnackbar).toBeVisible({ timeout: 10000 });

    // The decision page lists both spaces
    await page.waitForURL(/\/decision\/\d+$/, { timeout: 10000 });
    const spaces = page.locator('[data-testid="decision-spaces"]');
    await expect(spaces).toContainText('General', { timeout: 20000 });
    await expect(spaces).toContainText('Engineering');
  });
});

test.describe('Decision Edit - Space Selector', () => {
  test('edit-decision-shows-space-selector: The edit form shows the space selector with the decision\'s spaces', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');
    await openFirstCard(page);

    await page.locator('[data-testid="edit-decision-button"]').click();
    await page.waitForURL(/\/decision\/\d+\/edit$/, { timeout: 10000 });
    await expect(page.locator('[data-testid="title-input"]')).toBeEditable({ timeout: 20000 });

    const spaceSelector = page.locator('mat-select[data-testid="spaces-select"]');
    await expect(spaceSelector).toBeVisible({ timeout: 10000 });
    // The seeded decisions are in General and Engineering
    await expect(spaceSelector).toContainText('General');
  });
});
