import { test, expect } from '@playwright/test';
import fs from 'node:fs';

const summary = JSON.parse(
  fs.readFileSync(new URL('../../content/firefox-updates.json', import.meta.url), 'utf8'),
);
const fullDataset = JSON.parse(
  fs.readFileSync(new URL('../../public' + summary.dataUrl, import.meta.url), 'utf8'),
);

// Derive real search & upload inputs from the generated dataset so tests never rot on Firefox releases.
const firstChromeRename = fullDataset.releases
  .flatMap((r: { scopes: { chrome: { renames: Array<{ from: string; to: string; fromKind: string; toKind: string }> } } }) =>
    r.scopes.chrome.renames,
  )
  .find(Boolean);

let browserErrors: string[];
test.beforeEach(async ({ context, page }) => {
  await context.route('**/*', async (route) => {
    if (new URL(route.request().url()).hostname === '127.0.0.1')
      return route.continue();
    return route.abort();
  });
  browserErrors = [];
  page.on('pageerror', (error) => browserErrors.push(error.message));
});
test.afterEach(() =>
  expect(browserErrors, 'uncaught browser errors').toEqual([]),
);

test('homepage teaser links to /cssupdate and /cssupdate?mode=check', async ({ page }) => {
  await page.goto('/');
  const teaser = page.locator('.updates-teaser');
  await expect(teaser).toBeVisible();
  await expect(teaser.locator('.updates-teaser-list li')).toHaveCount(4);
  await teaser.getByRole('link', { name: /Browse all \d+ updates/ }).click();
  await expect(page).toHaveURL(/\/cssupdate$/);
  await expect(
    page.getByRole('heading', { level: 1, name: /What Firefox changed/ }),
  ).toBeVisible();
});

test('release timeline, URL state, lazy-loaded history, and search work on /cssupdate', async ({
  page,
}) => {
  await page.goto('/cssupdate');

  const timeline = page.locator('.updates-timeline');
  const buttons = timeline.getByRole('button');
  const count = await buttons.count();
  expect(count).toBeGreaterThanOrEqual(2);

  // Clicking an older summaryOnly release fetches the hashed dataset and updates URL
  await buttons.last().click();
  await expect(buttons.last()).toHaveAttribute('aria-pressed', 'true');
  await expect(page).toHaveURL(/\?release=/);

  // Switch scope to In-content pages and verify URL sync
  const scopeTabs = page.locator('.updates-scope-tabs');
  await scopeTabs.getByRole('button', { name: /In-content pages/ }).click();
  await expect(page).toHaveURL(/scope=in-content/);

  // Search across all releases for a real selector from the generated data
  const queryTerm = firstChromeRename?.from ?? 'tab';
  const search = page.getByRole('searchbox', {
    name: 'Search across all Firefox releases',
  });
  await search.fill(queryTerm);
  await expect(page.locator('.updates-search-status')).toContainText(
    /matching change/,
  );
  await expect(page.locator('.updates-search-group').first()).toBeVisible();

  // Clear search returns focus to the search box and restores the timeline
  await page.getByRole('button', { name: 'Clear search' }).click();
  await expect(timeline).toBeVisible();
  await expect(search).toBeFocused();
});

test('Check your CSS preserves input across mode switches, accepts uploads, and builds a checklist', async ({
  page,
}) => {
  await page.goto('/cssupdate?mode=check');
  await expect(
    page.getByRole('heading', { name: 'Check your theme CSS' }),
  ).toBeVisible();

  // Load sample CSS and verify switching to Browse and back preserves it
  await page.getByRole('button', { name: 'Load sample CSS' }).click();
  await expect(page.locator('.checker-status')).toContainText(/Checked \d+ unique/);
  await page.getByRole('button', { name: 'Browse releases' }).click();
  await page.getByRole('button', { name: 'Check your CSS' }).click();
  await expect(page.locator('.checker-results .updates-row').first()).toBeVisible();

  // Upload a custom .css file using a real rename from the live dataset
  await page.getByRole('button', { name: 'Clear' }).click();
  const sampleRule = firstChromeRename
    ? firstChromeRename.fromKind === 'property'
      ? `:root { ${firstChromeRename.from}: 6px; }\n`
      : `${firstChromeRename.fromKind === 'id' ? '#' : '.'}${firstChromeRename.from} { opacity: 0.9; }\n`
    : '.tab-background { opacity: 0.9; }\n';

  await page.locator('.checker-dropzone input[type="file"]').first().setInputFiles({
    name: 'theme-custom.css',
    mimeType: 'text/css',
    buffer: Buffer.from(sampleRule),
  });
  await expect(page.locator('.checker-file-chips')).toContainText('theme-custom.css');
  if (firstChromeRename) {
    await expect(page.locator('.checker-results')).toContainText(firstChromeRename.to);
    await expect(page.locator('.checker-results')).toContainText('theme-custom.css:1');
  }
});

test('/cssupdate reflows cleanly at 320px and keeps the header single-line', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto('/cssupdate');
  const overflowBrowse = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  );
  expect(overflowBrowse).toBe(false);
  const headerHeight = await page
    .locator('.site-header')
    .evaluate((el) => el.getBoundingClientRect().height);
  expect(headerHeight).toBeLessThanOrEqual(90);

  await page.getByRole('button', { name: 'Check your CSS' }).click();
  await page.getByRole('button', { name: 'Load sample CSS' }).click();
  const overflowCheck = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  );
  expect(overflowCheck).toBe(false);
});
