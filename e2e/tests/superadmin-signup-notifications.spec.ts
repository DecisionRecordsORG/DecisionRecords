import { test, expect, Page } from '@playwright/test';
import { loginAsSuperAdmin } from '../fixtures/auth';

/**
 * The super admin switch "Email me when someone signs up", on the email
 * settings page next to the notification address. On by default; each
 * change is saved at once and kept after a reload.
 */
async function openEmailSettings(page: Page): Promise<void> {
  await page.goto('/superadmin/email', { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('signup-notifications-toggle')).toBeVisible({ timeout: 15000 });
}

function toggleSwitch(page: Page) {
  return page.getByTestId('signup-notifications-toggle').getByRole('switch');
}

async function flip(page: Page, expected: boolean): Promise<void> {
  const saved = page.waitForResponse(response =>
    response.url().includes('/api/system/signup-notifications') && response.request().method() === 'PUT');
  await toggleSwitch(page).click();
  const response = await saved;
  expect(response.ok()).toBeTruthy();
  expect((await response.json()).enabled).toBe(expected);
}

test.describe('Super admin sign-up notifications switch', () => {
  test.afterEach(async ({ page }) => {
    // Leave the switch on, as a fresh installation has it
    await loginAsSuperAdmin(page);
    await openEmailSettings(page);
    const toggle = toggleSwitch(page);
    await expect(toggle).toBeEnabled();
    if (!(await toggle.isChecked())) {
      await flip(page, true);
    }
  });

  test('signup-notifications-switch: on by default, switched off and on, and kept after a reload', async ({ page }) => {
    await loginAsSuperAdmin(page);
    await openEmailSettings(page);

    await expect(page.getByTestId('signup-notifications-toggle')).toContainText('Email me when someone signs up');
    const toggle = toggleSwitch(page);
    await expect(toggle).toBeEnabled();
    await expect(toggle).toBeChecked();

    await flip(page, false);
    await expect(toggle).not.toBeChecked();
    await expect(page.locator('.success-message')).toContainText('Sign-up notifications switched off');

    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(toggleSwitch(page)).toBeEnabled({ timeout: 15000 });
    await expect(toggleSwitch(page)).not.toBeChecked();

    await flip(page, true);
    await expect(toggleSwitch(page)).toBeChecked();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(toggleSwitch(page)).toBeEnabled({ timeout: 15000 });
    await expect(toggleSwitch(page)).toBeChecked();
  });
});
