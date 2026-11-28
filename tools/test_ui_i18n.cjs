/*
 * Offline UI regression checks for the bilingual VisionCore interface.
 * Run from the project root: node tools/test_ui_i18n.cjs
 * Uses Playwright from NODE_PATH or the Codex bundled dependency directory.
 * All HTTP traffic stays on a temporary localhost server; no live API or
 * SMTP/Telegram service is contacted. Screenshots are optional:
 *   VISIONCORE_UI_SCREENSHOTS=<output directory> node tools/test_ui_i18n.cjs
 */
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const ROOT = path.resolve(__dirname, '..');
const CJK = /[\u3400-\u9fff]/;
let playwright;
try { playwright = require('playwright'); }
catch {
  const bundled = process.env.VISIONCORE_NODE_MODULES || path.join(
    process.env.USERPROFILE || '', '.cache', 'codex-runtimes',
    'codex-primary-runtime', 'dependencies', 'node', 'node_modules');
  playwright = require(path.join(bundled, 'playwright'));
}

const now = new Date().toISOString();
const tenant = { id: 1, name: '客戶 A / QA', code: 'qa_tenant', status: 'active', media_retention_days: 90 };
const device = {
  id: 1, name: '分析主機 A / QA', tenant_name: tenant.name,
  model: 'QA Model', status: 'online', source_sid: 'qa_sid', camera_count: 4,
  last_keepalive_at: now, admin_base_url: 'http://localhost/vendor',
  media_base_url: 'http://localhost/media', ip_allowlist: '127.0.0.1', note: '備註 / QA',
  live_enabled: 1, live_base_url: 'http://localhost/vendor', live_sip: 'localhost:6789',
  live_username: 'qa_vendor', live_password_set: true,
  ingest_events_url: 'http://localhost/ingest/events/qa_key',
  ingest_files_url: 'http://localhost/ingest/files/qa_key',
  compat_events_url: 'http://localhost/compat/events/qa_key',
  compat_files_url: 'http://localhost/compat/files/qa_key'
};
const cameras = [1, 2, 3, 4].map(id => ({
  id, source_vid: 'qa_vid_' + id, source_name: '原廠攝像機 ' + id,
  display_name: '鏡頭 ' + id + ' / QA', server_name: device.name,
  last_event_at: now
}));
const events = [101, 102].map((id, i) => ({
  id, event_time: now, start_time: now, end_time: now,
  camera_label: cameras[i].display_name, server_name: device.name, site_name: '場地 A / QA',
  event_types: ['事件類型 / QA'], description: '事件描述 / QA ' + id,
  severity: i ? 'low' : 'high', review_status: 'pending', status: 'incomplete',
  snapshot_status: 'expected', video_status: 'missing', source_vid: 'qa_vid_' + (i + 1),
  source_uuid: 'qa_uuid_' + id, object_count: 2, max_score: 0.92,
  media: [], objects: [], msg_flags: { started: 1 },
  actions: [{ created_at: now, display_name: '操作員 A / QA', action: 'acknowledge', comment: '使用者備註 / QA' }],
  raw_payload: { vendor_event_name: '原始資料 / QA' },
  english: { event_types: ['QA event type'], description: 'QA event description ' + id, status: 'ready' }
}));
const user = {
  id: 1, username: 'qa_admin', display_name: '管理員 A / QA', role: 'super_admin',
  can_view_live: true, must_change_password: false, status: 'active', last_login_at: now
};
const users = [user, {
  id: 2, username: 'qa_operator', display_name: '操作員 A / QA', role: 'operator',
  tenant_id: 1, tenant_name: tenant.name, status: 'active', can_view_live: false,
  must_change_password: true, last_login_at: null, locked_until: '2099-01-01T00:00:00Z'
}];
const roles = [
  { code: 'super_admin', label: '系統管理員（可見所有客戶）' },
  { code: 'support', label: '技術支援（可見所有客戶）' },
  { code: 'customer_admin', label: '客戶管理員' },
  { code: 'supervisor', label: '主管' },
  { code: 'operator', label: '操作員' },
  { code: 'viewer', label: '只可檢視' },
  { code: 'auditor', label: '稽核' }
];
const businessStrings = new Set([
  tenant.name, device.name, device.note, user.display_name, '場地 A / QA',
  '事件類型 / QA', '操作員 A / QA', '使用者備註 / QA', '原始資料 / QA',
  '接收內容 / QA', '後端原始錯誤 / QA',
  ...cameras.flatMap(x => [x.source_name, x.display_name]),
  ...events.map(x => x.description)
]);
const fixture = {
  loggedIn: false, requests: [], wallIdle: false, wallRole: 'edge', syncRole: 'cloud',
  apiError: null, languageChoice: null, notificationError: '後端原始錯誤 / QA',
  englishEvents: new Map(), englishHandler: null,
  notifications: {
    email: { version: 1, enabled: false, host: 'smtp.qa.invalid', port: 587, security: 'starttls',
      username: 'qa_smtp', sender: 'qa_sender@example.invalid', password_configured: true,
      recipients: ['qa_existing@example.invalid'],
      recipient_entries: [{ address: 'qa_existing@example.invalid', enabled: true, alerts: true }],
      event_types: ['事件類型 / QA'], include_synced: false },
    telegram: { version: 1, enabled: true, bot_token_configured: true,
      recipients: ['-1001234567890'],
      recipient_entries: [{ address: '-1001234567890', enabled: true, alerts: true }],
      event_types: [], include_synced: false }
  }
};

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
      const file = endpoint === '/' ? 'index.html' : endpoint === '/wall' ? 'wall.html'
        : endpoint.startsWith('/static/') ? endpoint.slice('/static/'.length)
        : endpoint.slice(1);
      if (endpoint.startsWith('/vendor/')) {
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
        return res.end('<!doctype html><title>Local mock vendor frame</title><p>QA frame</p>');
      }
      const fullPath = path.resolve(ROOT, 'static', file);
      if (!fullPath.startsWith(path.join(ROOT, 'static') + path.sep) || !fs.existsSync(fullPath)) {
        res.writeHead(404); return res.end('Missing local test resource');
      }
      res.writeHead(200, { 'Content-Type': file.endsWith('.js') ? 'text/javascript; charset=utf-8' : 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
      return res.end(fs.readFileSync(fullPath));
    }
    const body = await bodyOf(req);
    fixture.requests.push({ method: req.method, path: endpoint, query: url.search, body });
    if (fixture.apiError && fixture.apiError.path === endpoint) {
      return json(res, fixture.apiError.status || 400, { detail: fixture.apiError.detail });
    }
    if (endpoint === '/api/v1/events/english' || endpoint === '/api/v1/wall/english') {
      if (req.method !== 'POST' || !Array.isArray(body?.event_ids) || body.event_ids.some(id => !Number.isInteger(id))) {
        return json(res, 422, { detail: 'Invalid mocked event translation request' });
      }
      if (endpoint === '/api/v1/wall/english' && url.searchParams.get('k') !== 'qa_key') {
        return json(res, 403, { detail: 'forbidden' });
      }
      const records = body.event_ids.map(id => fixture.englishEvents.get(id) || events.find(event => event.id === id))
        .filter(Boolean).map(event => structuredClone({ id: event.id, event_types: event.event_types,
          description: event.description, english: event.english }));
      const result = fixture.englishHandler ? await fixture.englishHandler({ endpoint, ids: body.event_ids, records,
        retryFailed: body.retry_failed === true }) : { events: records };
      return json(res, 200, result);
    }
    if (endpoint === '/api/v1/auth/login') { fixture.loggedIn = true; return json(res, 200, { user }); }
    if (endpoint === '/api/v1/auth/logout') { fixture.loggedIn = false; return json(res, 200, { ok: true }); }
    if (endpoint === '/api/v1/me') return json(res, fixture.loggedIn ? 200 : 401, fixture.loggedIn ? user : { detail: '未登入' });
    if (endpoint === '/api/v1/dashboard/summary') return json(res, 200, {
      events_24h: 2, pending: 2, high_severity_24h: 1, incomplete: 2, queue_depth: 0,
      devices: { online: 1, offline: 0, unknown: 0 }, hourly: [], types_24h: [['事件類型 / QA', 2]]
    });
    if (endpoint === '/api/v1/devices') return json(res, 200, { devices: [device] });
    if (endpoint === '/api/v1/devices/1' && req.method === 'DELETE') {
      return json(res, 409, { name: device.name, counts: { events: 2, cameras: 4, media: 1 } });
    }
    if (endpoint === '/api/v1/cameras') return json(res, 200, { cameras });
    if (endpoint === '/api/v1/tenants') return json(res, 200, { tenants: [tenant] });
    if (endpoint === '/api/v1/users') return json(res, 200, { users, assignable_roles: roles, can_pick_tenant: true });
    if (endpoint === '/api/v1/events') return json(res, 200, { events, total: events.length });
    if (/^\/api\/v1\/events\/\d+$/.test(endpoint)) return json(res, 200, events.find(x => x.id === +endpoint.split('/').pop()));
    if (endpoint === '/api/v1/live/servers') return json(res, 200, { servers: [{ ...device, site_name: '場地 A / QA', cameras }] });
    if (endpoint.startsWith('/api/v1/live/session/')) return json(res, 200, {
      login_url: '/vendor/login', frame_url: '/vendor/m4', ttl_seconds: 300,
      update_message: { event: 'updateVideos', videos: body.camera_ids.map((id, i) => ({ id, mid: i })) },
      enable_message: { event: 'enableVideos' }
    });
    if (endpoint === '/api/v1/sync/status') return json(res, 200, fixture.syncRole === 'edge' ? {
      role: 'edge', online: false, pending_events: 7, pending_media: 2, synced_events: 9,
      site_name: '場地 A / QA', upstream_url: 'https://qa.invalid', last_ok: null,
      last_error: '後端原始錯誤 / QA', recent: [{ created_at: now, ok: false, events_sent: 1, media_sent: 1, detail: '後端原始錯誤 / QA' }]
    } : { role: 'cloud' });
    if (endpoint === '/api/v1/edge-sites') return json(res, 200, { edge_sites: [{
      id: 1, name: '場地 A / QA', site_key: 'qa_site_key', last_sync_at: now,
      events_received: 2, media_received: 1, sync_url: 'https://qa.invalid/sync'
    }] });
    if (endpoint === '/api/v1/ingest-log') return json(res, 200, { logs: [{
      received_at: now, channel: 'event', remote_ip: '127.0.0.1', content_type: 'application/json',
      content_length: 31, parse_ok: true, headers: { vendor: '原始資料 / QA' }, body_text: '接收內容 / QA'
    }] });
    if (endpoint === '/api/v1/notifications/settings') return json(res, 200, fixture.notifications);
    if (endpoint === '/api/v1/notifications/cameras') return json(res, 200, {cameras:cameras.map(c=>({...c,key:c.id+':'+String(c.id).padStart(24,'0'),name:c.display_name}))});
    const notificationSave = endpoint.match(/^\/api\/v1\/notifications\/settings\/(email|telegram)$/);
    if (notificationSave) {
      const ch = notificationSave[1];
      fixture.notifications[ch] = { ...fixture.notifications[ch], ...body, version: body.version + 1 };
      delete fixture.notifications[ch].password;
      delete fixture.notifications[ch].bot_token;
      return json(res, 200, fixture.notifications[ch]);
    }
    if (endpoint === '/api/v1/notifications/logs') return json(res, 200, { total: 3, logs: [
      { id: 1, created_at: now, channel: 'email', event_id: 101, recipient: 'qa_existing@example.invalid', status: 'failed', attempts: 5, last_error: fixture.notificationError },
      { id: 2, created_at: now, channel: 'telegram', is_test: true, recipient: '-1001234567890', status: 'retry', attempts: 1, last_error: '', available_at: Date.now() / 1000 + 300 },
      { id: 3, created_at: now, channel: 'telegram', event_id: 102, recipient: '-1001234567890', status: 'pending', attempts: 0, last_error: '等候人臉馬賽克完成，尚未發送通知', available_at: Date.now() / 1000 + 5 }
    ] });
    if (endpoint.startsWith('/api/v1/notifications/test/')) return json(res, 200, { message: '測試通知已排隊，請查看發送紀錄', queued: 1 });
    if (/^\/api\/v1\/notifications\/logs\/\d+\/retry$/.test(endpoint)) return json(res, 200, { ok: true });
    if (endpoint === '/api/v1/wall/state') return json(res, 200, {
      status: { role: fixture.wallRole, site_name: '場地 A / QA', servers_online: 1, servers_total: 1,
        uplink: 'offline', pending_sync: 7, events_24h: 2 },
      events: fixture.wallIdle ? [] : events
    });
    if (endpoint.startsWith('/api/v1/wall/ack/')) return json(res, 200, { ok: true });
    json(res, 200, { ok: true });
  } catch (error) { json(res, 500, { detail: String(error) }); }
});

