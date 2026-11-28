/*
 * Report Center browser checks. All business API calls use a local mock,
 * with external traffic blocked; no production site or account is contacted.
 * Run: node tools/test_reports_ui.cjs
 */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const ROOT = path.resolve(__dirname, '..');
let playwright;
try { playwright = require('playwright'); }
catch {
  const bundled = process.env.VISIONCORE_NODE_MODULES || path.join(process.env.USERPROFILE || '', '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'node', 'node_modules');
  playwright = require(path.join(bundled, 'playwright'));
}

const now = '2026-10-14T08:20:00Z';
const tenants = [{ id: 1, name: 'QA 客戶 A', code: 'qa-a', status: 'active' }, { id: 2, name: 'QA 客戶 B', code: 'qa-b', status: 'active' }];
const devices = [
  { id: 11, tenant_id: 1, name: 'QA 裝置 A1', tenant_name: tenants[0].name, status: 'online', last_keepalive_at: now },
  { id: 12, tenant_id: 1, name: 'QA 裝置 A2', tenant_name: tenants[0].name, status: 'online', last_keepalive_at: now },
  { id: 21, tenant_id: 2, name: 'QA 裝置 B1', tenant_name: tenants[1].name, status: 'online', last_keepalive_at: now }
];
const cameras = [
  { id: 111, tenant_id: 1, ai_server_id: 11, source_vid: '01', display_name: 'QA 點位 01', name: 'QA 點位 01', server_name: devices[0].name },
  { id: 112, tenant_id: 1, ai_server_id: 12, source_vid: '02', display_name: 'QA 點位 02', name: 'QA 點位 02', server_name: devices[1].name },
  { id: 211, tenant_id: 2, ai_server_id: 21, source_vid: '03', display_name: 'QA 點位 03', name: 'QA 點位 03', server_name: devices[2].name }
];
const eventTypes = ['QA 事件類型', '<img src=x onerror="window.__reportXss=1">'];
const fixture = {
  user: { id: 1, username: 'qa_admin', display_name: 'QA Administrator', role: 'super_admin', can_view_live: false, must_change_password: false },
  requests: [], jobs: [], error: null, previewDelay: 0, historyDelay: 0,
  previewOverride: null, autoReady: false, optionsDelay: new Map()
};
const errors = [];
const checks = [];

function options(tenantId) {
  const scopedTenants = fixture.user.role === 'super_admin' ? tenants : tenants.filter(t => t.id === fixture.user.tenant_id);
  tenantId = tenantId || fixture.user.tenant_id || 1;
  return { tenant_id: tenantId, can_pick_tenant: fixture.user.role === 'super_admin', tenants: scopedTenants,
    tenant: tenants.find(t => t.id === tenantId), devices: devices.filter(d => d.tenant_id === tenantId),
    cameras: cameras.filter(c => c.tenant_id === tenantId), event_types: eventTypes,
    defaults: { tenant_id: tenantId, start_date: '2026-10-08', end_date: '2026-10-14', time_basis: 'recorded', include_images: true },
    limits: { max_events: 5000, max_images: 1000, max_days: 366, max_active_per_user: 3 } };
}
function preview(filters) {
  return { filters, tenant: tenants.find(t => t.id === filters.tenant_id), scope_label: 'QA 裝置 A1 / QA 點位 01',
    summary: { total: 3, confirmed: 1, false_alarm: 1, pending: 1, previous_total: 0, change_percent: null },
    types: [{ name: 'QA 事件類型', total: 4, confirmed: 2, false_alarm: 1, pending: 1 }],
    days: [{ date: filters.start_date, count: 3 }, { date: filters.end_date, count: 0 }],
    points: [{ device: 'QA 裝置 A1', point: 'QA 點位 01', count: 3, pending: 1 }],
    events: [{ id: 101, time: '2026-10-14T16:20:00', device: 'QA 裝置 A1', point: 'QA 點位 01',
      types: ['QA 事件類型'], types_en: ['QA event type'], review: 'pending', description: 'QA 描述 <img src=x onerror="window.__reportXss=1">', description_en: 'A person approaches the gate.', has_snapshot: true }],
    total_events: 3 };
}
function job(filters, status = 'queued') {
  const id = 'qa-report-' + (fixture.jobs.length + 1);
  return { id, tenant_id: filters.tenant_id, tenant_name: tenants.find(t => t.id === filters.tenant_id).name, status,
    filters: structuredClone(filters), start_date: filters.start_date, end_date: filters.end_date,
    created_at: now, finished_at: status === 'ready' ? now : null, phase: status,
    progress_completed: status === 'ready' ? 3 : 0, progress_total: 3, completed_rows: status === 'ready' ? 3 : 0,
    progress: { phase: status, completed: status === 'ready' ? 3 : 0, total: 3 },
    total_events: 3, event_count: 3, filename: 'QA_report.xlsx',
    download_url: status === 'ready' ? '/api/v1/reports/' + id + '/download' : null,
    error: null, last_error: null };
}
function json(res, status, body) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(body));
}
async function bodyOf(req) {
  let text = '';
  for await (const chunk of req) text += chunk;
  return text ? JSON.parse(text) : null;
}
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://localhost');
    const endpoint = url.pathname;
    if (!endpoint.startsWith('/api/')) {
      const file = endpoint === '/' ? 'index.html' : endpoint.startsWith('/static/') ? endpoint.slice(8) : endpoint.slice(1);
      const full = path.resolve(ROOT, 'static', file);
      if (!full.startsWith(path.join(ROOT, 'static') + path.sep) || !fs.existsSync(full)) { res.writeHead(404); return res.end('Missing local resource'); }
      res.writeHead(200, { 'Content-Type': file.endsWith('.js') ? 'text/javascript; charset=utf-8' : 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
      return res.end(fs.readFileSync(full));
    }
    const body = await bodyOf(req);
    fixture.requests.push({ method: req.method, path: endpoint, query: url.search, body });
    if (fixture.error && fixture.error.path === endpoint) return json(res, fixture.error.status || 400, { detail: fixture.error.detail });
    if (endpoint === '/api/v1/me') return json(res, 200, fixture.user);
    if (endpoint === '/api/v1/auth/login') return json(res, 200, { user: fixture.user });
    if (endpoint === '/api/v1/auth/logout') return json(res, 200, { ok: true });
    if (endpoint === '/api/v1/dashboard/summary') return json(res, 200, { events_24h: 0, pending: 0, high_severity_24h: 0, incomplete: 0, queue_depth: 0, devices: { online: 1, offline: 0, unknown: 0 }, hourly: [], types_24h: [] });
    if (endpoint === '/api/v1/devices') return json(res, 200, { devices: devices.filter(d => fixture.user.role === 'super_admin' || d.tenant_id === fixture.user.tenant_id) });
    if (endpoint === '/api/v1/events') return json(res, 200, { events: [], total: 0 });
    if (endpoint === '/api/v1/cameras') return json(res, 200, { cameras });
    if (endpoint === '/api/v1/events/english') return json(res, 200, { events: [] });
    if (endpoint === '/api/v1/reports/options') {
      const tenantId = Number(url.searchParams.get('tenant_id')) || fixture.user.tenant_id || 1;
      const delay = fixture.optionsDelay.get(tenantId) || 0;
      if (delay) await new Promise(resolve => setTimeout(resolve, delay));
      return json(res, 200, options(tenantId));
    }
    if (endpoint === '/api/v1/reports/preview') {
      const response = fixture.previewOverride || preview(body);
      if (fixture.previewDelay) await new Promise(resolve => setTimeout(resolve, fixture.previewDelay));
      return json(res, 200, response);
    }
    if (endpoint === '/api/v1/reports' || endpoint === '/api/v1/reports/') {
      if (req.method === 'POST') {
        const created = job(body);
        fixture.jobs.unshift(created);
        return json(res, 200, created);
      }
      const tenantId = Number(url.searchParams.get('tenant_id')) || fixture.user.tenant_id || 1;
      const response = { jobs: fixture.jobs.filter(item => item.tenant_id === tenantId).map(item => structuredClone(item)) };
      if (fixture.historyDelay) await new Promise(resolve => setTimeout(resolve, fixture.historyDelay));
      return json(res, 200, response);
    }
    if (/^\/api\/v1\/reports\/qa-report-\d+\/download$/.test(endpoint)) {
      const id = endpoint.split('/')[4];
      const found = fixture.jobs.find(item => item.id === id);
      if (!found || found.status !== 'ready') return json(res, 409, { detail: '報表尚未完成' });
      res.writeHead(200, { 'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'Content-Disposition': 'attachment; filename="QA_report.xlsx"' });
      return res.end('local mock workbook download; workbook contents are independently verified in Python');
    }
    if (/^\/api\/v1\/reports\/qa-report-\d+$/.test(endpoint)) {
      const found = fixture.jobs.find(item => item.id === endpoint.split('/')[4]);
      if (!found) return json(res, 404, { detail: '報表不存在' });
      if (fixture.autoReady) Object.assign(found, { status: 'ready', phase: 'ready', progress_completed: 3, completed_rows: 3, download_url: '/api/v1/reports/' + found.id + '/download' });
      return json(res, 200, found);
    }
    return json(res, 200, { ok: true });
  } catch (error) { return json(res, 500, { detail: String(error) }); }
});

let browser, context, base, navigationCount = 0;
async function check(name, fn) {
  await fn();
  checks.push(name);
  console.log('PASS ' + name);
}
async function language(page, lang) {
  await page.evaluate(lang => window.VisionI18n.setLanguage(lang), lang);
  await page.waitForFunction(lang => document.documentElement.lang === lang, lang);
}
async function openReports(page) {
  // A unique query forces a fresh document instead of a same-fragment
  // navigation, so the mocked signed-in user really changes between cases.
  await page.goto(base + '/?qa=' + (++navigationCount) + '#reports');
  await page.locator('#shell.on').waitFor();
  await page.locator('#p-reports.on').waitFor();
  await page.locator('#rpPreviewBtn').waitFor();
  await page.waitForFunction(() => !document.querySelector('#rpPreviewBtn').disabled);
}
async function customDates(page, start = '2026-10-01', end = '2026-10-14') {
  await page.locator('#rpPreset').selectOption('custom');
  await page.locator('#rpStart').fill(start);
  await page.locator('#rpEnd').fill(end);
}
async function visibleEnglish(page) {
  const business = [...tenants.map(x => x.name), ...devices.map(x => x.name), ...cameras.map(x => x.name), ...eventTypes,
    'QA 裝置 A1 / QA 點位 01', 'QA 描述 <img src=x onerror="window.__reportXss=1">'];
  const strings = await page.locator('#p-reports').evaluate(element => {
    const found = [];
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (node.parentElement?.getClientRects().length && node.nodeValue.trim()) found.push(node.nodeValue.trim());
    }
    for (const select of element.querySelectorAll('select')) if (select.getClientRects().length) found.push(...[...select.options].map(o => o.textContent.trim()));
    return found;
  });
  const leftovers = strings.filter(text => {
    for (const raw of business.sort((a, b) => b.length - a.length)) text = text.split(raw).join('');
    return /[\u3400-\u9fff]/.test(text);
  });
  assert.deepEqual(leftovers, [], 'Untranslated Report Center controls: ' + leftovers.join(' | '));
}
async function screenshot(page, name) {
  const dir = process.env.VISIONCORE_REPORT_SCREENSHOTS;
  if (!dir) return;
  fs.mkdirSync(dir, { recursive: true });
  await page.screenshot({ path: path.join(dir, name + '.png'), fullPage: true });
}

