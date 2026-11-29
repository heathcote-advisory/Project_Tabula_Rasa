import { expect, test } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { secondaryResponse, session as previewSession } from './secondary-fixture';

test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/auth/activity', route => route.fulfill({ status: 204 }));
});

test('customer first connection leaves for consent and returns to a scoped connected account', async ({ page }) => {
  const session = { state: 'ready', actor_id: 'synthetic-owner', organization_id: 'synthetic-org',
    entity: { currency_code: 'USD', id: 'alpha', name: 'Alpha demonstration' }, capabilities: ['bookkeeping:read', 'connections:manage'],
    cache_scope: 'customer-drive-alpha', csrf_token: 'synthetic-csrf', trusted_development: false };
  let connected = false;
  await page.route('**/api/v1/session', route => route.fulfill({ json: session }));
  await page.route('**/api/v1/businesses', route => route.fulfill({ json: { items: [session.entity] } }));
  await page.route('**/api/v1/entities/alpha/connections/google-drive', route => route.fulfill({ json: {
    provider: 'google_drive', status: connected ? 'connected' : 'not_configured', revision: connected ? 1 : 0,
    self_service_available: true, authorized_account: connected ? 'synthetic@example.test' : null,
  } }));
  await page.route('**/api/v1/entities/alpha/connections/google-drive/authorize', route => {
    expect(route.request().method()).toBe('POST');
    expect(route.request().postDataJSON()).toEqual({ revision: 0 });
    expect(route.request().headers()['x-csrf-token']).toBe('synthetic-csrf');
    return route.fulfill({ json: { authorization_url: new URL('/synthetic-consent', page.url()).href } });
  });
  // Synthetic provider navigation only; real hosted Google acceptance is independent.
  await page.route('**/synthetic-consent', route => {
    connected = true;
    return route.fulfill({ contentType: 'text/html', body: '<a href="/data">Return to business</a>' });
  });
  await page.goto('/data');
  await page.getByRole('button', { name: 'Connect Google Drive' }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toContainText('Continue to Google');
  expect((await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze()).violations).toEqual([]);
  await dialog.getByRole('button', { name: 'Connect Google Drive' }).click();
  await page.getByRole('link', { name: 'Return to business' }).click();
  await expect(page.getByText('Google account: synthetic@example.test')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Disconnect Google Drive' })).toBeVisible();
});

test('owner connection confirmation is accessible and usable at desktop and mobile widths', async ({ page }) => {
  const session = { state: 'ready', actor_id: 'synthetic-owner', organization_id: 'synthetic-org',
    entity: { currency_code: 'USD', id: 'alpha', name: 'Alpha demonstration' }, capabilities: ['bookkeeping:read', 'connections:manage'],
    cache_scope: 'connections-alpha', csrf_token: 'synthetic-csrf', trusted_development: false };
  let revision = 1;
  let status = 'pending';
  await page.route('**/api/v1/session', route => route.fulfill({ json: session }));
  await page.route('**/api/v1/businesses', route => route.fulfill({ json: { items: [session.entity] } }));
  await page.route('**/api/v1/entities/alpha/connections/google-drive', async route => {
    if (route.request().method() === 'POST') {
      expect(route.request().postDataJSON()).toEqual({ revision, connect: status !== 'connected' });
      expect(route.request().headers()['x-csrf-token']).toBe('synthetic-csrf');
      status = status === 'connected' ? 'disconnected' : 'connected';
      revision += 1;
    }
    await route.fulfill({ json: { provider: 'google_drive', status, revision } });
  });
  for (const width of [1440, 390]) {
    status = 'pending'; revision = 1;
    await page.setViewportSize({ width, height: width < 760 ? 844 : 1000 });
    await page.goto('/data');
    const panel = page.getByRole('region', { name: 'External connections' });
    await expect(panel.getByText('Ready for owner connection')).toBeVisible();
    await panel.getByRole('button', { name: 'Connect Google Drive' }).click();
    const dialog = page.getByRole('alertdialog', { name: 'Connect Google Drive' });
    await expect(dialog).toBeVisible();
    expect((await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze()).violations).toEqual([]);
    await page.screenshot({ path: test.info().outputPath('connect-' + width + '.png'), fullPage: true });
    await dialog.getByRole('button', { name: 'Connect Google Drive' }).click();
    await expect(panel.getByText('Google Drive is connected for this business.')).toBeVisible();
    await panel.getByRole('button', { name: 'Disconnect Google Drive' }).click();
    await expect(page.getByRole('alertdialog')).toContainText('does not revoke Google consent');
    await page.getByRole('alertdialog').getByRole('button', { name: 'Disconnect Google Drive' }).click();
    await expect(panel.getByText('Google Drive is disconnected for this business.')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  }
});

test('ordinary commercial members have no legacy or connection administration controls', async ({ page }) => {
  await page.route('**/api/v1/session', route => route.fulfill({ json: {
    state: 'ready', actor_id: 'synthetic-reader', organization_id: 'synthetic-org',
    entity: { currency_code: 'USD', id: 'alpha', name: 'Alpha demonstration' }, capabilities: ['bookkeeping:read'],
    cache_scope: 'reader-alpha', csrf_token: 'synthetic-csrf', trusted_development: false,
  } }));
  await page.route('**/api/v1/businesses', route => route.fulfill({ json: { items: [{ currency_code: 'USD', id: 'alpha', name: 'Alpha demonstration' }] } }));
  await page.goto('/data');
  await expect(page.getByRole('heading', { name: 'Data & backup', exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'External connections' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Account settings', exact: true })).toHaveCount(0);
});

test('Data & backup sections align and clear a resolved Drive setup warning', async ({ page }) => {
  const session = { ...previewSession, trusted_development: false, entity: { ...previewSession.entity, role: 'owner' },
    capabilities: [...previewSession.capabilities, 'connections:manage'] };
  let connected = false;
  let releaseStatus!: () => void;
  const firstStatus = new Promise<void>(resolve => { releaseStatus = resolve; });
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path.endsWith('/connections/google-drive')) await firstStatus;
    return route.fulfill({ json: path.endsWith('/session') ? session : path === '/api/v1/businesses' ? { items: [session.entity] }
      : path.endsWith('/connections/google-drive') ? {
        provider: 'google_drive', status: connected ? 'connected' : 'reconnect_required', revision: 1,
        authorization_status: connected ? null : 'failed',
      } : secondaryResponse(url) });
  });
  const sections = ['Financial CSV exports', 'External connections', 'Import Project Tabula Rasa CSV',
    'Import QuickBooks transactions', 'Import QuickBooks mileage', 'Accountant handoff', 'Closure and privacy requests'];
  for (const width of [1440, 820, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/data?drive=failed');
    if (width === 1440) {
      const drive = page.getByRole('region', { name: 'External connections' });
      await expect(drive.getByRole('status')).toContainText('Loading');
      await expect(drive.getByRole('alert')).toHaveCount(0);
      releaseStatus();
    }
    const [first, ...others] = await Promise.all(sections.map(name => page.getByRole('region', { name, exact: true }).boundingBox()));
    expect(first).not.toBeNull();
    for (const section of others) {
      expect(section).not.toBeNull();
      expect(section!.x).toBeCloseTo(first!.x, 0);
      expect(section!.width).toBeCloseTo(first!.width, 0);
    }
    await expect(page.getByRole('alert').filter({ hasText: 'Google Drive setup failed' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  }
  connected = true;
  await page.reload();
  await expect(page.getByRole('button', { name: 'Disconnect Google Drive' })).toBeVisible();
  await expect(page.getByRole('alert').filter({ hasText: 'Google Drive setup failed' })).toHaveCount(0);
});
