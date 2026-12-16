import { test, expect, APIRequestContext, Page } from '@playwright/test';
import { loginAsUser } from '../fixtures/auth';

// E2E tests use port 5002 to avoid conflicts with development backend on 5001
const API_URL = 'http://localhost:5002';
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
