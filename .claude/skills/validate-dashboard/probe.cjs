// Loads Streamlit pages in headless Chromium (Playwright for Node) and prints one JSON object per page.
// Read-only: it only navigates and reads the DOM.
//   node probe.cjs http://127.0.0.1:8501/ http://127.0.0.1:8501/Overview ...
// Env: FW_SCREENSHOT_DIR (optional) saves a PNG per page.
const { chromium } = require('playwright');

const RENDER_TIMEOUT = 45000;

async function probe(page, url) {
  const consoleErrors = [];
  page.removeAllListeners('console');
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 200)); });
  const resp = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: RENDER_TIMEOUT });
  await page.waitForSelector('[data-testid="stApp"]', { timeout: RENDER_TIMEOUT });
  // Wait until Streamlit has finished running the script: no running indicator, no skeleton, and the
  // rendered text and element count unchanged for 3 consecutive polls (1 s apart).
  let last = '', stable = 0;
  const deadline = Date.now() + RENDER_TIMEOUT;
  while (Date.now() < deadline && stable < 3) {
    await page.waitForTimeout(1000);
    const sig = await page.evaluate(() => {
      const busy = document.querySelector('[data-testid="stStatusWidget"], [data-testid="stSkeleton"], [data-testid="stSpinner"]');
      const main = document.querySelector('[data-testid="stMain"], section.main, [data-testid="stAppViewContainer"]');
      if (busy || !main) return null;
      return `${main.innerText.length}:${main.querySelectorAll('*').length}`;
    });
    stable = sig && sig === last && sig.split(':')[0] !== '0' ? stable + 1 : 0;
    last = sig;
  }
  return page.evaluate(() => {
    const q = (s) => Array.from(document.querySelectorAll(s));
    const main = document.querySelector('[data-testid="stMain"], section.main, [data-testid="stAppViewContainer"]');
    const text = main ? main.innerText : document.body.innerText;
    const charts = q('[data-testid="stPlotlyChart"], [data-testid="stVegaLiteChart"], [data-testid="stArrowVegaLiteChart"], [data-testid="stDeckGlJsonChart"], [data-testid="stPyplot"], .js-plotly-plot, [data-testid="stDataFrame"], [data-testid="stTable"]');
    return {
      title: document.title,
      exceptions: q('[data-testid="stException"]').map((e) => e.innerText.slice(0, 300)),
      errors: q('[data-testid="stAlertContentError"], [data-testid="stNotificationContentError"]').map((e) => e.innerText.slice(0, 300)),
      traceback: /Traceback \(most recent call last\)/.test(text),
      charts: charts.length,
      chartsWithData: charts.filter((c) => c.querySelector('svg path, canvas, [role="gridcell"], td')).length,
      emptyStates: q('[data-testid="stAlertContentInfo"], [data-testid="stCaptionContainer"], [data-testid="stEmpty"]')
        .map((e) => e.innerText.replace(/\s+/g, ' ').replace(/^info /, '').slice(0, 160)).filter((t) => /no data|nothing yet|empty|no .* yet|sem dados/i.test(t)),
      // fw.ui.as_of() prints "<label> as of: <dd Mon YYYY, HH:MM> (São Paulo)" or "<label>: no data yet";
      // some pages use another label (e.g. "Last run started"), so the timestamp shape is accepted too.
      dataAsOf: (text.match(/[^\n]*\bas of\b[^\n]*/i) || text.match(/[^\n]*\d{2} \w{3} \d{4}, \d{2}:\d{2} \(São Paulo\)[^\n]*/) || [null])[0],
      text: text.slice(0, 20000),
    };
  }).then((r) => ({ url, status: resp ? resp.status() : null, consoleErrors, ...r }));
}

(async () => {
  const urls = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await (await browser.newContext({ viewport: { width: 1400, height: 1000 } })).newPage();
  for (const url of urls) {
    let out;
    try {
      out = await probe(page, url);
      if (process.env.FW_SCREENSHOT_DIR) {
        const name = (new URL(url).pathname.replace(/\W+/g, '_') || '_root').replace(/^_+$/, 'root');
        await page.screenshot({ path: `${process.env.FW_SCREENSHOT_DIR}/${name}.png`, fullPage: true });
      }
    } catch (e) {
      out = { url, fatal: String(e && e.message || e).split('\n')[0].slice(0, 300) };
    }
    process.stdout.write(JSON.stringify(out) + '\n');
  }
  await browser.close();
})();