let browser, context, base;
const errors = [];
const checks = [];

async function check(name, fn) {
  await fn();
  checks.push(name);
  console.log('PASS ' + name);
}

async function setLanguage(page, lang) {
  await page.evaluate(language => {
    if (!window.VisionI18n || typeof window.VisionI18n.setLanguage !== 'function') {
      throw new Error('Missing VisionI18n.setLanguage API');
    }
    window.VisionI18n.setLanguage(language);
  }, lang);
  await page.waitForFunction(language => document.documentElement.lang === language, lang);
}

async function useLanguageControl(page, scope, lang) {
  const control = page.locator(scope + ' select[data-language-switch]').filter({ visible: true }).first();
  await control.selectOption(lang);
  await page.waitForFunction(language => document.documentElement.lang === language, lang);
  assert.equal(await page.evaluate(() => window.VisionI18n.language), lang);
}

async function eventCopies(page, scope) {
  return page.locator(scope + ' [data-event-copy]').evaluateAll(nodes => nodes.map(node => {
    const copy = JSON.parse(node.getAttribute('data-event-copy'));
    return { ...copy, display: node.querySelector('.value')?.textContent,
      note: node.querySelector('.note')?.textContent, title: node.title,
      noteVisible: !!node.querySelector('.note')?.getClientRects().length };
  }));
}

