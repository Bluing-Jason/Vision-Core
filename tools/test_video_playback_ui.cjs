/*
 * Offline Chrome regressions for compatible event-video playback.
 * Run: node tools/test_video_playback_ui.cjs
 * Optional VISIONCORE_VIDEO_FIXTURE points to a locally generated H.264 MP4;
 * the diagnostic 360 H.264 sample is used when present. No live server or
 * original HEVC file is requested. This script does not alter existing tests.
 */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const ROOT = path.resolve(__dirname, '..');
let playwright;
try { playwright = require('playwright'); }
catch {
  playwright = require(path.join(process.env.VISIONCORE_NODE_MODULES || path.join(
    process.env.USERPROFILE || '', '.cache', 'codex-runtimes', 'codex-primary-runtime',
    'dependencies', 'node', 'node_modules'), 'playwright'));
}
const VIDEO = process.env.VISIONCORE_VIDEO_FIXTURE || [
  path.join(ROOT, 'tools', 'media-diagnostics', '360_browser_h264.mp4'),
  path.join(ROOT, '..', '360_H264_Compatible.mp4')
].find(file => fs.existsSync(file));
assert.ok(VIDEO && fs.existsSync(VIDEO), 'Set VISIONCORE_VIDEO_FIXTURE to a local H.264 MP4');
const videoBytes = fs.readFileSync(VIDEO);
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jO1cAAAAASUVORK5CYII=', 'base64');
const now = new Date().toISOString();
const user = {id: 1, username: 'video_qa', display_name: 'Video QA', role: 'super_admin',
  can_view_live: false, must_change_password: false, status: 'active'};
const fixture = {requests: [], playback: new Map(), eventDelay: new Map(), playbackDelay: new Map(),
  listIds: [101,102,103], calls: 0};
