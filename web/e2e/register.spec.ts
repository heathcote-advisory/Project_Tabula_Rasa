import { expect, test, type Page } from '@playwright/test';
import { coreResponse, ordinary, session } from './core-fixture';

async function register(page: Page) {
  const beta = { ...session.entity, id: 'beta', name: 'Beta demonstration' };
  const state = { lists: 0, accounts: 0, reads: 0, writes: 0, failed: false, memo: 'Original', date: ordinary.txn_date,
    wait: Promise.resolve() };
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/businesses')) return route.fulfill({ json: { items: [session.entity, beta] } });
    if (path.endsWith('/session/entity')) return route.fulfill({ json: { ...session, entity: beta, cache_scope: 'beta' } });
    if (path.endsWith('/accounts')) state.accounts++;
    if (path.endsWith('/categories')) return route.fulfill({ json: { items: [{ id: 'office', name: 'Office', kind: 'Expense' }] } });
    if (path.endsWith('/transactions/ordinary')) {
      if (request.method() === 'PATCH') {
        state.writes++;
        state.memo = request.postDataJSON().changes.description;
        state.date = request.postDataJSON().changes.txn_date;
      } else state.reads++;
      return route.fulfill({ json: { id: 'ordinary', txn_date: state.date, description: state.memo, kind: 'Expense',
        account_id: 'account', category_id: 'office', payee_id: '', to_account_id: '', tag_ids: [], amount: '19.25',
        reference: '', baseline: String(state.writes), source_type: '', recurring_schedule_id: '' } });
    }
    if (path.endsWith('/ledger')) {
      state.lists++;
      const description = path.includes('/beta/') ? 'Beta only' : state.memo;
      if (!path.includes('/beta/')) await state.wait;
      if (state.failed) return route.fulfill({ status: 500, json: { error: { code: 'unexpected' } } });
      return route.fulfill({ json: { items: [{ ...ordinary, description, txn_date: state.date }] } });
    }
    return route.fulfill({ json: coreResponse(url) });
  });
  await page.goto('/transactions');
  await expect(page.getByRole('button', { name: /Edit .*Original/ })).toBeVisible();
  // StrictMode can cancel an initial mount. Count requests from the settled view.
  await expect(page.getByRole('button', { name: 'Refresh register' })).toBeEnabled();
  state.lists = state.accounts = 0;
  return state;
}

test('consecutive fresh details, preserved draft and filter membership without save reloads', async ({ page }) => {
  const state = await register(page);
  await page.locator('#search').fill('orig');
  await page.locator('#sort-field').selectOption('Amount');
  for (const memo of ['Original one', 'Original two']) {
    await page.getByRole('button', { name: /Edit .*Original/ }).click();
    const field = page.getByLabel('Description / memo');
    await field.fill(memo);
    if (!state.writes) {
      await page.getByRole('button', { name: 'Refresh register' }).click();
      await expect(page.getByRole('button', { name: 'Refresh register' })).toBeEnabled();
      await expect(field).toHaveValue(memo);
    }
    await page.getByRole('button', { name: 'Save changes' }).click();
    await expect(page.getByText('Changes saved.')).toBeVisible();
    await page.getByRole('button', { name: 'Back to records' }).click();
    await expect(page.getByRole('button', { name: new RegExp('Edit .*' + memo) })).toBeVisible();
    await expect(page.locator('#search')).toHaveValue('orig');
    await expect(page.locator('#sort-field')).toHaveValue('Amount');
  }
  expect(state).toMatchObject({ reads: 2, writes: 2, lists: 1, accounts: 1 });
  await page.getByLabel('From', { exact: true }).fill('2026-10-01');
  await expect.poll(() => state.lists).toBe(2);
  await page.getByRole('button', { name: /Edit .*Original/ }).click();
  await page.getByLabel('Date', { exact: true }).fill('2026-09-01');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByText('Changes saved.')).toBeVisible();
  await page.getByRole('button', { name: 'Back to records' }).click();
  await expect(page.getByText('No matching entries')).toBeVisible();
  expect(state.lists).toBe(2);
});

test('stale navigation, failed refresh, retry and switching while an old response is pending', async ({ page }) => {
  await page.clock.install();
  const state = await register(page);
  await page.getByRole('link', { name: 'Add transaction' }).click();
  await expect(page).toHaveURL(/transactions\/new$/);
  await page.clock.fastForward(60000);
  state.failed = true;
  await page.goBack();
  await expect(page.getByText(/Refresh failed/)).toBeVisible();
  await expect(page.getByRole('button', { name: /Edit .*Original/ })).toBeVisible();
  expect(state.lists).toBeGreaterThan(0);
  state.lists = 0;
  state.failed = false;
  state.memo = 'Other user';
  await page.getByRole('button', { name: 'Retry refresh' }).click();
  await expect(page.getByRole('button', { name: /Edit .*Other user/ })).toBeVisible();
  await expect(page.getByText(/Last updated/)).toBeVisible();
  let release!: () => void;
  state.wait = new Promise(resolve => { release = resolve; });
  await page.getByRole('button', { name: 'Refresh register' }).click();
  await expect.poll(() => state.lists).toBe(2);
  await expect(page.getByRole('button', { name: /Edit .*Other user/ })).toBeVisible();
  await page.locator('#business-selector').selectOption('beta');
  await page.getByRole('button', { name: 'Discard draft and switch' }).click();
  await expect(page.getByRole('button', { name: /Edit .*Beta only/ })).toBeVisible();
  release();
  await expect(page.getByText('Other user')).toHaveCount(0);
  expect(state.lists).toBeGreaterThan(2);
});

test('a late register response cannot replace a confirmed edit', async ({ page }) => {
  const state = await register(page);
  await page.getByRole('button', { name: /Edit .*Original/ }).click();
  await page.getByLabel('Description / memo').fill('New memo');
  let release!: () => void;
  state.wait = new Promise(resolve => { release = resolve; });
  await page.getByRole('button', { name: 'Refresh register' }).click();
  await expect.poll(() => state.lists).toBe(1);
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByText('Changes saved.')).toBeVisible();
  release();
  await page.getByRole('button', { name: 'Back to records' }).click();
  await expect(page.getByRole('button', { name: /Edit .*New memo/ })).toBeVisible();
  expect(state.lists).toBe(1);
});