async function assertEventContent(page, scope, event, language) {
  const copies = (await eventCopies(page, scope)).filter(copy => copy.id === event.id);
  const expected = language === 'en' ? event.english : event;
  for (const field of ['types', 'description']) {
    const copy = copies.find(value => value.field === field);
    assert.ok(copy, scope + ' should render the ' + field + ' event-copy span for #' + event.id);
    const raw = field === 'types' ? event.event_types.join('、') : event.description;
    assert.equal(copy.display, field === 'types' ? expected.event_types.join('、') : expected.description);
    assert.deepEqual(copy.event_types, event.event_types, 'Display translations must preserve original event types');
    assert.equal(copy.description, event.description, 'Display translations must preserve the original description');
    if (language === 'en') assert.ok(copy.title.includes(raw), 'Original text must remain available in the title');
  }
}

async function renderCopyFixture(page, event, field = 'description', peers = '') {
  await page.evaluate(({ event, field, peers }) => {
    let host = document.querySelector('#qa-event-copy');
    if (!host) { host = document.createElement('div'); host.id = 'qa-event-copy'; document.querySelector('#p-events').appendChild(host); }
    host.innerHTML = window.VisionI18n.eventText(event, field) + peers;
    window.VisionI18n.apply(host);
  }, { event, field, peers });
}

async function waitForCopy(page, text) {
  await page.waitForFunction(expected => document.querySelector('#qa-event-copy .value')?.textContent === expected, text, { timeout: 12000 });
}

async function removeCopyFixture(page) {
  await page.evaluate(() => document.querySelector('#qa-event-copy')?.remove());
}

async function englishChrome(page, scope = 'body', { openDetails = false } = {}) {
  if (openDetails) await page.locator(scope + ' details').evaluateAll(nodes => nodes.forEach(n => { n.open = true; }));
  const strings = await page.locator(scope).evaluate(element => {
    const found = [];
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode, parent = node.parentElement;
      if (!parent || parent.closest('script,style,pre,code,[data-language-switch]') || !parent.getClientRects().length) continue;
      if (node.nodeValue.trim()) found.push(node.nodeValue.trim());
    }
    for (const el of element.querySelectorAll('[placeholder],[title],[aria-label]')) {
      if (!el.getClientRects().length || el.closest('pre,code')) continue;
      for (const attr of ['placeholder', 'title', 'aria-label']) if (el.hasAttribute(attr)) found.push(el.getAttribute(attr));
    }
    for (const select of element.querySelectorAll('select:not([data-language-switch])')) {
      if (select.getClientRects().length) found.push(...[...select.options].map(o => o.textContent.trim()));
    }
    return found;
  });
  const leftovers = strings.filter(text => {
    for (const data of [...businessStrings].sort((a, b) => b.length - a.length)) text = text.split(data).join('');
    return CJK.test(text);
  });
  assert.deepEqual(leftovers, [], 'Untranslated visible UI text: ' + leftovers.join(' | '));
}

async function nav(page, name, ready) {
  await page.locator('a.nav[data-p="' + name + '"]').click();
  if (ready) await page.locator(ready).first().waitFor({ state: 'visible' });
}

async function screenshot(page, name) {
  const dir = process.env.VISIONCORE_UI_SCREENSHOTS;
  if (!dir) return;
  fs.mkdirSync(dir, { recursive: true });
  await page.evaluate(() => { document.querySelector('main')?.scrollTo(0, 0); window.scrollTo(0, 0); });
  await page.screenshot({ path: path.join(dir, name + '.png'), fullPage: false });
}

