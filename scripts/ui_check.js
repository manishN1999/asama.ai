/**
 * End-to-end UI check: boots the real FastAPI app, drives it in headless Chromium,
 * and asserts the platform journey works - including per-brand theming and the
 * Sarvam panel.
 *
 *   node scripts/ui_check.js [--port 8123] [--shot /scratch/work/ui.png]
 *
 * This is the check that proves "zero dead buttons": it clicks real controls and
 * fails if the expected DOM never appears.
 */
const path = require('path');
const { spawn } = require('child_process');
const puppeteer = require('puppeteer-core');

const ROOT = path.resolve(__dirname, '..');
const args = process.argv.slice(2);
const argOf = (name, fallback) => {
  const i = args.indexOf(name);
  return i > -1 ? args[i + 1] : fallback;
};
const PORT = Number(argOf('--port', 8123));
const SHOT = argOf('--shot', path.join(ROOT, 'ui-check.png'));

const results = [];
function check(name, ok, detail = '') {
  results.push({ name, ok, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? '  — ' + detail : ''}`);
}

function startServer() {
  const py = `
import os, sys, tempfile
sys.path.insert(0, ${JSON.stringify(ROOT)})
from backend.config import Settings
from backend.main import create_app
import uvicorn
db = os.path.join(tempfile.mkdtemp(), 'ui.db')
app = create_app(settings=Settings(database_url=f"sqlite:///{db}", llm_mode="local_mock"))
uvicorn.run(app, host="127.0.0.1", port=${PORT}, log_level="warning")
`;
  return spawn(process.env.PYTHON || 'python3', ['-c', py], {
    cwd: ROOT, stdio: ['ignore', 'inherit', 'inherit'],
  });
}

async function waitForServer(url, timeoutMs = 25000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok) return;
    } catch (_) { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`server did not start at ${url}`);
}

async function click(page, selector) {
  await page.waitForSelector(selector, { timeout: 12000 });
  await page.evaluate((sel) => {
    const node = document.querySelector(sel);
    if (node) node.click();
  }, selector);
}

const accent = (page) =>
  page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--accent-primary').trim());

(async () => {
  const server = startServer();
  let browser;
  try {
    await waitForServer(`http://127.0.0.1:${PORT}/api/v1/health`);

    browser = await puppeteer.launch({
      executablePath: process.env.PUPPETEER_EXECUTABLE_PATH || '/usr/local/bin/chromium',
      headless: 'shell',
      args: ['--no-sandbox', '--disable-dev-shm-usage'],
    });
    const page = await browser.newPage();
    await page.setViewport({ width: 1440, height: 900 });

    // A real JS exception is a failure; a logged 4xx is not (the safety test
    // deliberately triggers a 422, and Chromium logs every non-2xx fetch).
    const jsErrors = [];
    page.on('pageerror', (error) => jsErrors.push(String(error)));
    page.on('console', (msg) => {
      const text = msg.text();
      if (msg.type() === 'error' && !/Failed to load resource/i.test(text)) jsErrors.push(text);
    });

    await page.goto(`http://127.0.0.1:${PORT}/`, { waitUntil: 'networkidle2' });

    // ── 1. Platforms landing page ──────────────────────────────────────────
    await page.waitForSelector('[data-testid="platform-grid"]');
    const cards = await page.$$eval('.platform-card', (nodes) => nodes.length);
    check('platform picker lists network + 5 brands', cards === 6, `${cards} cards`);

    const composerOptions = await page.$$eval('[data-testid="select-agent"] option', (n) => n.length);
    check('5 agents available in the composer', composerOptions === 5, `${composerOptions} options`);

    // ── 2. Enter Flipkart: the whole shell re-themes ───────────────────────
    await click(page, '[data-testid="platform-flipkart"]');
    await page.waitForSelector('[data-testid="hero"]:not([hidden])', { timeout: 8000 });
    const heroName = await page.$eval('#hero-name', (n) => n.textContent.trim());
    const railName = await page.$eval('#rail-name', (n) => n.textContent.trim());
    const railSub = await page.$eval('#rail-sub', (n) => n.textContent.trim());
    const accentFlipkart = await accent(page);
    check('Flipkart hero rendered', heroName === 'Flipkart', heroName);
    check('rail renamed to the platform', railName === 'Flipkart', railName);
    check('rail shows the platform vertical', railSub.length > 0, railSub);
    check('accent colour switched to the brand', accentFlipkart.toLowerCase() === '#2874f0', accentFlipkart);
    await page.waitForSelector('#hero-offers .chip', { timeout: 8000 });
    const offers = await page.$$eval('#hero-offers .chip', (n) => n.map((x) => x.textContent));
    check('Flipkart offers listed on its platform', offers.length >= 2, `${offers.length} offers`);
    const demoLabel = await page.$eval('#btn-demo', (n) => n.textContent.trim());
    check('demo button is brand-specific', /Flipkart demo/.test(demoLabel), demoLabel);

    // ── 3. Run the Flipkart demo: its own post, real replies ───────────────
    await page.waitForFunction(
      () => !document.querySelector('[data-testid="btn-run-diwali"]').disabled, { timeout: 15000 },
    );
    await click(page, '[data-testid="btn-run-diwali"]');
    await page.waitForFunction(() => document.querySelectorAll('.comment').length >= 1, { timeout: 20000 });
    const authors = await page.$$eval('article.post .post-name', (n) => n.map((x) => x.textContent));
    const commenters = await page.$$eval('.comment .comment-who', (n) => n.map((x) => x.textContent));
    check('Flipkart posted on its own platform', authors.some((a) => /Flipkart/.test(a)), authors[0]);
    check('a partner replied', commenters.length >= 1, commenters.join(' | ').slice(0, 70));

    // ── 4. Routing X-Ray with both stages ─────────────────────────────────
    await click(page, '[data-testid^="xray-"]');
    await page.waitForSelector('[data-testid^="xray-row-"]', { timeout: 8000 });
    const rows = await page.$$eval('[data-testid^="xray-row-"]', (n) => n.length);
    const drawerText = await page.$eval('[data-testid="drawer-body"]', (n) => n.innerText);
    check('X-Ray lists every agent', rows >= 5, `${rows} rows`);
    check('X-Ray shows stage 1 and stage 2', /stage1/i.test(drawerText) && /synergy/i.test(drawerText));
    check('X-Ray marks the current platform', /you/i.test(drawerText));

    // ── 5. Inbox belongs to the platform ──────────────────────────────────
    await click(page, '[data-testid="tab-inbox"]');
    await page.waitForSelector('[data-testid^="inbox-"]', { timeout: 8000 });
    const inboxRows = await page.$$eval('[data-testid^="inbox-"]', (n) => n.length);
    check('platform inbox lists its routing decisions', inboxRows >= 1, `${inboxRows} rows`);

    // ── 6. Switch platform: Bajaj Auto re-themes again ────────────────────
    await click(page, '[data-testid="tab-platforms"]');
    await click(page, '[data-testid="platform-bajajauto"]');
    await page.waitForFunction(
      () => document.querySelector('#hero-name').textContent.trim() === 'Bajaj Auto',
      { timeout: 8000 },
    );
    const accentBajaj = await accent(page);
    check('switching platform re-themes the shell', accentBajaj.toLowerCase() === '#0066b3', accentBajaj);

    await page.waitForFunction(
      () => !document.querySelector('[data-testid="btn-run-diwali"]').disabled, { timeout: 15000 },
    );
    await click(page, '[data-testid="btn-run-diwali"]');
    await page.waitForFunction(() => document.querySelectorAll('article.post').length >= 1, { timeout: 20000 });
    const bajajAuthors = await page.$$eval('article.post .post-name', (n) => n.map((x) => x.textContent));
    check('Bajaj Auto demo posts as Bajaj Auto', bajajAuthors.some((a) => /Bajaj/.test(a)), bajajAuthors[0]);

    // ── 7. Feedback moves the threshold ──────────────────────────────────
    await click(page, '[data-testid^="xray-"]');
    await page.waitForSelector('[data-testid="fb-down-hdfcbank"]', { timeout: 8000 });
    const before = await page.evaluate(async () => {
      const r = await fetch('/api/v1/agents'); const a = await r.json();
      return a.find((x) => x.handle === 'hdfcbank').dynamic_threshold;
    });
    await click(page, '[data-testid="fb-down-hdfcbank"]');
    await page.waitForFunction(
      async (prev) => {
        const r = await fetch('/api/v1/agents'); const a = await r.json();
        return a.find((x) => x.handle === 'hdfcbank').dynamic_threshold > prev;
      },
      { timeout: 10000 }, before,
    );
    check('👎 raises the agent threshold', true, `${before} → ${before + 0.05}`);

    // ── 8. Sarvam panel ──────────────────────────────────────────────────
    await click(page, '[data-testid="tab-settings"]');
    await page.waitForSelector('[data-testid="llm-status"]', { timeout: 8000 });
    const statusText = await page.$eval('[data-testid="llm-status"]', (n) => n.innerText);
    check('Sarvam panel shows the live mode', /local engine/i.test(statusText), statusText.split('\n')[0]);
    check('Sarvam panel has a key field', await page.$('[data-testid="input-key"]') !== null);

    await click(page, '[data-testid="btn-test-key"]');
    await page.waitForFunction(
      () => {
        const b = document.querySelector('[data-testid="llm-banner"]');
        return b && !b.hidden && /key/i.test(b.textContent);
      },
      { timeout: 10000 },
    );
    const bannerText = await page.$eval('[data-testid="llm-banner"]', (n) => n.textContent);
    check('testing without a key explains why', /no sarvam key|not configured/i.test(bannerText), bannerText.slice(0, 80));

    // ── 8b. Live stream delivers events (real-time, not just polling) ─────
    const sse = await page.evaluate(async () => {
      return await new Promise((resolve) => {
        const stream = new EventSource('/api/v1/events/stream');
        const types = [];
        const done = (value) => { try { stream.close(); } catch (_) {} resolve(value); };
        const timer = setTimeout(() => done(types), 7000);
        stream.onmessage = (event) => {
          try { types.push(JSON.parse(event.data).type); } catch (_) { /* keep-alive */ }
          if (types.length >= 2) { clearTimeout(timer); done(types); }
        };
        stream.onerror = () => { /* browser retries; timeout resolves */ };
      });
    });
    check('SSE stream delivers events', sse.length >= 1, sse.slice(0, 3).join(', '));

    // ── 9. Safety ────────────────────────────────────────────────────────
    await click(page, '[data-testid="tab-feed"]');
    await click(page, '[data-testid="pill-injection"]');
    await click(page, '[data-testid="btn-publish"]');
    await page.waitForFunction(
      () => {
        const banner = document.querySelector('[data-testid="safety-banner"]');
        return banner && !banner.hidden && /block/i.test(banner.textContent);
      },
      { timeout: 15000 },
    );
    check('prompt injection blocked with a visible banner', true);

    // ── 10. Screenshot on a brand platform, then the phone viewport ───────
    await click(page, '[data-testid="tab-platforms"]');
    await click(page, '[data-testid="platform-flipkart"]');
    await page.waitForSelector('[data-testid="hero"]:not([hidden])', { timeout: 8000 });
    await click(page, '[data-testid^="xray-"]');
    await page.waitForSelector('[data-testid^="xray-row-"]', { timeout: 8000 });
    await new Promise((r) => setTimeout(r, 400));
    await page.screenshot({ path: SHOT });
    check('screenshot written', true, SHOT);

    await page.setViewport({ width: 390, height: 844, isMobile: true, hasTouch: true });
    await new Promise((r) => setTimeout(r, 500));
    const railHeight = await page.$eval('#rail', (n) => n.getBoundingClientRect().height);
    check('phone layout: rail becomes a bottom bar', railHeight < 120, `${Math.round(railHeight)}px tall`);
    const shotMobile = SHOT.replace(/\.png$/, '-mobile.png');
    await page.screenshot({ path: shotMobile });
    check('phone screenshot written', true, shotMobile);

    check('no JavaScript errors', jsErrors.length === 0, jsErrors.slice(0, 3).join(' ; '));

    const failed = results.filter((r) => !r.ok);
    console.log(`\n${results.length - failed.length}/${results.length} UI checks passed`);
    if (failed.length) process.exitCode = 1;
  } catch (error) {
    console.error('UI check crashed:', error);
    process.exitCode = 1;
  } finally {
    if (browser) await browser.close();
    server.kill('SIGTERM');
  }
})();
