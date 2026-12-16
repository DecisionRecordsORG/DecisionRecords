import { test, expect, Page } from '@playwright/test';
import { loginAsUser } from '../fixtures/auth';

/**
 * Who may delete a decision. Delete is under More actions on the decision page
 * (/:tenant/decision/:id), for admins and stewards only.
 */

/** Open the decision page of the first decision. */
async function openFirstDecisionPage(page: Page): Promise<void> {
  const response = await page.request.get('/api/decisions');
  const decisions: Array<{ id: number }> = response.ok() ? await response.json() : [];
  expect(decisions.length, 'decisions to open').toBeGreaterThan(0);
  await page.goto(`/test-org.com/decision/${decisions[0].id}`);
  await page.waitForURL(/.*decision\/\d+$/, { timeout: 10000 });
  await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible({ timeout: 20000 });
}

test.describe('Deletion Controls', () => {
  test('regular-user-cannot-delete-decision: Regular user should NOT see delete button', async ({ page }) => {
    await loginAsUser(page, 'user@test-org.com', 'TestPass123');
    await openFirstDecisionPage(page);

    // More actions may still offer Supersede to a member; whatever it holds, Delete is not in it
    const more = page.locator('[data-testid="more-actions-button"]');
    if (await more.count() > 0) {
      await more.click();
      await expect(page.locator('[role="menu"]')).toBeVisible();
    }
    await expect(page.locator('[data-testid="delete-decision-button"]')).toHaveCount(0);
  });

  test('admin-can-see-delete-button: Admin should see delete button on the decision page', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');
    await openFirstDecisionPage(page);

    await page.locator('[data-testid="more-actions-button"]').click();
    await expect(page.locator('[data-testid="delete-decision-button"]')).toBeVisible({ timeout: 5000 });
  });

  test('steward-can-see-delete-button: Steward should see delete button on the decision page', async ({ page }) => {
    await loginAsUser(page, 'steward@test-org.com', 'TestPass123');
    await openFirstDecisionPage(page);

    await page.locator('[data-testid="more-actions-button"]').click();
    await expect(page.locator('[data-testid="delete-decision-button"]')).toBeVisible({ timeout: 5000 });
  });

  test('delete-confirmation-shows-warning: When clicking delete, shows warning about 30-day retention', async ({ page }) => {
    await loginAsUser(page, 'admin@test-org.com', 'TestPass123');
    await openFirstDecisionPage(page);
    const displayId = ((await page.locator('[data-testid="decision-id"]').textContent()) || '').trim();

    await page.locator('[data-testid="more-actions-button"]').click();
    await page.locator('[data-testid="delete-decision-button"]').click();

    const dialog = page.locator('mat-dialog-container');
    await expect(dialog.locator('h2')).toHaveText(`Delete ${displayId}?`, { timeout: 5000 });

    // The message must describe the soft delete truthfully: hidden now, erased after
    // the 30-day retention window, and no restore option in the app.
    const messageText = (await dialog.locator('mat-dialog-content, .mat-mdc-dialog-content').textContent()) || '';
    expect(messageText).toContain('permanently erased after 30 days');
    expect(messageText).toContain('no restore option');
    expect(messageText.toLowerCase()).not.toContain('cannot be undone');

    // Cancel: nothing is deleted
    await dialog.locator('button:has-text("Cancel")').click();
    await expect(dialog).toHaveCount(0, { timeout: 5000 });
    await expect(page.locator('[data-testid="decision-read-view"]')).toBeVisible();
  });
});