async function run() {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  base = 'http://127.0.0.1:' + server.address().port;
  const browserPath = process.env.VISIONCORE_BROWSER || [
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    playwright.chromium.executablePath()
  ].find(candidate => fs.existsSync(candidate));
  assert.ok(browserPath, 'No Chromium executable; set VISIONCORE_BROWSER to one installed locally');
  browser = await playwright.chromium.launch({ executablePath: browserPath, headless: true });
  context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'en-US', reducedMotion: 'reduce' });
  await context.route('**/*', async route => {
    if (new URL(route.request().url()).origin !== base) {
      errors.push('Unexpected external request: ' + route.request().url());
      return route.abort();
    }
    return route.continue();
  });
  await context.addInitScript(() => {
    window.EventSource = class LocalEventSource {
      constructor() { setTimeout(() => this.onopen && this.onopen(), 0); }
      close() {}
    };
  });
  const page = await context.newPage();
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(base);
  await page.locator('#login').waitFor({ state: 'visible' });

  await check('Login language switch preserves username and password', async () => {
    await page.locator('#lu').fill('qa_admin');
    await page.locator('#lp').fill('qa_password_for_mock_only');
    await useLanguageControl(page, 'body', 'en');
    assert.equal(await page.locator('#lu').inputValue(), 'qa_admin');
    assert.equal(await page.locator('#lp').inputValue(), 'qa_password_for_mock_only');
    await englishChrome(page, '#login');
    assert.equal(CJK.test(await page.title()), false);
    await screenshot(page, 'login-en');
  });
  await check('Language choice persists after page reload', async () => {
    await page.reload();
    await page.locator('#login').waitFor({ state: 'visible' });
    assert.equal(await page.locator('html').getAttribute('lang'), 'en');
    await englishChrome(page, '#login');
    await page.locator('#lu').fill('qa_admin');
    await page.locator('#lp').fill('qa_password_for_mock_only');
    await page.locator('#login button[type="submit"]').click();
    await page.locator('#shell.on').waitFor();
    await page.locator('#detail .detail').waitFor({ state: 'attached' });
    const login = fixture.requests.find(x => x.path === '/api/v1/auth/login');
    assert.deepEqual(login.body, { username: 'qa_admin', password: 'qa_password_for_mock_only' });
  });
  await check('Dashboard English event content preserves originals and customer data', async () => {
    await englishChrome(page, '#p-overview');
    await assertEventContent(page, '#latest', events[0], 'en');
    await page.waitForFunction(label => document.querySelector('#typeList')?.textContent.includes(label), events[0].english.event_types[0]);
    assert.equal((await page.locator('#typeList').innerText()).includes(events[0].event_types[0]), false,
      'The event-type chart must use the same available English label as the event list');
    await setLanguage(page, 'zh-HK');
    await assertEventContent(page, '#latest', events[0], 'zh-HK');
    assert.ok((await page.locator('#typeList').innerText()).includes(events[0].event_types[0]));
    await setLanguage(page, 'en');
    assert.ok((await page.locator('#typeList').innerText()).includes(events[0].english.event_types[0]));
    assert.ok((await page.locator('#whoami').textContent()).includes(user.display_name));
    await englishChrome(page, 'nav');
    await screenshot(page, 'overview-en');
  });
  await check('Event language switch preserves filters, selected event and bulk selection', async () => {
    await nav(page, 'events', '#evlist .ev');
    await page.locator('#fq').fill('搜尋草稿 / QA');
    await page.evaluate(async () => { await openEvent(102); pickOne(101, true, false); });
    await page.evaluate(() => { window.__qaDetail = document.querySelector('#detail .detail'); });
    await setLanguage(page, 'zh-HK');
    await assertEventContent(page, '#evlist', events[1], 'zh-HK');
    await assertEventContent(page, '#detail', events[1], 'zh-HK');
    await setLanguage(page, 'en');
    assert.equal(await page.locator('#fq').inputValue(), '搜尋草稿 / QA');
    assert.equal(await page.evaluate(() => SEL), 102);
    assert.deepEqual(await page.evaluate(() => [...PICKED]), [101]);
    assert.equal(await page.evaluate(() => window.__qaDetail === document.querySelector('#detail .detail')), true);
    await englishChrome(page, '#p-events', { openDetails: true });
    await assertEventContent(page, '#evlist', events[1], 'en');
    await assertEventContent(page, '#detail', events[1], 'en');
    await screenshot(page, 'events-en');
  });
  await check('Confirmation and comment dialogs use selected language', async () => {
    const messages = [];
    const handler = async dialog => { messages.push(dialog.message()); await dialog.dismiss(); };
    page.on('dialog', handler);
    await page.evaluate(() => delPicked());
    await page.evaluate(() => act(102, 'comments'));
    page.off('dialog', handler);
    assert.equal(messages.length, 2);
    assert.equal(messages.some(x => CJK.test(x)), false, messages.join(' | '));
  });
  await check('Device add/edit forms translate without discarding unsaved credentials', async () => {
    await nav(page, 'devices', '#devlist table');
    await page.evaluate(() => showAddDevice());
    await englishChrome(page, '#p-devices', { openDetails: true });
    await page.evaluate(() => editDevice(1));
    await page.locator('#edName').fill('設備名稱草稿 / QA');
    await page.locator('#edLivePw').fill('qa_unsaved_vendor_secret');
    await setLanguage(page, 'zh-HK');
    await setLanguage(page, 'en');
    assert.equal(await page.locator('#edName').inputValue(), '設備名稱草稿 / QA');
    assert.equal(await page.locator('#edLivePw').inputValue(), 'qa_unsaved_vendor_secret');
    await englishChrome(page, '#p-devices', { openDetails: true });
    await screenshot(page, 'device-form-en');
  });
  await check('Device deletion impact and key rotation confirmations translate', async () => {
    const messages = [];
    const handler = async dialog => { messages.push(dialog.message()); await dialog.dismiss(); };
    page.on('dialog', handler);
    await page.evaluate(() => delDevice(1));
    await page.evaluate(() => rotate(1));
    page.off('dialog', handler);
    assert.equal(messages.length, 2);
    assert.equal(messages.some(x => CJK.test(x.replace(device.name, ''))), false, messages.join(' | '));
  });
  await check('Camera labels and rename drafts remain unchanged', async () => {
    await nav(page, 'cameras', '#camlist input');
    await page.locator('#camlist input').first().fill('攝像機');
    await setLanguage(page, 'zh-HK');
    await setLanguage(page, 'en');
    assert.equal(await page.locator('#camlist input').first().inputValue(), '攝像機');
    await englishChrome(page, '#p-cameras');
  });
  await check('Customer and user roles/forms translate and retain drafts', async () => {
    await nav(page, 'users', '#usersBody table');
    await page.evaluate(() => showAddUser());
    await page.locator('#usDisp').fill('姓名草稿 / QA');
    await page.locator('#usRole').selectOption('customer_admin');
    await setLanguage(page, 'zh-HK');
    await setLanguage(page, 'en');
    assert.equal(await page.locator('#usDisp').inputValue(), '姓名草稿 / QA');
    assert.equal(await page.locator('#usRole').inputValue(), 'customer_admin');
    await englishChrome(page, '#p-users');
    await page.evaluate(() => pwPanel(2, 'qa_operator', false));
    await page.locator('#pwNew').fill('qa_unsaved_new_password');
    await setLanguage(page, 'zh-HK');
    await setLanguage(page, 'en');
    assert.equal(await page.locator('#pwNew').inputValue(), 'qa_unsaved_new_password');
    await englishChrome(page, '#p-users');
    await screenshot(page, 'users-en');
  });
  await check('Own-password modal, validation and entered passwords translate safely', async () => {
    await page.evaluate(() => myPw());
    await page.locator('#mpOld').fill('qa_existing_password');
    await page.locator('#mpNew').fill('short');
    await page.evaluate(() => saveMyPw());
    await setLanguage(page, 'zh-HK');
    await setLanguage(page, 'en');
    assert.equal(await page.locator('#mpOld').inputValue(), 'qa_existing_password');
    assert.equal(await page.locator('#mpNew').inputValue(), 'short');
    await englishChrome(page, '#pwModal');
    await screenshot(page, 'password-modal-en');
    await page.evaluate(() => document.querySelector('#pwModal').remove());
  });
  await check('Cloud/edge sync views and site creation forms translate', async () => {
    await nav(page, 'edge', '#edgeBody table');
    await page.evaluate(() => addEdge());
    await page.locator('#esName').fill('場地名稱草稿 / QA');
    await setLanguage(page, 'zh-HK');
    await setLanguage(page, 'en');
    assert.equal(await page.locator('#esName').inputValue(), '場地名稱草稿 / QA');
    await englishChrome(page, '#p-edge');
    fixture.syncRole = 'edge';
    await page.evaluate(() => loadEdge());
    await englishChrome(page, '#p-edge');
    fixture.syncRole = 'cloud';
  });
  await check('Ingest log system labels translate while raw payload stays unchanged', async () => {
    await nav(page, 'ingestlog', '#loglist table');
    await englishChrome(page, '#p-ingestlog', { openDetails: true });
    assert.ok((await page.locator('#loglist pre').textContent()).includes('接收內容 / QA'));
  });
  await check('Notification UI translates and preserves all unsaved settings and recipients', async () => {
    await nav(page, 'notifications', '#nt-email-password');
    await page.locator('#ntSettings details').evaluateAll(nodes => nodes.forEach(node => { node.open = true; }));
    await page.locator('#nt-email-password').fill('qa_unsaved_smtp_secret');
    await page.locator('#nt-telegram-token').fill('123456:qa_unsaved_bot_token');
    await page.locator('#nt-email-host').fill('smtp.unsaved.invalid');
    await page.locator('#nt-email-new').fill('qa_new@example.invalid');
    await page.evaluate(() => ntAdd('email'));
    await page.locator('#nt-email-rows .nt-toggle input').first().uncheck();
    await page.locator('#nt-email-clear').check();
    await page.locator('#nt-email-types').fill('未處理\n事件類型 / QA');
    await page.locator('#nt-email-synced').selectOption('1');
    await page.locator('#nt-email-new').fill('qa_draft@example.invalid');
    const rows = await page.evaluate(() => NT_ROWS);
    const before = fixture.requests.length;
    await page.evaluate(() => { window.__qaNotificationInput = document.querySelector('#nt-email-password'); });
    await setLanguage(page, 'zh-HK');
    await setLanguage(page, 'en');
    assert.equal(fixture.requests.length, before, 'Switching language should not refetch settings');
    assert.equal(await page.evaluate(() => window.__qaNotificationInput === document.querySelector('#nt-email-password')), true);
    assert.deepEqual(await page.evaluate(() => NT_ROWS), rows);
    assert.equal(await page.locator('#nt-email-password').inputValue(), 'qa_unsaved_smtp_secret');
    assert.equal(await page.locator('#nt-telegram-token').inputValue(), '123456:qa_unsaved_bot_token');
    assert.equal(await page.locator('#nt-email-host').inputValue(), 'smtp.unsaved.invalid');
    assert.equal(await page.locator('#nt-email-new').inputValue(), 'qa_draft@example.invalid');
    assert.equal(await page.locator('#nt-email-clear').isChecked(), true);
    assert.equal(await page.locator('#nt-email-types').inputValue(), '未處理\n事件類型 / QA');
    assert.equal(await page.locator('#nt-email-synced').inputValue(), '1');
    await englishChrome(page, '#p-notifications', { openDetails: true });
    const toggleLabel = await page.locator('#nt-email-enabled').evaluate(input => {
      const label = input.parentElement.querySelector('[data-i18n-dynamic]');
      return { width: label.getBoundingClientRect().width, pseudo: getComputedStyle(label, '::before').content };
    });
    assert.ok(toggleLabel.width > 50 && ['none', 'normal'].includes(toggleLabel.pseudo),
      'Translated toggle label must not inherit the 36px switch track CSS: ' + JSON.stringify(toggleLabel));
    await page.locator('#nt-email-new').fill('qa_new@example.invalid');
    await page.evaluate(() => ntAdd('email'));
    assert.equal(CJK.test(await page.locator('.toast').last().textContent()), false);
    await screenshot(page, 'notifications-en');
  });
  await check('Notification save/test use unchanged API payloads and localized response', async () => {
    await page.evaluate(() => saveNotification('email', document.querySelector('#nt-email-password').closest('.nt-card').querySelector('button')));
    const saved = fixture.requests.filter(x => x.path === '/api/v1/notifications/settings/email' && x.method === 'PUT').pop();
    assert.ok(saved);
    assert.equal(saved.body.host, 'smtp.unsaved.invalid');
    assert.equal(saved.body.password, 'qa_unsaved_smtp_secret');
    assert.equal(saved.body.clear_secret, true);
    assert.deepEqual(saved.body.event_types, ['未處理', '事件類型 / QA']);
    assert.deepEqual(saved.body.recipient_entries, [
      { address: 'qa_existing@example.invalid', enabled: false, alerts: true, language: 'zh-Hant', note: '', schedule: null },
      { address: 'qa_new@example.invalid', enabled: true, alerts: true, language: 'zh-Hant', note: '', schedule: null }
    ]);
    assert.equal(await page.locator('#nt-email-password').inputValue(), '');
    assert.equal(await page.locator('#nt-email-clear').isChecked(), false);
    await page.evaluate(() => testNotification('email', document.querySelector('#nt-email-password').closest('.nt-card').querySelector('button')));
    assert.equal(CJK.test(await page.locator('.toast').last().textContent()), false);
  });
  await check('Already displayed built-in errors translate in both directions without refetch', async () => {
    const raw = 'SMTP 認證失敗，請檢查帳號及應用程式密碼';
    fixture.notificationError = raw;
    await page.evaluate(() => loadNotificationLogs());
    const result = page.locator('#ntLogs tr').nth(1).locator('td').last();
    assert.equal(CJK.test(await result.textContent()), false);
    const count = fixture.requests.length;
    await setLanguage(page, 'zh-HK');
    assert.ok((await result.textContent()).includes(raw));
    await setLanguage(page, 'en');
    assert.equal(CJK.test(await result.textContent()), false);
    assert.equal(fixture.requests.length, count, 'Error language switch should not refetch logs');
    fixture.apiError = { path: '/api/v1/notifications/test/email', detail: raw };
    await page.evaluate(() => testNotification('email', document.querySelector('#nt-email-password').closest('.nt-card').querySelector('button')));
    assert.equal(CJK.test(await page.locator('.toast').last().textContent()), false);
    await setLanguage(page, 'zh-HK');
    assert.equal(await page.locator('.toast').last().textContent(), raw);
    await setLanguage(page, 'en');
    assert.equal(CJK.test(await page.locator('.toast').last().textContent()), false);
    fixture.apiError = null;
    fixture.notificationError = '後端原始錯誤 / QA';
  });
  await check('Live iframe and camera selection survive language switching', async () => {
    await nav(page, 'live', '#lvCams input');
    await page.locator('#lvCams input').last().uncheck();
    await page.evaluate(() => openLive());
    await page.locator('#lvFrame').waitFor();
    await page.waitForFunction(() => document.querySelector('#lvFrame').src.includes('/vendor/m4'));
    await page.evaluate(() => { window.__qaFrame = document.querySelector('#lvFrame'); window.__qaTimer = LIVE_TIMER; });
    const count = fixture.requests.filter(x => x.path.startsWith('/api/v1/live/session/')).length;
    await setLanguage(page, 'zh-HK');
    await setLanguage(page, 'en');
    assert.equal(await page.evaluate(() => window.__qaFrame === document.querySelector('#lvFrame')), true);
    assert.equal(await page.evaluate(() => window.__qaTimer === LIVE_TIMER), true);
    assert.equal(await page.locator('#lvCams input:checked').count(), 3);
    assert.equal(fixture.requests.filter(x => x.path.startsWith('/api/v1/live/session/')).length, count);
    await englishChrome(page, '#p-live');
    await screenshot(page, 'live-en');
  });
  await check('English interface fits a narrow mobile viewport', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await nav(page, 'notifications', '#nt-email-password');
    const overflow = await page.evaluate(() => ({ width: innerWidth, body: document.body.scrollWidth, root: document.documentElement.scrollWidth }));
    assert.ok(overflow.body <= overflow.width + 1 && overflow.root <= overflow.width + 1, JSON.stringify(overflow));
    const navHeights = await page.locator('a.nav').evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().height));
    assert.ok(Math.max(...navHeights) < 65,
      'Mobile navigation must scroll horizontally, without shrinking labels into vertical letters: ' + navHeights.join(', '));
    await screenshot(page, 'notifications-mobile-en');
    await page.evaluate(() => myPw());
    const modal = await page.locator('#pwModal .card').boundingBox();
    assert.ok(modal.x >= 0 && modal.x + modal.width <= 391, JSON.stringify(modal));
    await screenshot(page, 'password-mobile-en');
    await page.evaluate(() => document.querySelector('#pwModal').remove());
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await check('Business values matching translation keys are preserved exactly', async () => {
    const previous = { description: events[0].description, eventTypes: events[0].event_types,
      english: events[0].english, camera: cameras[0].display_name, tenant: tenant.name };
    try {
      events[0].description = '未處理';
      events[0].event_types = ['高風險'];
      events[0].english = { event_types: ['High risk'], description: 'Pending', status: 'ready' };
      cameras[0].display_name = '攝像機';
      tenant.name = '通知設定';
      await nav(page, 'events');
      await page.evaluate(() => loadEvents());
      await setLanguage(page, 'zh-HK');
      await assertEventContent(page, '#evlist', events[0], 'zh-HK');
      await setLanguage(page, 'en');
      await assertEventContent(page, '#evlist', events[0], 'en');
      await assertEventContent(page, '#detail', events[0], 'en');
      assert.equal(await page.evaluate(() => EVENTS.find(event => event.id === 101).description), '未處理');
      assert.deepEqual(await page.evaluate(() => EVENTS.find(event => event.id === 101).event_types), ['高風險']);
      await nav(page, 'cameras', '#camlist input');
      await page.evaluate(() => loadCameras());
      await setLanguage(page, 'zh-HK');
      await setLanguage(page, 'en');
      assert.equal(await page.locator('#camlist input').first().inputValue(), '攝像機');
      await nav(page, 'notifications', '#nt-email-password');
      await page.evaluate(() => loadNotifications());
      assert.equal(await page.locator('#ntTenant option[value="1"]').textContent(), '通知設定');
    } finally {
      events[0].description = previous.description;
      events[0].event_types = previous.eventTypes;
      events[0].english = previous.english;
      cameras[0].display_name = previous.camera;
      tenant.name = previous.tenant;
    }
  });
  await check('Known event labels translate while unknown vendor labels stay intact', async () => {
    await setLanguage(page, 'en');
    assert.deepEqual(await page.evaluate(() => ['吸煙', '吸烟', 'CustomVendorAlarm_17', '未知原廠類型 / QA']
      .map(value => VisionI18n.eventType(value))), ['Smoking', 'Smoking', 'CustomVendorAlarm_17', '未知原廠類型 / QA']);
    await setLanguage(page, 'zh-HK');
    assert.equal(await page.evaluate(() => VisionI18n.eventType('吸煙')), '吸煙');
    await setLanguage(page, 'en');
  });
  await check('English event types and descriptions are escaped as literal text', async () => {
    await nav(page, 'events');
    const unsafe = '<img src="qa_xss" onerror="window.__qaEventXss=1"> <script>window.__qaEventXss=1</script> & "quotes"';
    const record = { id: 9001, event_types: ['原始類型 / QA'], description: '原始描述 "<>" / QA',
      english: { event_types: [unsafe], description: unsafe, status: 'ready' } };
    try {
      for (const field of ['types', 'description']) {
        await renderCopyFixture(page, record, field);
        await waitForCopy(page, unsafe);
        assert.equal(await page.locator('#qa-event-copy img,#qa-event-copy script').count(), 0);
        assert.equal(await page.evaluate(() => window.__qaEventXss), undefined);
        const copy = (await eventCopies(page, '#qa-event-copy'))[0];
        assert.equal(copy.description, record.description);
        assert.deepEqual(copy.event_types, record.event_types);
        assert.ok(copy.title.includes(field === 'types' ? record.event_types[0] : record.description));
      }
    } finally { await removeCopyFixture(page); }
  });
  await check('Unavailable and failed English translations retain labeled original text', async () => {
    const record = { id: 9002, event_types: ['未知原廠類型 / QA'], description: '未知 AI 描述 / QA' };
    const count = fixture.requests.filter(request => request.path.endsWith('/english')).length;
    try {
      for (const [status, label] of [['unavailable', 'English translation unavailable'], ['failed', 'Translation failed']]) {
        record.english = { event_types: [...record.event_types], description: record.description, status };
        await renderCopyFixture(page, record);
        await waitForCopy(page, record.description);
        assert.ok((await page.locator('#qa-event-copy .note').textContent()).includes(label));
        assert.equal(await page.locator('#qa-event-copy .note').isVisible(), true);
        await setLanguage(page, 'zh-HK');
        assert.equal(await page.locator('#qa-event-copy .value').textContent(), record.description);
        assert.equal(await page.locator('#qa-event-copy .note').isVisible(), false);
        await setLanguage(page, 'en');
        assert.equal(await page.locator('#qa-event-copy .note').isVisible(), true);
      }
      assert.equal(fixture.requests.filter(request => request.path.endsWith('/english')).length, count,
        'Terminal unavailable/failed metadata must not enqueue more translations');
    } finally { await removeCopyFixture(page); }
  });
  await check('Local translation setup problems show actionable model and runtime status', async () => {
    const messages = [
      ['local_model_missing', 'Local translation model is not installed'],
      ['local_runtime_missing', 'Local translation runtime is not installed'],
      ['local_install_incomplete', 'Local translation setup is incomplete'],
      ['local_model_invalid', 'Local translation model needs repair'],
      ['disabled', 'Translation is disabled']
    ];
    const count = fixture.requests.filter(request => request.path.endsWith('/english')).length;
    try {
      for (const [index, [reason, message]] of messages.entries()) {
        const record = { id: 9010 + index, event_types: ['未翻譯類型 / QA'], description: '需要本機翻譯的描述 / QA',
          english: { event_types: ['未翻譯類型 / QA'], description: '需要本機翻譯的描述 / QA',
            status: 'unavailable', unavailable_reason: reason } };
        await renderCopyFixture(page, record);
        await waitForCopy(page, record.description);
        assert.equal(await page.locator('#qa-event-copy .note').textContent(), message);
        assert.equal(await page.locator('#qa-event-copy .note').isVisible(), true);
        assert.equal(await page.locator('#qa-event-copy [data-event-retry]').isVisible(), false,
          'Installation issues require setup, not repeated translation requests');
        await setLanguage(page, 'zh-HK');
        assert.equal(await page.locator('#qa-event-copy .note').isVisible(), false);
        assert.equal(await page.locator('#qa-event-copy .value').textContent(), record.description);
        await setLanguage(page, 'en');
      }
      assert.equal(fixture.requests.filter(request => request.path.endsWith('/english')).length, count);
    } finally { await removeCopyFixture(page); }
  });
  await check('Ready local machine translation shows English and keeps the Chinese original accessible', async () => {
    const record = { id: 9015, event_types: ['異常投喂馬騮'], description: '一名男子向猴子投放食物。',
      english: { event_types: ['Unusual monkey feeding'], description: 'A man drops food for a monkey.',
        status: 'ready', provider: 'local', machine: true } };
    try {
      await renderCopyFixture(page, record);
      await waitForCopy(page, record.english.description);
      assert.equal(await page.locator('#qa-event-copy .note').textContent(), 'Machine translation');
      assert.equal(await page.locator('#qa-event-copy .note').isVisible(), true);
      const copy = (await eventCopies(page, '#qa-event-copy'))[0];
      assert.equal(copy.description, record.description);
      assert.ok(copy.title.includes(record.description), 'The original must remain accessible in English mode');
      await setLanguage(page, 'zh-HK');
      assert.equal(await page.locator('#qa-event-copy .value').textContent(), record.description);
      assert.equal(await page.locator('#qa-event-copy .note').isVisible(), false);
      await setLanguage(page, 'en');
      assert.equal(await page.locator('#qa-event-copy .value').textContent(), record.english.description);
      assert.equal(await page.locator('#qa-event-copy .note').isVisible(), true);
      await renderCopyFixture(page, record, 'types');
      await waitForCopy(page, record.english.event_types[0]);
      assert.equal(await page.locator('#qa-event-copy .note').isVisible(), false,
        'The fixed event label does not need a duplicated machine-translation note');
    } finally { await removeCopyFixture(page); }
  });
  await check('Pending English translation polls and updates text without rebuilding form or video', async () => {
    const record = { id: 9003, event_types: ['自訂原廠類型 / QA'], description: '等待翻譯的 AI 描述 / QA',
      english: { event_types: ['自訂原廠類型 / QA'], description: '等待翻譯的 AI 描述 / QA', status: 'pending' } };
    const ready = { ...record, english: { event_types: ['Custom QA event type'], description: 'Translated pending AI description', status: 'ready' } };
    let calls = 0;
    fixture.englishEvents.set(record.id, record);
    fixture.englishHandler = ({ records }) => ({ events: records.map(event => event.id === record.id ? structuredClone(++calls === 1 ? record : ready) : event) });
    try {
      const started = page.waitForRequest(request => request.url().includes('/api/v1/events/english')
        && request.postDataJSON()?.event_ids.includes(record.id));
      await renderCopyFixture(page, record, 'description', '<input id="qa-copy-draft" value="unsaved QA draft"><video id="qa-copy-video" controls></video>');
      await page.evaluate(() => { window.__qaCopyHost = document.querySelector('#qa-event-copy'); window.__qaCopyInput = document.querySelector('#qa-copy-draft'); window.__qaCopyVideo = document.querySelector('#qa-copy-video'); });
      assert.equal(await page.locator('#qa-event-copy .note').textContent(), 'Translating…');
      await started;
      try { await waitForCopy(page, ready.english.description); }
      catch (error) {
        error.message += '\nPending fixture diagnostics: ' + JSON.stringify({ calls, copies: await eventCopies(page, '#qa-event-copy'),
          requests: fixture.requests.filter(request => request.path.endsWith('/english')).map(request => ({ path: request.path, ids: request.body?.event_ids })) });
        console.error(error.message);
        throw error;
      }
      assert.ok(calls >= 2, 'Pending status should be polled until ready');
      assert.equal(await page.evaluate(() => window.__qaCopyHost === document.querySelector('#qa-event-copy')
        && window.__qaCopyInput === document.querySelector('#qa-copy-draft')
        && window.__qaCopyVideo === document.querySelector('#qa-copy-video')), true);
      assert.equal(await page.locator('#qa-copy-draft').inputValue(), 'unsaved QA draft');
      assert.equal(await page.locator('#qa-event-copy .note').isVisible(), false);
      await setLanguage(page, 'zh-HK');
      assert.equal(await page.locator('#qa-event-copy .value').textContent(), record.description);
      await setLanguage(page, 'en');
      assert.equal(await page.locator('#qa-event-copy .value').textContent(), ready.english.description);
    } finally { fixture.englishHandler = null; fixture.englishEvents.delete(record.id); await removeCopyFixture(page); }
  });
  await check('Delayed translation response cannot overwrite a newer source or Chinese view', async () => {
    const previous = { id: 9004, event_types: ['舊事件類型 / QA'], description: '舊 AI 描述 / QA',
      english: { event_types: ['舊事件類型 / QA'], description: '舊 AI 描述 / QA', status: 'pending' } };
    const obsolete = { ...previous, english: { event_types: ['Old QA event type'], description: 'Obsolete English description', status: 'ready' } };
    const current = { id: 9004, event_types: ['新事件類型 / QA'], description: '更新後 AI 描述 / QA',
      english: { event_types: ['New QA event type'], description: 'Current English description', status: 'ready' } };
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    fixture.englishEvents.set(previous.id, previous);
    fixture.englishHandler = async ({ records }) => { await gate; return { events: records.map(event => event.id === previous.id ? obsolete : event) }; };
    try {
      const started = page.waitForRequest(request => request.url().includes('/api/v1/events/english')
        && request.postDataJSON()?.event_ids.includes(previous.id));
      await renderCopyFixture(page, previous);
      await started;
      const received = page.waitForResponse(response => response.url().includes('/api/v1/events/english')
        && response.request().postDataJSON()?.event_ids.includes(previous.id));
      await renderCopyFixture(page, current);
      await setLanguage(page, 'zh-HK');
      release();
      await (await received).json();
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      assert.equal(await page.locator('#qa-event-copy .value').textContent(), current.description);
      await setLanguage(page, 'en');
      assert.equal(await page.locator('#qa-event-copy .value').textContent(), current.english.description);
      const copy = (await eventCopies(page, '#qa-event-copy'))[0];
      assert.equal(copy.description, current.description);
      assert.deepEqual(copy.event_types, current.event_types);
      assert.ok(copy.title.includes(current.description));
      fixture.englishHandler = null;
      fixture.englishEvents.set(current.id, current);
      await renderCopyFixture(page, { ...current, english: { event_types: current.event_types, description: current.description, status: 'pending' } });
      assert.notEqual(await page.locator('#qa-event-copy .value').textContent(), obsolete.english.description,
        'The old source must not poison the cache for a newly rendered copy with the same event ID');
      await waitForCopy(page, current.english.description);
    } finally { release(); fixture.englishHandler = null; fixture.englishEvents.delete(previous.id); await removeCopyFixture(page); }
  });
  await check('Failed translations retry only after an explicit click and retain selected event', async () => {
    const record = { id: 9006, event_types: ['重試原廠類型 / QA'], description: '翻譯失敗的 AI 描述 / QA',
      english: { event_types: ['重試原廠類型 / QA'], description: '翻譯失敗的 AI 描述 / QA', status: 'failed' } };
    const ready = { ...record, english: { event_types: ['Retried QA event type'], description: 'Successfully retried AI description', status: 'ready' } };
    fixture.englishEvents.set(record.id, record);
    fixture.englishHandler = ({ records, retryFailed }) => {
      assert.equal(retryFailed, true, 'A failed translation retry must be explicitly requested');
      return { events: records.map(event => event.id === record.id ? ready : event) };
    };
    try {
      await page.evaluate(() => openEvent(102));
      await renderCopyFixture(page, record);
      await page.evaluate(() => document.querySelector('#evlist .ev').appendChild(document.querySelector('#qa-event-copy')));
      const retry = page.locator('#qa-event-copy [data-event-retry]');
      assert.equal(await retry.isVisible(), true);
      await setLanguage(page, 'zh-HK');
      assert.equal(await retry.isVisible(), false);
      await setLanguage(page, 'en');
      await new Promise(resolve => setTimeout(resolve, 250));
      assert.equal(fixture.requests.filter(request => request.path.endsWith('/english') && request.body?.event_ids.includes(record.id)).length, 0,
        'Failed translations must not automatically consume more provider requests');
      await retry.click();
      await waitForCopy(page, ready.english.description);
      const requests = fixture.requests.filter(request => request.path.endsWith('/english') && request.body?.event_ids.includes(record.id));
      assert.equal(requests.length, 1);
      assert.deepEqual(requests[0].body, { event_ids: [record.id], retry_failed: true });
      assert.equal(await page.evaluate(() => SEL), 102, 'Clicking the retry inside an event row must not select that row');
      assert.equal(await retry.isVisible(), false);
    } finally { fixture.englishHandler = null; fixture.englishEvents.delete(record.id); await removeCopyFixture(page); }
  });
  await check('Wall status, severity, queue, selection and mute translate without losing data', async () => {
    const wall = await context.newPage();
    wall.on('pageerror', error => errors.push(error.message));
    await wall.goto(base + '/wall?k=qa_key');
    await wall.locator('.q').first().waitFor();
    assert.equal(await wall.locator('html').getAttribute('lang'), 'en');
    await wall.locator('.q').last().click();
    await wall.locator('#bMute').click();
    await useLanguageControl(wall, 'body', 'zh-HK');
    await assertEventContent(wall, '#cur', events[1], 'zh-HK');
    await setLanguage(wall, 'en');
    assert.equal(await wall.evaluate(() => idx), 1);
    assert.equal(await wall.evaluate(() => muted), true);
    await assertEventContent(wall, '#cur', events[1], 'en');
    await assertEventContent(wall, '#queue', events[0], 'en');
    const queueItems = wall.locator('#queue .q');
    assert.equal(await queueItems.count(), events.length);
    for (let index = 0; index < events.length; index++) {
      const item = queueItems.nth(index);
      assert.equal(await item.locator('.t').count(), 1, 'Each queue item must retain its type container');
      assert.equal(await item.locator('.m').count(), 1, 'Each queue item must retain its description container');
      assert.equal(await item.locator('button').count(), 0, 'Retry buttons must not nest inside the queue button');
      assert.equal((await item.locator('.t .value').textContent()).trim(), events[index].english.event_types[0]);
      assert.equal((await item.locator('.m .value').textContent()).trim(), events[index].english.description);
    }
    await englishChrome(wall);
    await screenshot(wall, 'wall-active-en');
    fixture.wallIdle = true;
    await wall.evaluate(() => load());
    await wall.locator('#idle.on').waitFor();
    await englishChrome(wall, '#idle');
    await screenshot(wall, 'wall-idle-en');
    // The language control must remain visible and operable above the idle overlay.
    const controls = wall.locator('select[data-language-switch]');
    const candidateCount = await controls.count();
    assert.ok(candidateCount > 0, 'Wall must expose a language selector including on the idle screen');
    const usable = await controls.evaluateAll(nodes => nodes.map((el, index) => {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return null;
      const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      return top === el || el.contains(top) ? index : null;
    }).filter(index => index !== null));
    assert.ok(usable.length, 'All language controls are obscured by the wall idle overlay');
    await controls.nth(usable[0]).selectOption('zh-HK');
    await wall.waitForFunction(() => document.documentElement.lang === 'zh-HK');
    assert.equal(CJK.test(await wall.locator('#idle .big').textContent()), true);
    await wall.close();
    fixture.wallIdle = false;
  });
  await check('Wall event content requests English through its configured wall token endpoint', async () => {
    const record = { id: 9005, event_types: ['值班原廠類型 / QA'], description: '值班 AI 描述 / QA',
      english: { event_types: ['值班原廠類型 / QA'], description: '值班 AI 描述 / QA', status: 'pending' } };
    const ready = { ...record, english: { event_types: ['Wall QA event type'], description: 'Translated wall AI description', status: 'ready' } };
    fixture.englishEvents.set(record.id, ready);
    const wall = await context.newPage();
    wall.on('pageerror', error => errors.push(error.message));
    try {
      await wall.goto(base + '/wall?k=qa_key');
      await wall.locator('.q').first().waitFor();
      await setLanguage(wall, 'en');
      await wall.evaluate(event => {
        const host = document.createElement('div'); host.id = 'qa-wall-copy';
        host.style.cssText = 'position:fixed;left:24px;top:80px;z-index:10';
        host.innerHTML = VisionI18n.eventText(event, 'description'); document.body.appendChild(host); VisionI18n.apply(host);
        window.__qaWallCurrent = document.querySelector('#cur');
      }, record);
      await wall.waitForFunction(expected => document.querySelector('#qa-wall-copy .value')?.textContent === expected, ready.english.description);
      const request = fixture.requests.find(request => request.path === '/api/v1/wall/english' && request.body?.event_ids.includes(record.id));
      assert.ok(request);
      assert.equal(new URLSearchParams(request.query).get('k'), 'qa_key');
      assert.equal(request.method, 'POST');
      assert.equal(await wall.evaluate(() => window.__qaWallCurrent === document.querySelector('#cur')), true);
    } finally { fixture.englishEvents.delete(record.id); await wall.close(); }
  });
  await check('Unavailable localStorage does not prevent login UI or language switching', async () => {
    const blocked = await browser.newContext({ viewport: { width: 390, height: 844 } });
    await blocked.route('**/*', async route => {
      if (new URL(route.request().url()).origin !== base) {
        errors.push('Unexpected external request: ' + route.request().url());
        return route.abort();
      }
      return route.continue();
    });
    await blocked.addInitScript(() => {
      Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('Blocked for QA', 'SecurityError'); } });
      window.EventSource = class { close() {} };
    });
    const safePage = await blocked.newPage();
    safePage.on('pageerror', error => errors.push(error.message));
    fixture.loggedIn = false;
    await safePage.goto(base);
    await safePage.locator('#login').waitFor({ state: 'visible' });
    await setLanguage(safePage, 'en');
    await englishChrome(safePage, '#login');
    await blocked.close();
  });
  assert.deepEqual(errors, [], 'Browser errors or external HTTP requests: ' + errors.join(' | '));
  console.log('\n' + checks.length + ' offline bilingual UI checks passed.');
}

run().catch(error => { console.error(error.stack || error); process.exitCode = 1; })
  .finally(async () => { if (browser) await browser.close(); await new Promise(resolve => server.close(resolve)); });