function playback(mid) {
  const state = fixture.playback.get(mid) || {status: 'ready'};
  return {media_id: mid, status: state.status, reason: state.reason || null,
    retry_after_seconds: state.retry_after_seconds || 0,
    original_url: '/media/' + mid + '?download=1', viewer_url: '/video/' + mid,
    ...(state.status === 'ready' ? {playback_url: '/media/' + mid + '/play?v=' + (++fixture.calls)} : {})};
}
function event(id) {
  const mid = id + 200, snap = id !== 103;
  const state = playback(mid);
  return {id, event_time: now, start_time: now, end_time: now, camera_label: 'QA camera',
    server_name: 'QA server', site_name: 'QA site', event_types: ['QA type'],
    description: 'QA description for event ' + id, severity: 'high', review_status: 'pending',
    status: 'completed', snapshot_status: snap ? 'ready' : 'none', video_status: 'ready',
    snapshot_media_id: snap ? id + 300 : null, source_vid: 'camera-' + id,
    source_uuid: 'video-event-' + id, object_count: 0, objects: [], actions: [],
    msg_flags: {}, english: {event_types: ['QA type'], description: 'QA description for event ' + id, status: 'ready'},
    media: [...(snap ? [{id: id + 300, media_type: 'snapshot', mime_type: 'image/png',
      upload_status: 'stored', file_size: png.length, url: '/media/' + (id + 300)}] : []),
      {id: mid, media_type: 'video', mime_type: 'video/mp4', upload_status: 'stored',
        file_size: videoBytes.length, url: '/media/' + mid, original_url: state.original_url,
        viewer_url: state.viewer_url, playback: state, ...(state.playback_url ? {playback_url: state.playback_url} : {})}]};
}
function json(res, status, value) {
  res.writeHead(status, {'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store'});
  res.end(JSON.stringify(value));
}
function rangeResponse(req, res, bytes, type) {
  let start = 0, end = bytes.length - 1, partial = false;
  if (req.headers.range) {
    const match = /^bytes=(\d*)-(\d*)$/.exec(req.headers.range);
    if (!match || (!match[1] && !match[2])) {res.writeHead(416); return res.end();}
    if (match[1]) {start = +match[1]; end = match[2] ? Math.min(+match[2], end) : end;}
    else start = Math.max(0, bytes.length - +match[2]);
    if (start > end || start >= bytes.length) {res.writeHead(416); return res.end();}
    partial = true;
  }
  const headers = {'Content-Type': type, 'Content-Length': end-start+1, 'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store'};
  if (partial) headers['Content-Range'] = `bytes ${start}-${end}/${bytes.length}`;
  res.writeHead(partial ? 206 : 200, headers);
  res.end(req.method === 'HEAD' ? undefined : bytes.subarray(start, end+1));
}
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://localhost'), endpoint = url.pathname;
    let text = ''; for await (const chunk of req) text += chunk;
    let body = null; if (text) body = JSON.parse(text);
    fixture.requests.push({method: req.method, path: endpoint, query: url.search, body});
    const stateMatch = endpoint.match(/^\/api\/v1\/media\/(\d+)\/playback$/);
    if (stateMatch) {
      const mid = +stateMatch[1];
      const delay = fixture.playbackDelay.get(mid);
      if (delay) await new Promise(resolve => setTimeout(resolve, delay));
      if (req.method === 'POST') {
        assert.equal(body.retry_failed, true);
        if (!(fixture.playback.get(mid)?.retry_after_seconds > 0)) fixture.playback.set(mid, {status: 'pending'});
      }
      return json(res, 200, playback(mid));
    }
    if (/^\/media\/\d+\/play$/.test(endpoint)) return rangeResponse(req, res, videoBytes, 'video/mp4');
    const mediaMatch = endpoint.match(/^\/media\/(\d+)$/);
    if (mediaMatch) {
      if (+mediaMatch[1] < 400) {res.writeHead(500); return res.end('TEST ERROR: original video must never be loaded for playback');}
      return rangeResponse(req, res, png, 'image/png');
    }
    if (endpoint === '/api/v1/me') return json(res, 200, user);
    if (endpoint === '/api/v1/events') return json(res, 200, {events: fixture.listIds.map(event), total: fixture.listIds.length});
    const eventMatch = endpoint.match(/^\/api\/v1\/events\/(\d+)$/);
    if (eventMatch) {
      const id = +eventMatch[1], delay = fixture.eventDelay.get(id);
      if (delay) await new Promise(resolve => setTimeout(resolve, delay));
      return json(res, 200, event(id));
    }
    if (endpoint === '/api/v1/events/english') return json(res, 200, {events: (body?.event_ids || []).map(event)});
    if (endpoint === '/api/v1/dashboard/summary') return json(res, 200, {events_24h: 3, pending: 3,
      high_severity_24h: 3, incomplete: 0, queue_depth: 0, devices: {online: 1}, hourly: [], types_24h: []});
    if (endpoint === '/api/v1/sync/status') return json(res, 200, {role: 'cloud'});
    if (endpoint === '/api/v1/devices') return json(res, 200, {devices: []});
    if (endpoint === '/api/v1/tenants') return json(res, 200, {tenants: []});
    if (endpoint.startsWith('/api/')) return json(res, 200, {ok: true});
    let file = endpoint === '/' ? 'index.html' : /^\/video\/\d+$/.test(endpoint) ? 'video.html'
      : endpoint.startsWith('/static/') ? endpoint.slice(8) : endpoint.slice(1);
    const fullPath = path.resolve(ROOT, 'static', file);
    if (!fullPath.startsWith(path.join(ROOT, 'static') + path.sep) || !fs.existsSync(fullPath)) {
      res.writeHead(404); return res.end('Missing test resource: ' + file);
    }
    const type = file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html';
    res.writeHead(200, {'Content-Type': type + '; charset=utf-8', 'Cache-Control': 'no-store'});
    res.end(fs.readFileSync(fullPath));
  } catch (error) {json(res, 500, {detail: String(error)});}
});
let browser, base;
const errors = [], checks = [];
async function check(name, fn) {await fn(); checks.push(name); console.log('PASS ' + name);}
async function selected(page, id, {play = true} = {}) {
  await page.evaluate(id => openEvent(id), id);
  await page.waitForFunction(id => document.querySelector('#eventMeta')?.textContent.includes('QA description for event ' + id), id);
  if (play && id !== 103) {
    if (await page.evaluate(() => MEDIA_MODE === 'image')) await page.locator('#toShow').click();
    else await page.evaluate(() => refreshSelectedPlayback());
  }
}
async function loaded(page, selector = '#stageVid') {
  await page.waitForFunction(sel => {const v = document.querySelector(sel); return v && v.readyState >= 2 && v.videoWidth > 0;}, selector);
}
async function preserveState(page) {
  await loaded(page);
  return page.locator('#stageVid').evaluate(video => {
    video.pause(); video.currentTime = 4; video.playbackRate = 1.5;
    video.dataset.testIdentity = 'preserved';
    window.__qaVideo = video;
    return {time: video.currentTime, rate: video.playbackRate, source: video.currentSrc};
  });
}
async function assertPreserved(page, before) {
  const after = await page.locator('#stageVid').evaluate(video => ({same: video === window.__qaVideo,
    time: video.currentTime, rate: video.playbackRate, source: video.currentSrc}));
  assert.equal(after.same, true, 'Existing video DOM must survive refresh');
  assert.equal(after.rate, before.rate);
  assert.ok(Math.abs(after.time - before.time) < 0.25, 'Playback position must survive refresh');
  assert.equal(after.source, before.source, 'Refreshing signed URL must not reload an attached video');
}
async function run() {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  base = 'http://127.0.0.1:' + server.address().port;
  const browserPath = process.env.VISIONCORE_BROWSER || [
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    playwright.chromium.executablePath()
  ].find(file => fs.existsSync(file));
  browser = await playwright.chromium.launch({executablePath: browserPath, headless: true});
  const context = await browser.newContext({viewport: {width: 1440, height: 1000}, locale: 'en-US'});
  await context.route('**/*', async route => {
    if (new URL(route.request().url()).origin !== base) {errors.push('Unexpected external request'); return route.abort();}
    return route.continue();
  });
  await context.addInitScript(() => {
    // Accelerate only the two explicit timeout checks; ordinary playback and
    // every production duration/state check still use the real browser clock.
    const timer = window.setTimeout.bind(window);
    window.setTimeout = (fn, delay, ...args) => timer(fn,
      window.__fastVideoTimeout && delay === 15000 ? 80 : delay, ...args);
    const streams = [];
    window.EventSource = class {
      constructor() {streams.push(this); setTimeout(() => this.onopen?.(), 0);}
      close() {}
    };
    window.__emitSSE = value => streams.forEach(stream => stream.onmessage?.({data: JSON.stringify(value)}));
    const play = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function() {
      if (window.__rejectPlay) return Promise.reject(new DOMException('Test autoplay policy', 'NotAllowedError'));
      return play.call(this);
    };
    localStorage.setItem('visioncore.language', 'en');
  });
  const page = await context.newPage();
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(base);
  await page.locator('#shell.on').waitFor();
  await page.locator('a.nav[data-p="events"]').click();

  await check('Pending conversion displays status and never requests original HEVC', async () => {
    fixture.playback.set(301, {status: 'processing', retry_after_seconds: 2});
    await selected(page, 101);
    await page.waitForFunction(() => document.querySelector('#playbackMessage')?.textContent.trim());
    assert.equal(await page.locator('#stageVid').getAttribute('src'), null);
    assert.ok(!fixture.requests.some(r => r.path === '/media/301'), 'Original HEVC must not be sent to the player');
  });
  await check('Pending becomes ready and attaches only the compatible URL', async () => {
    fixture.playback.set(301, {status: 'ready'});
    await page.evaluate(() => __emitSSE({type: 'video.playback.ready', data: {event_id: 101, media_id: 301}}));
    await loaded(page);
    assert.ok((await page.locator('#stageVid').getAttribute('src')).startsWith('/media/301/play'));
    assert.ok(!fixture.requests.some(r => r.path === '/media/301'));
  });
  await check('Other event SSE preserves video DOM, current time, rate and media mode', async () => {
    const before = await preserveState(page);
    const calls = fixture.requests.filter(r => r.path === '/api/v1/events').length;
    await page.evaluate(() => __emitSSE({type: 'event.updated', data: {event_id: 102}}));
    await page.waitForTimeout(1300);
    assert.ok(fixture.requests.filter(r => r.path === '/api/v1/events').length > calls, 'SSE must run real list refresh');
    await assertPreserved(page, before);
    assert.match(await page.locator('#toShow').textContent(), /image/i);
  });
  await check('Same event update and fresh signed URLs preserve playback', async () => {
    const before = await preserveState(page);
    await page.evaluate(() => __emitSSE({type: 'event.updated', data: {event_id: 101}}));
    await page.waitForTimeout(1300);
    await assertPreserved(page, before);
  });
  await check('Selected video outside the latest event page survives incoming-event SSE', async () => {
    const before = await preserveState(page);
    fixture.listIds = [102,103];
    await page.evaluate(() => __emitSSE({type: 'event.created', data: {event_id: 999}}));
    await page.waitForTimeout(1300);
    assert.equal(await page.evaluate(() => SEL), 101);
    assert.match(await page.locator('#eventMeta').textContent(), /QA description for event 101/);
    await assertPreserved(page, before);
  });
  await check('An explicit filter refresh may select the first matching event', async () => {
    await page.evaluate(() => loadEvents(false));
    await page.waitForFunction(() => document.querySelector('#eventMeta')?.textContent.includes('QA description for event 102'));
    assert.equal(await page.evaluate(() => SEL), 102);
    fixture.listIds = [101,102,103];
    await page.evaluate(() => loadEvents(false));
    await selected(page, 101);
  });
  await check('Language switching preserves playback state', async () => {
    const before = await preserveState(page);
    await page.evaluate(() => VisionI18n.setLanguage('zh-Hant'));
    await assertPreserved(page, before);
    await page.evaluate(() => VisionI18n.setLanguage('en'));
    await assertPreserved(page, before);
  });
  await check('Fast A/B selection ignores stale event A detail response', async () => {
    fixture.eventDelay.set(101, 650);
    await page.evaluate(() => {openEvent(101); setTimeout(() => openEvent(102), 20);});
    await page.waitForFunction(() => document.querySelector('#eventMeta')?.textContent.includes('QA description for event 102'));
    await page.waitForTimeout(900);
    assert.match(await page.locator('#eventMeta').textContent(), /QA description for event 102/);
    assert.doesNotMatch(await page.locator('#eventMeta').textContent(), /QA description for event 101/);
    fixture.eventDelay.delete(101);
  });
  await check('Video-only event uses the compatible path without needing an image toggle', async () => {
    await selected(page, 103);
    await loaded(page);
    assert.ok((await page.locator('#stageVid').getAttribute('src')).startsWith('/media/303/play'));
    assert.equal(await page.locator('#toShow').count(), 0);
  });
  await check('Autoplay rejection has a visible manual play action', async () => {
    await page.evaluate(() => {window.__rejectPlay = true;});
    await selected(page, 102);
    await page.locator('#playbackResume').waitFor({state: 'visible'});
    assert.match(await page.locator('#playbackMessage').textContent(), /play|click|browser/i);
    await page.evaluate(() => {window.__rejectPlay = false;});
    await page.locator('#playbackResume').click();
    await page.waitForFunction(() => !document.querySelector('#stageVid').paused);
  });
  await check('Decode failure is visible instead of an unresponsive black player', async () => {
    await page.locator('#stageVid').evaluate(video => {
      video.pause(); Object.defineProperty(video, 'error', {configurable: true, value: {code: 3}});
      video.dispatchEvent(new Event('error'));
    });
    const text = await page.locator('#playbackMessage').textContent();
    assert.match(text, /decode|play|format|error|failed/i);
    await page.locator('#playbackMessage').waitFor({state: 'visible'});
  });
  await check('Stalled playback times out with a visible retry instead of waiting indefinitely', async () => {
    await selected(page, 103); await loaded(page);
    await page.locator('#stageVid').evaluate(video => video.pause());
    await page.waitForTimeout(250);
    await page.evaluate(() => {
      window.__fastVideoTimeout = true;
      document.querySelector('#stageVid').dispatchEvent(new Event('stalled'));
    });
    await page.waitForFunction(() => /too long|timed out|timeout/i.test(document.querySelector('#playbackMessage')?.textContent));
    await page.locator('#playbackRetry').waitFor({state: 'visible'});
    await page.evaluate(() => {window.__fastVideoTimeout = false;});
  });
  await check('Playback status request timeout gives a visible recovery action', async () => {
    fixture.playback.set(301, {status: 'processing'}); fixture.playbackDelay.set(301, 600);
    await page.evaluate(() => {window.__fastVideoTimeout = true;});
    await selected(page, 101);
    await page.waitForFunction(() => /timed out|timeout/i.test(document.querySelector('#playbackMessage')?.textContent));
    await page.locator('#playbackRetry').waitFor({state: 'visible'});
    assert.equal(await page.locator('#stageVid').getAttribute('src'), null);
    await page.evaluate(() => {window.__fastVideoTimeout = false;});
    fixture.playbackDelay.delete(301);
  });
  await check('Failed conversion respects retry cooldown and retains original download', async () => {
    fixture.playback.set(301, {status: 'failed', reason: 'conversion_failed', retry_after_seconds: 299});
    await selected(page, 101);
    await page.locator('#playbackRetry').waitFor({state: 'visible'});
    assert.equal(await page.locator('#playbackRetry').isDisabled(), true);
    const original = new URL(await page.locator('#videoDownload').getAttribute('href'), base);
    assert.equal(original.pathname, '/media/301'); assert.equal(original.searchParams.get('download'), '1');
    const before = fixture.requests.filter(r => r.method === 'POST' && r.path === '/api/v1/media/301/playback').length;
    await page.evaluate(() => retryVideoPlayback());
    assert.equal(fixture.requests.filter(r => r.method === 'POST' && r.path === '/api/v1/media/301/playback').length, before);
    fixture.playback.set(301, {status: 'failed', reason: 'conversion_failed', retry_after_seconds: 0});
    await page.evaluate(() => refreshSelectedPlayback());
    await page.waitForFunction(() => !document.querySelector('#playbackRetry').disabled);
    await page.locator('#playbackRetry').click();
    await page.waitForTimeout(200);
    assert.equal(fixture.requests.filter(r => r.method === 'POST' && r.path === '/api/v1/media/301/playback').length, before + 1);
  });
  await check('New-tab viewer waits for compatible playback and never loads original HEVC', async () => {
    fixture.playback.set(302, {status: 'processing', retry_after_seconds: 2});
    const viewer = await context.newPage(); viewer.on('pageerror', error => errors.push(error.message));
    await viewer.goto(base + '/video/302?t=1&e=9999999999&s=fixture');
    await viewer.locator('#viewerMessage').waitFor({state: 'visible'});
    assert.equal(await viewer.locator('#viewerVideo').getAttribute('src'), null);
    fixture.playback.set(302, {status: 'ready'});
    await loaded(viewer, '#viewerVideo');
    assert.ok((await viewer.locator('#viewerVideo').getAttribute('src')).startsWith('/media/302/play'));
    assert.ok(!fixture.requests.some(r => r.path === '/media/302'));
    await viewer.close();
  });
  await check('Compatible viewer decodes actual frames and plays completely to the end', async () => {
    fixture.playback.set(303, {status: 'ready'});
    const viewer = await context.newPage(); viewer.on('pageerror', error => errors.push(error.message));
    await viewer.goto(base + '/video/303'); await loaded(viewer, '#viewerVideo');
    const result = await viewer.locator('#viewerVideo').evaluate(async video => {
      video.muted = true; video.playbackRate = 2; let frames = 0;
      if (video.requestVideoFrameCallback) {const count = () => {frames++; if (!video.ended) video.requestVideoFrameCallback(count);}; video.requestVideoFrameCallback(count);}
      await video.play();
      await new Promise((resolve, reject) => {
        const timeout = setTimeout(() => reject(new Error('Video did not play to the end')), 25000);
        video.addEventListener('ended', () => {clearTimeout(timeout); resolve();}, {once: true});
        video.addEventListener('error', () => {clearTimeout(timeout); reject(new Error('Video decode error'));}, {once: true});
      });
      return {ended: video.ended, duration: video.duration, position: video.currentTime,
        width: video.videoWidth, height: video.videoHeight, frames, error: video.error?.code || null};
    });
    assert.equal(result.ended, true); assert.equal(result.error, null);
    assert.ok(result.width > 0 && result.height > 0 && result.frames > 10);
    assert.ok(Math.abs(result.position - result.duration) < 0.1);
    await viewer.close();
  });
  assert.ok(!fixture.requests.some(r => /^\/media\/30\d$/.test(r.path)), 'No original video playback requests');
  assert.deepEqual(errors, [], 'No browser or external-request errors');
  console.log(JSON.stringify({browser: browser.version(), checks: checks.length,
    videoDurationTested: true, externalRequests: 0}, null, 2));
}
run().catch(error => {console.error(error); process.exitCode = 1;}).finally(async () => {
  if (browser) await browser.close(); await new Promise(resolve => server.close(resolve));
});
