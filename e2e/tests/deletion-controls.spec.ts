import { test, expect, Page } from '@playwright/test';
import { loginAsUser, dismissOverlays } from '../fixtures/auth';

/** Open the full page of the first decision (cards on the list open the modal instead). */
async function openFirstDecisionPage(page: Page): Promise<void> {
  const response = await page.request.get('/api/decisions');
  const decisions: Array<{ id: number }> = response.ok() ? await response.json() : [];
  expect(decisions.length, 'decisions to open').toBeGreaterThan(0);
  await page.goto(`/test-org.com/decision/${decisions[0].id}`);
  await page.waitForURL(/.*decision\/\d+.*/, { timeout: 10000 });
  await page.waitForSelector('input[formcontrolname="title"]', { timeout: 10000 });
  await page.waitForLoadState('networkidle');
}

test.describe('Deletion Controls', () => {
  test('regular-user-cannot-delete-decision: Regular user should NOT see delete button', async ({ page }) => {
    await loginAsUser(page, 'user@test-org.com', 'TestPass123');

    // Wait for page to load completely
    await page.waitForLoadState('networkidle');
    await page.waitForSelector('h1', { timeout: 10000 });
    await page.waitForTimeout(2000);

    // Check for decisions
    const emptyState = page.locator('h2:has-text("No decisions yet")');
    const decisionCard = page.locator('.decision-card').first();

    if (await emptyState.isVisible({ timeout: 3000 }).catch(() => false)) {
      test.skip(true, 'No decisions available to test deletion');
      return;
    }

    if (!(await decisionCard.isVisible({ timeout: 5000 }).catch(() => false))) {
      test.skip(true, 'Decision cards not visible');
      return;
    }

    // Cards on the list open the decision modal; the delete control under test is on the full page
    await openFirstDecisionPage(page);

    // Look for delete button - it should NOT be visible for regular users
    const deleteButton = page.locator('button:has-text("Delete")');
    const deleteButtonVisible = await deleteButton.isVisible({ timeout: 2000 }).catch(() => false);

    // Assert that delete button is NOT visible
    expect(deleteButtonVisible).toBe(false);
  });

  test('admin-can-see-delete-button: Admin should see delete button on decision detail', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');

    // Wait for page to load completely
    await page.waitForLoadState('networkidle');
    await page.waitForSelector('h1', { timeout: 10000 });
    await page.waitForTimeout(2000);

    // Check for decisions
    const emptyState = page.locator('h2:has-text("No decisions yet")');
    const decisionCard = page.locator('.decision-card').first();

    if (await emptyState.isVisible({ timeout: 3000 }).catch(() => false)) {
      test.skip(true, 'No decisions available to test deletion');
      return;
    }

    if (!(await decisionCard.isVisible({ timeout: 5000 }).catch(() => false))) {
      test.skip(true, 'Decision cards not visible');
      return;
    }

    // Cards on the list open the decision modal; the delete control under test is on the full page
    await openFirstDecisionPage(page);

    // Look for delete button - it SHOULD be visible for admins
    const deleteButton = page.locator('button:has-text("Delete")');
    await expect(deleteButton).toBeVisible({ timeout: 5000 });
  });

  test('steward-can-see-delete-button: Steward should see delete button on decision detail', async ({ page }) => {
    await loginAsUser(page, 'steward@test-org.com', 'TestPass123');

    // Wait for page to load completely
    await page.waitForLoadState('networkidle');
    await page.waitForSelector('h1', { timeout: 10000 });
    await page.waitForTimeout(2000);

    // Check for decisions
    const emptyState = page.locator('h2:has-text("No decisions yet")');
    const decisionCard = page.locator('.decision-card').first();

    if (await emptyState.isVisible({ timeout: 3000 }).catch(() => false)) {
      test.skip(true, 'No decisions available to test deletion');
      return;
    }

    if (!(await decisionCard.isVisible({ timeout: 5000 }).catch(() => false))) {
      test.skip(true, 'Decision cards not visible');
      return;
    }

    // Cards on the list open the decision modal; the delete control under test is on the full page
    await openFirstDecisionPage(page);

    // Look for delete button - it SHOULD be visible for stewards
    const deleteButton = page.locator('button:has-text("Delete")');
    await expect(deleteButton).toBeVisible({ timeout: 5000 });
  });

  test('delete-confirmation-shows-warning: When clicking delete, shows warning about 30-day retention', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');

    // Wait for page to load completely
    await page.waitForLoadState('networkidle');
    await page.waitForSelector('h1', { timeout: 10000 });
    await page.waitForTimeout(2000);

    // The admin onboarding dialog opens a moment after the page loads and would
    // cover the form; close it for good before going on.
    const gotItButton = page.locator('button:has-text("Got it")');
    const onboardingShown = await gotItButton
      .waitFor({ state: 'visible', timeout: 5000 })
      .then(() => true)
      .catch(() => false);
    if (onboardingShown) {
      await gotItButton.click();
      await expect(gotItButton).toBeHidden({ timeout: 3000 });
    }

    // Open the full-page form of an existing decision (cards on the list open the modal)
    const decisionsResponse = await page.request.get('/api/decisions');
    const decisions: Array<{ id: number }> = decisionsResponse.ok() ? await decisionsResponse.json() : [];
    if (decisions.length === 0) {
      test.skip(true, 'No decisions available to test deletion');
      return;
    }

    await page.goto(`/test-org.com/decision/${decisions[0].id}`);
    await page.waitForURL(/.*decision\/\d+.*/, { timeout: 10000 });
    await page.waitForSelector('input[formcontrolname="title"]', { timeout: 10000 });
    await page.waitForLoadState('networkidle');

    // Look for delete button
    const deleteButton = page.locator('button:has-text("Delete")');
    if (!(await deleteButton.isVisible({ timeout: 5000 }).catch(() => false))) {
      test.skip(true, 'Delete button not visible');
      return;
    }

    // Dismiss any overlays before clicking delete button
    await dismissOverlays(page);
    await page.waitForTimeout(500);

    // Click the delete button
    await deleteButton.click();

    // Wait for confirmation dialog to appear
    await page.waitForTimeout(1000);

    // Look for confirmation dialog with delete/retention warning
    const dialogTitle = page.locator('h2:has-text("Delete Decision"), mat-dialog-container h2:has-text("Delete")');
    await expect(dialogTitle).toBeVisible({ timeout: 5000 });

    // The message must describe the soft delete truthfully: hidden now, erased after
    // the 30-day retention window, and no restore option in the app.
    const dialogMessage = page.locator('mat-dialog-content, .mat-mdc-dialog-content');
    const messageText = (await dialogMessage.textContent()) || '';

    expect(messageText).toContain('permanently erased after 30 days');
    expect(messageText).toContain('no restore option');
    expect(messageText.toLowerCase()).not.toContain('cannot be undone');

    // Cancel the deletion (don't actually delete)
    const cancelButton = page.locator('button:has-text("Cancel")');
    if (await cancelButton.isVisible({ timeout: 2000 }).catch(() => false)) {
      await cancelButton.click();
    } else {
      // Alternative: press Escape to close dialog
      await page.keyboard.press('Escape');
    }

    // Wait for dialog to close
    await page.waitForTimeout(500);
  });
});
