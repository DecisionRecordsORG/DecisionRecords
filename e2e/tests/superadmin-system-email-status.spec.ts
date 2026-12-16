import { test, expect, Page } from '@playwright/test';
import { loginAsSuperAdmin } from '../fixtures/auth';

// E2E tests use port 5002 to avoid conflicts with development backend on 5001
const API_URL = 'http://localhost:5002';

/**
 * The super admin's email settings page says when system mail (verification,
 * set-up and recovery links, contact messages) is not being sent: no system
 * settings on an installation with two or more organisations.
 *
 * Whether this test installation has system settings depends on other tests,
 * so the page is shown both answers of /api/admin/email/system/status; the
 * real endpoint is checked for its shape.
 */

async function openEmailSettings(page: Page): Promise<void> {
  await page.goto('/superadmin/email', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('h1')).toContainText('Email Configuration', { timeout: 15000 });
}

function answerStatus(page: Page, body: object) {
  return page.route('**/api/admin/email/system/status', route =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) }));
}

test.describe('Super admin: system email status', () => {
  test('system-mail-not-sent: the page says system mail is not being sent without system settings', async ({ page }) => {
    await loginAsSuperAdmin(page);
    await answerStatus(page, { system_mail_sent: false, source: null, organisation_count: 3 });
    await openEmailSettings(page);

    const notice = page.getByTestId('system-mail-not-sent');
    await expect(notice).toBeVisible();
    await expect(notice).toContainText('System email is not being sent');
    await expect(notice).toContainText('Verification, set-up and recovery links and contact');
  });

  test('system-mail-sent: no notice when system mail goes out', async ({ page }) => {
    await loginAsSuperAdmin(page);
    await answerStatus(page, { system_mail_sent: true, source: 'system', organisation_count: 3 });
    await openEmailSettings(page);

    await expect(page.getByTestId('signup-notifications-toggle')).toBeVisible({ timeout: 15000 });
    await expect(page.getByTestId('system-mail-not-sent')).toHaveCount(0);
  });

  test('system-mail-status-endpoint: the real endpoint answers for the super admin only', async ({ page, request }) => {
    const anonymous = await request.get(`${API_URL}/api/admin/email/system/status`);
    expect([401, 403]).toContain(anonymous.status());

    await loginAsSuperAdmin(page);
    const response = await page.request.get('/api/admin/email/system/status');
    expect(response.status()).toBe(200);
    const body = await response.json();
    expect(typeof body.system_mail_sent).toBe('boolean');
    expect(typeof body.organisation_count).toBe('number');
    expect([null, 'system', 'organisation']).toContain(body.source);
  });
});