async function run() {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  base = 'http://127.0.0.1:' + server.address().port;
  const executablePath = process.env.VISIONCORE_BROWSER || ['C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', playwright.chromium.executablePath()].find(candidate => fs.existsSync(candidate));
  assert.ok(executablePath, 'Set VISIONCORE_BROWSER to an installed Chromium executable');
  browser = await playwright.chromium.launch({ executablePath, headless: true });
  context = await browser.newContext({ viewport: { width: 1440, height: 1100 }, locale: 'en-US', timezoneId: 'America/Los_Angeles', acceptDownloads: true });
  await context.route('**/*', async route => {
    if (new URL(route.request().url()).origin !== base) { errors.push('Unexpected external request: ' + route.request().url()); return route.abort(); }
    return route.continue();
  });
  await context.addInitScript(() => {
    window.EventSource = class LocalEventSource {
      constructor() { window.__qaES = this; setTimeout(() => this.onopen?.(), 0); }
      close() {}
    };
  });
  const page = await context.newPage();
  page.on('pageerror', error => errors.push(error.message));
  await openReports(page);

  // Test cases below exercise the same UI and API contract as production.
  await check('Report Center navigation, scoped options and Hong Kong date defaults', async () => {
    assert.equal(await page.locator('a.nav[data-p="reports"]').count(), 1);
    assert.equal(await page.locator('#rpStart').inputValue(), '2026-10-08');
    assert.equal(await page.locator('#rpEnd').inputValue(), '2026-10-14');
    assert.equal(await page.locator('#rpBasis').inputValue(), 'recorded');
    assert.equal(await page.locator('#rpImages').isChecked(), true);
    assert.equal(await page.locator('#rpTenant').inputValue(), '1');
    assert.equal(await page.locator('#rpDevice option[value="21"]').count(), 0);
    await screenshot(page, 'reports-default-zh');
  });
  await check('Report Center English labels translate without changing filter values', async () => {
    await customDates(page);
    await page.locator('#rpReview').selectOption('pending');
    await page.locator('#rpImages').uncheck();
    await language(page, 'en');
    await visibleEnglish(page);
    assert.equal(await page.locator('#rpStart').inputValue(), '2026-10-01');
    assert.equal(await page.locator('#rpReview').inputValue(), 'pending');
    assert.equal(await page.locator('#rpImages').isChecked(), false);
    await language(page, 'zh-HK');
    assert.equal(await page.locator('#rpEnd').inputValue(), '2026-10-14');
  });
  await check('Device selection narrows point options and clears incompatible point', async () => {
    await page.locator('#rpCamera').selectOption('112');
    await page.locator('#rpDevice').selectOption('11');
    assert.equal(await page.locator('#rpCamera option[value="111"]').count(), 1);
    assert.equal(await page.locator('#rpCamera option[value="112"]').count(), 0);
    assert.equal(await page.locator('#rpCamera').inputValue(), '');
    await page.locator('#rpCamera').selectOption('111');
  });
  await check('Preview sends chosen filters and displays reference summary sections safely', async () => {
    await page.locator('#rpReview').selectOption('all');
    await page.locator('#rpImages').check();
    await page.locator('#rpPreviewBtn').click();
    await page.locator('#rpKpis').filter({ hasText: '3' }).waitFor();
    const request = fixture.requests.filter(r => r.path === '/api/v1/reports/preview').at(-1);
    assert.deepEqual(request.body, { tenant_id: 1, start_date: '2026-10-01', end_date: '2026-10-14', time_basis: 'recorded', ai_server_id: 11, camera_id: 111, event_type: null, review_status: 'all', include_images: true, language: 'zh-Hant' });
    assert.match(await page.locator('#rpTypes').innerText(), /QA 事件類型/);
    assert.match(await page.locator('#rpPoints').innerText(), /QA 點位 01/);
    assert.match(await page.locator('#rpEvents').innerText(), /QA 描述 <img/);
    assert.equal(await page.locator('#rpEvents img').count(), 0);
    assert.equal(await page.evaluate(() => window.__reportXss), undefined);
    assert.match(await page.locator('#rpComparison').innerText(), /0/);
    assert.doesNotMatch(await page.locator('#rpComparison').innerText(), /Infinity|NaN|\+?\d+%/);
    await screenshot(page, 'reports-preview-zh');
  });
  await check('Preview and dynamically generated sections translate to English', async () => {
    await language(page, 'en');
    await visibleEnglish(page);
    await screenshot(page, 'reports-preview-en');
  });
  await check('Unrelated event updates preserve report form and preview DOM', async () => {
    await page.evaluate(() => { window.__qaReportForm = document.querySelector('#rpForm'); window.__qaPreview = document.querySelector('#rpPreview'); window.__qaES.onmessage({ data: JSON.stringify({ type: 'event.updated', data: { event_id: 999 } }) }); });
    await page.waitForTimeout(1000);
    assert.equal(await page.evaluate(() => window.__qaReportForm === document.querySelector('#rpForm') && window.__qaPreview === document.querySelector('#rpPreview')), true);
    assert.equal(await page.locator('#rpStart').inputValue(), '2026-10-01');
    assert.equal(await page.locator('#rpDevice').inputValue(), '11');
  });
  await check('Generation is queued once and ready jobs offer a real download', async () => {
    await page.locator('#rpExportBtn').click();
    await page.waitForFunction(() => document.querySelector('#rpHistory')?.textContent.length > 10);
    assert.equal(fixture.requests.filter(r => r.method === 'POST' && r.path === '/api/v1/reports').length, 1);
    assert.equal(fixture.jobs[0].filters.language, 'en');
    assert.equal(await page.locator('#rpHistory a[href$="/download"]').count(), 0);
    fixture.jobs[0].status = 'ready'; fixture.jobs[0].phase = 'ready'; fixture.jobs[0].download_url = '/api/v1/reports/' + fixture.jobs[0].id + '/download';
    await page.evaluate(() => loadReportHistory());
    const link = page.locator('#rpHistory a[href$="/download"]').first();
    await link.waitFor();
    const downloadPromise = page.waitForEvent('download');
    await link.click();
    const download = await downloadPromise;
    assert.equal(download.suggestedFilename().endsWith('.xlsx'), true);
    assert.equal(await download.failure(), null);
  });
  await check('Language switch preserves old file and generates a separate matching version', async () => {
    const old = structuredClone(fixture.jobs[0]);
    await language(page, 'zh-HK');
    assert.equal(await page.locator('#rpHistory a[href$="/download"]').count(), 0);
    const button=page.locator('#rpHistory button[data-report-id]').first();
    assert.equal(await button.innerText(), '產生中文版');
    await customDates(page, '2026-10-05', '2026-10-06');
    await button.click();
    await page.waitForFunction(() => !REPORT.creating);
    const created=fixture.requests.filter(r=>r.method==='POST' && r.path==='/api/v1/reports').at(-1).body;
    assert.equal(created.language, 'zh-Hant');
    assert.equal(created.start_date, old.filters.start_date);
    assert.equal(created.end_date, old.filters.end_date);
    assert.deepEqual(fixture.jobs.find(x=>x.id===old.id), old);
    // A pre-upgrade job has no language property and is always Chinese.
    fixture.jobs = [old];delete fixture.jobs[0].filters.language;
    await language(page, 'en');
    await page.evaluate(() => loadReportHistory());
    assert.equal(await page.locator('#rpHistory a[href$="/download"]').count(), 0);
    assert.equal(await page.locator('#rpHistory button[data-report-id]').innerText(), 'Generate English version');
    await page.locator('#rpHistory button[data-report-id]').click();
    await page.waitForFunction(() => !REPORT.creating);
    assert.equal(fixture.jobs[0].filters.language, 'en');
    await customDates(page);
  });
  await check('Date presets use Hong Kong calendar days when browser timezone differs', async () => {
    await page.clock.setFixedTime(new Date('2026-10-14T16:30:00Z'));
    for (const [preset, start, end] of [
      ['today', '2026-10-15', '2026-10-15'], ['yesterday', '2026-10-14', '2026-10-14'],
      ['last7', '2026-10-09', '2026-10-15'], ['month', '2026-10-01', '2026-10-15']
    ]) {
      await page.locator('#rpPreset').selectOption(preset);
      assert.equal(await page.locator('#rpStart').inputValue(), start);
      assert.equal(await page.locator('#rpEnd').inputValue(), end);
    }
    await customDates(page);
  });
  await check('Invalid date ranges are explained in English before any preview request', async () => {
    const before = fixture.requests.filter(r => r.path === '/api/v1/reports/preview').length;
    await customDates(page, '2026-10-14', '2026-10-01');
    await page.locator('#rpPreviewBtn').click();
    assert.match(await page.locator('#rpError').innerText(), /1.*366/);
    assert.equal(/[\u3400-\u9fff]/.test(await page.locator('#rpError').innerText()), false);
    await customDates(page, '2024-01-01', '2026-10-14');
    await page.locator('#rpPreviewBtn').click();
    assert.match(await page.locator('#rpError').innerText(), /1.*366/);
    assert.equal(fixture.requests.filter(r => r.path === '/api/v1/reports/preview').length, before);
    await customDates(page);
  });
  await check('Changing filters discards a delayed preview and only the current preview appears', async () => {
    fixture.previewDelay = 500;
    await page.locator('#rpPreviewBtn').click();
    await page.locator('#rpEnd').fill('2026-10-13');
    await page.locator('#rpEnd').dispatchEvent('change');
    await page.waitForTimeout(650);
    assert.equal(await page.locator('#rpPreview').isVisible(), false);
    assert.equal(await page.evaluate(() => REPORT.preview), null);
    fixture.previewDelay = 0;
    await page.locator('#rpPreviewBtn').click();
    await page.locator('#rpPreview').waitFor({ state: 'visible' });
    assert.match(await page.locator('#rpPreviewPeriod').innerText(), /2026-10-13/);
  });
  await check('Empty preview keeps zero daily values and does not invent event rows', async () => {
    const filters = await page.evaluate(() => reportFilters());
    fixture.previewOverride = { ...preview(filters), summary: { total: 0, confirmed: 0, false_alarm: 0, pending: 0, previous_total: 0, change_percent: null },
      types: [], points: [], events: [], total_events: 0, days: [{ date: filters.start_date, count: 0 }, { date: filters.end_date, count: 0 }] };
    await page.locator('#rpPreviewBtn').click();
    await page.waitForFunction(() => REPORT.preview?.total_events === 0);
    assert.deepEqual(await page.locator('#rpKpis .n').allTextContents(), ['0', '0', '0', '0']);
    assert.equal(await page.locator('#rpEvents tbody tr').count(), 0);
    assert.match(await page.locator('#rpEvents').innerText(), /No events/i);
    assert.equal(await page.locator('#rpDays tbody tr').count(), 2);
    assert.equal(await page.locator('#rpTrend circle').count(), 2);
    await visibleEnglish(page);
    fixture.previewOverride = null;
  });
  await check('API event/image limits stay visible, translated, and preserve input filters', async () => {
    for (const detail of ['符合條件的事件超過 5000 筆，請縮短日期或增加篩選條件', '附圖事件超過 1000 筆，請縮短範圍或取消附圖']) {
      fixture.error = { path: '/api/v1/reports/preview', detail };
      await page.locator('#rpPreviewBtn').click();
      await page.waitForFunction(() => document.querySelector('#rpError')?.textContent.length > 0);
      assert.equal(/[\u3400-\u9fff]/.test(await page.locator('#rpError').innerText()), false);
      assert.match(await page.locator('#rpError').innerText(), /5000|1000/);
      assert.equal(await page.locator('#rpStart').inputValue(), '2026-10-01');
      assert.equal(await page.locator('#rpImages').isChecked(), true);
    }
    fixture.error = null;
  });
  await check('Rapid tenant changes discard stale options and preserve date filters', async () => {
    fixture.optionsDelay.set(2, 450);
    await page.locator('#rpTenant').selectOption('2');
    await page.locator('#rpTenant').selectOption('1');
    await page.waitForFunction(() => !REPORT.loading && REPORT.options?.defaults?.tenant_id === 1);
    await page.waitForTimeout(550);
    assert.equal(await page.locator('#rpTenant').inputValue(), '1');
    assert.equal(await page.locator('#rpDevice option[value="21"]').count(), 0);
    assert.equal(await page.locator('#rpStart').inputValue(), '2026-10-01');
    assert.equal(await page.locator('#rpPreview').isVisible(), false);
    fixture.optionsDelay.clear();
  });
  await check('Tenant switch clears old history and exposes only the chosen tenant jobs', async () => {
    const filters = await page.evaluate(() => reportFilters());
    const other = job({ ...filters, tenant_id: 2 }, 'ready');
    fixture.jobs.unshift(other);
    fixture.historyDelay = 300;
    await page.evaluate(() => { void loadReportHistory(); });
    await page.locator('#rpTenant').selectOption('2');
    await page.waitForFunction(() => !REPORT.loading && REPORT.options?.defaults?.tenant_id === 2);
    await page.waitForTimeout(400);
    const ids = await page.evaluate(() => REPORT.jobs.map(item => item.tenant_id));
    assert.deepEqual(ids, [2]);
    assert.equal(await page.locator('#rpDevice option[value="21"]').count(), 1);
    assert.equal(await page.locator('#rpDevice option[value="11"]').count(), 0);
    assert.equal(await page.locator('#rpHistory a').count(), 1);
    fixture.historyDelay = 0;
    await page.locator('#rpTenant').selectOption('1');
    await page.waitForFunction(() => !REPORT.loading && REPORT.options?.defaults?.tenant_id === 1);
  });
  await check('Failed, expired and processing jobs show accurate actions and safe errors', async () => {
    const filters = await page.evaluate(() => reportFilters());
    fixture.jobs = [job(filters, 'failed'), job(filters, 'expired'), job(filters, 'processing')];
    fixture.jobs[0].error = '<img src=x onerror="window.__reportXss=2">';
    fixture.jobs[2].progress = { phase: 'writing', completed: 2, total: 3 };
    await page.evaluate(() => loadReportHistory());
    await page.waitForFunction(() => document.querySelector('#rpHistory')?.textContent.includes('2 / 3'));
    assert.equal(await page.locator('#rpHistory a').count(), 0);
    assert.equal(await page.locator('#rpHistory img').count(), 0);
    assert.match(await page.locator('#rpHistory').innerText(), /Failed|failure/i);
    assert.match(await page.locator('#rpHistory').innerText(), /Expired/i);
    assert.match(await page.locator('#rpHistory').innerText(), /2 \/ 3/);
    assert.equal(await page.evaluate(() => window.__reportXss), undefined);
    await visibleEnglish(page);
  });
  await check('Leaving Report Center stops polling and returning keeps filters', async () => {
    await page.locator('a.nav[data-p="overview"]').click();
    assert.equal(await page.evaluate(() => REPORT.poll), null);
    const before = fixture.requests.filter(r => r.path === '/api/v1/reports').length;
    await page.waitForTimeout(2200);
    assert.equal(fixture.requests.filter(r => r.path === '/api/v1/reports').length, before);
    await page.locator('a.nav[data-p="reports"]').click();
    await page.waitForFunction(() => REPORT.jobs.length === 3);
    assert.equal(await page.locator('#rpStart').inputValue(), '2026-10-01');
    assert.equal(await page.locator('#rpEnd').inputValue(), '2026-10-13');
  });
  await check('Mobile Report Center controls and tables remain within the viewport', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('#rpPreviewBtn').click();
    await page.locator('#rpPreview').waitFor({ state: 'visible' });
    const widths = await page.evaluate(() => ({ viewport: innerWidth, page: document.documentElement.scrollWidth,
      preview: document.querySelector('#rpPreview').getBoundingClientRect().width }));
    assert.ok(widths.page <= widths.viewport + 1, JSON.stringify(widths));
    assert.ok(widths.preview <= widths.viewport);
    await screenshot(page, 'reports-mobile-en');
    await page.setViewportSize({ width: 1440, height: 1100 });
  });
  await check('Tenant-bound viewer can use Report Center without a tenant picker', async () => {
    fixture.user = { id: 2, username: 'qa_viewer', display_name: 'QA Viewer', role: 'viewer', tenant_id: 1, can_view_live: false };
    fixture.jobs = [];
    await openReports(page);
    assert.equal(await page.locator('#rpTenantField').isVisible(), false);
    assert.equal(await page.locator('#rpTenant option').count(), 1);
    assert.equal(await page.locator('#rpDevice option[value="21"]').count(), 0);
    await page.locator('#rpPreviewBtn').click();
    await page.locator('#rpPreview').waitFor({ state: 'visible' });
    assert.equal(fixture.requests.filter(r => r.path === '/api/v1/reports/preview').at(-1).body.tenant_id, 1);
    assert.equal(await page.locator('#rpExportBtn').isDisabled(), false);
  });
  await check('Sign-out clears report content and ignores pending options responses', async () => {
    fixture.optionsDelay.set(1, 350);
    await page.evaluate(() => { void loadReportOptions(1, true); showLogin(); });
    await page.waitForTimeout(450);
    assert.equal(await page.locator('#login').isVisible(), true);
    assert.equal(await page.locator('#rpTenant option').count(), 0);
    assert.equal(await page.locator('#rpStart').inputValue(), '');
    assert.equal(await page.locator('#rpPreviewBtn').isDisabled(), true);
    assert.equal(await page.locator('#rpExportBtn').isDisabled(), true);
    assert.equal(await page.locator('#rpEvents').textContent(), '');
    assert.equal(await page.locator('#rpScope').textContent(), '');
    assert.equal(await page.locator('#rpHistory a').count(), 0);
    assert.equal(await page.evaluate(() => REPORT.options), null);
  });

  assert.deepEqual(errors, [], 'Browser console or external-traffic errors');
  console.log('\n' + checks.length + ' Report Center browser checks passed.');
}
run().catch(error => { console.error(error.stack || error); process.exitCode = 1; }).finally(async () => {
  if (browser) await browser.close();
  server.closeAllConnections?.();
  await new Promise(resolve => server.close(resolve));
});
