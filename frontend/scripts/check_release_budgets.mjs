/** Enforce the reproducible R10 bundle and local navigation budgets. */
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const repositoryRoot = resolve(frontendRoot, '..');
const budgets = JSON.parse(readFileSync(join(repositoryRoot, 'config', 'release-budgets.json'), 'utf8'));
const assetsRoot = join(frontendRoot, 'dist', 'assets');
const indexPath = join(frontendRoot, 'dist', 'index.html');
const smokePath = join(frontendRoot, '.smoke', 'report.json');
const requireSmoke = process.argv.includes('--require-smoke');
const skipTimings = process.env.FORJA_RELEASE_BUDGET_SKIP_TIMINGS === '1';
const failures = [];

if (!existsSync(indexPath) || !existsSync(assetsRoot)) {
  throw new Error('frontend/dist no existe; ejecuta npm run build antes del presupuesto');
}

const files = readdirSync(assetsRoot, { withFileTypes: true })
  .filter((entry) => entry.isFile())
  .map((entry) => ({ name: entry.name, bytes: readFileSync(join(assetsRoot, entry.name)).byteLength }));
const index = readFileSync(indexPath, 'utf8');
const entryMatch = index.match(/<script[^>]+src="\/assets\/([^"]+\.js)"/);
if (!entryMatch) throw new Error('no se pudo identificar el entry JS de dist/index.html');

const js = files.filter((item) => item.name.endsWith('.js'));
const css = files.filter((item) => item.name.endsWith('.css'));
const entry = js.find((item) => item.name === entryMatch[1]);
if (!entry) throw new Error(`el entry ${entryMatch[1]} no existe en dist/assets`);
const lazy = js.filter((item) => item.name !== entry.name);
const metrics = {
  entry_js_bytes: entry.bytes,
  largest_lazy_js_bytes: Math.max(0, ...lazy.map((item) => item.bytes)),
  total_js_bytes: js.reduce((total, item) => total + item.bytes, 0),
  total_css_bytes: css.reduce((total, item) => total + item.bytes, 0),
};

for (const [name, value] of Object.entries(metrics)) {
  const limit = budgets.frontend[name];
  if (value > limit) failures.push(`${name}: ${value} > ${limit}`);
}

let smoke = null;
if (existsSync(smokePath)) {
  smoke = JSON.parse(readFileSync(smokePath, 'utf8'));
  if (!skipTimings) {
    const initial = smoke.timings_ms?.initial_navigation;
    if (typeof initial === 'number' && initial > budgets.frontend.initial_navigation_ms) {
      failures.push(`initial_navigation_ms: ${initial} > ${budgets.frontend.initial_navigation_ms}`);
    }
    for (const [name, value] of Object.entries(smoke.timings_ms ?? {})) {
      if (name === 'initial_navigation' || typeof value !== 'number') continue;
      if (value > budgets.frontend.area_navigation_ms) {
        failures.push(`${name}: ${value} > ${budgets.frontend.area_navigation_ms}`);
      }
    }
  }
} else if (requireSmoke) {
  failures.push('falta frontend/.smoke/report.json');
}

const report = {
  schema: 'forja-release-budget-report/1',
  version: budgets.version,
  metrics,
  smoke_timings_ms: smoke?.timings_ms ?? null,
  smoke_timings_enforced: !skipTimings,
  failures,
};
console.log(JSON.stringify(report, null, 2));
if (failures.length > 0) process.exitCode = 1;
