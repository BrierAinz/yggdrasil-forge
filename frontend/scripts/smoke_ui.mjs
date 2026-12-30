/**
 * Aceptación visual R10 contra la aplicación real.
 *
 * Recorre las cinco áreas del shell remasterizado, ejecuta interacciones
 * representativas y captura escritorio + móvil. No modifica decisiones ni
 * datos productivos: la orden de Taller se abre y se cancela sin enviarse.
 */
import { chromium } from 'playwright';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const APP_URL = process.env.FORJA_UI_URL ?? 'http://127.0.0.1:5173';
const OUTPUT_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', '.smoke');
const STRICT_DATA = process.env.FORJA_SMOKE_STRICT_DATA === '1';
const READY_TIMEOUT_MS = Number(process.env.FORJA_SMOKE_READY_TIMEOUT_MS ?? 8_000);
const AREAS = ['Crear', 'Taller', 'Biblioteca', 'Operaciones', 'Ajustes', 'Demo CPU'];

const IGNORED_CONSOLE = [
  /favicon/i,
  /Download the React DevTools/i,
  /Failed to load resource/i,
  /ERR_CONNECTION_REFUSED/i,
];

const slug = (value) => value
  .normalize('NFD')
  .replace(/[\u0300-\u036f]/g, '')
  .replace(/[^a-zA-Z0-9_-]+/g, '_');

const isIgnoredConsole = (text) => IGNORED_CONSOLE.some((pattern) => pattern.test(text));

async function errorBoundaryText(page) {
  const alert = page.locator('.error-boundary[role="alert"]');
  if ((await alert.count()) === 0) return null;
  return (await alert.first().innerText()).replace(/\s+/g, ' ').trim().slice(0, 180);
}

async function assertPageHealthy(page, label, failures) {
  const emptyRoot = await page.evaluate(
    () => (document.querySelector('#root')?.children.length ?? 0) === 0,
  );
  if (emptyRoot) failures.push(`${label}: #root quedó vacío`);
  const boundary = await errorBoundaryText(page);
  if (boundary) failures.push(`${label}: ErrorBoundary mostró: ${boundary}`);
}

async function navigateArea(page, name, { waitForGallery = true } = {}) {
  const button = page.locator('nav.command-nav').getByRole('button').filter({ hasText: name });
  await button.waitFor({ state: 'visible', timeout: READY_TIMEOUT_MS });
  await button.click({ timeout: READY_TIMEOUT_MS });
  await page.waitForTimeout(350);
  const current = await button.getAttribute('aria-current');
  if (current !== 'page') throw new Error(`${name} no quedó marcada como área activa`);

  if ((name === 'Crear' && waitForGallery) || (name === 'Biblioteca' && waitForGallery)) {
    await page.locator('.gallery-card, .gallery-grid, .empty').first().waitFor();
    await page.locator('.skeleton-card').first().waitFor({
      state: 'hidden',
      timeout: READY_TIMEOUT_MS,
    });
  } else if (name === 'Taller') {
    await page.locator('.atelier-layout, .atelier-empty, .atelier-notice').first().waitFor();
  } else if (name === 'Operaciones') {
    await page.getByRole('heading', { name: /Vigía del sistema/i }).waitFor();
    await page.waitForFunction(() => {
      const queueState = document.querySelector('.empty--queue');
      return !queueState?.textContent?.includes('Cargando cola');
    }, undefined, { timeout: READY_TIMEOUT_MS });
  } else if (name === 'Ajustes') {
    await page.getByRole('heading', { name: /Centro de Seguridad/i }).waitFor();
  }
}

async function captureAreas(page, prefix, failures, timings) {
  const nav = page.locator('nav.command-nav[aria-label="Áreas principales"]');
  await nav.waitFor();
  const buttons = nav.getByRole('button');
  if ((await buttons.count()) !== AREAS.length) {
    failures.push(`${prefix}: se esperaban ${AREAS.length} áreas y aparecieron ${await buttons.count()}`);
  }

  for (const [index, area] of AREAS.entries()) {
    const started = performance.now();
    await navigateArea(page, area);
    timings[`${prefix}.${area}`] = Math.round(performance.now() - started);
    await assertPageHealthy(page, `${prefix}/${area}`, failures);
    await page.screenshot({
      path: join(OUTPUT_DIR, `${prefix}-${String(index + 1).padStart(2, '0')}-${slug(area)}.png`),
      fullPage: true,
    });
    console.log(`  ✓ ${prefix}/${area}`);
  }
}

async function runInteraction(page, scene, failures, skipped) {
  const before = failures.length;
  let reason = null;
  try {
    reason = await scene.run();
  } catch (error) {
    failures.push(`${scene.name}: ${error.message}`);
  }
  await page.waitForTimeout(150);
  await assertPageHealthy(page, scene.name, failures);
  if (reason) skipped.push(`${scene.name}: ${reason}`);
  const mark = failures.length > before ? '✗' : reason ? '–' : '✓';
  console.log(`  ${mark} ${scene.name}${reason ? ` (${reason})` : ''}`);
}

async function main() {
  mkdirSync(OUTPUT_DIR, { recursive: true });
  const failures = [];
  const skipped = [];
  const timings = {};
  let browser;

  try {
    browser = await chromium.launch({ channel: 'chrome', headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    page.setDefaultTimeout(READY_TIMEOUT_MS);
    page.setDefaultNavigationTimeout(20_000);
    page.on('pageerror', (error) => failures.push(`pageerror: ${error.message}`));
    page.on('console', (message) => {
      if (message.type() === 'error' && !isIgnoredConsole(message.text())) {
        failures.push(`console.error: ${message.text()}`);
      }
    });

    const navigationStarted = performance.now();
    await page.goto(APP_URL, { waitUntil: 'domcontentloaded' });
    await page.locator('#root > .app').waitFor();
    timings.initial_navigation = Math.round(performance.now() - navigationStarted);

    console.log('\n  áreas:');
    await captureAreas(page, 'desktop', failures, timings);

    const libraryTab = async (name) => {
      // Workflows has its own readiness assertion below; do not couple it to
      // an unrelated gallery request that may still be loading on cold CI.
      await navigateArea(page, 'Biblioteca', { waitForGallery: name !== 'Workflows' });
      await page.getByRole('tab', { name, exact: true }).click();
      await page.waitForTimeout(250);
    };

    const scenes = [
      {
        name: 'abrir y cancelar una orden de Taller',
        async run() {
          await navigateArea(page, 'Taller');
          await page.getByRole('button', { name: 'Importar arte', exact: true }).click();
          await page.getByRole('heading', { name: /Registrar e iniciar diseño/i }).waitFor();
          await page.screenshot({ path: join(OUTPUT_DIR, 'interaction-atelier-order.png'), fullPage: true });
          await page.getByRole('button', { name: 'Cancelar', exact: true }).click();
          return null;
        },
      },
      {
        name: 'escribir en el prompt',
        async run() {
          await navigateArea(page, 'Crear', { waitForGallery: false });
          const prompt = page.getByPlaceholder(/describe lo que quieres/i);
          if ((await prompt.count()) === 0) return 'textarea no disponible';
          await prompt.fill('un lobo rúnico en un bosque de pinos');
          return null;
        },
      },
      {
        name: 'abrir el lightbox de la primera imagen',
        async run() {
          await libraryTab('Galería');
          const card = page.locator('.gallery-card').first();
          try { await card.waitFor({ timeout: 5_000 }); } catch { return 'galería sin imágenes'; }
          await card.click();
          await page.waitForTimeout(350);
          await page.keyboard.press('Escape');
          return null;
        },
      },
      {
        name: 'buscar y limpiar la galería',
        async run() {
          await libraryTab('Galería');
          const search = page.getByPlaceholder(/buscar por prompt/i);
          await search.fill('lobo');
          await page.waitForTimeout(400);
          await search.fill('');
          return null;
        },
      },
      {
        name: 'filtrar la galería por personaje',
        async run() {
          await libraryTab('Galería');
          const filter = page.getByRole('combobox', { name: /filtrar por personaje/i });
          if ((await filter.count()) === 0) return 'sin personajes disponibles';
          const values = (await filter.locator('option').all()).length;
          if (values < 2) return 'selector sin personajes';
          await filter.selectOption({ index: 1 });
          await page.waitForTimeout(350);
          await filter.selectOption('');
          return null;
        },
      },
      {
        name: 'abrir Canvas y volver a Resultados',
        async run() {
          await navigateArea(page, 'Crear', { waitForGallery: false });
          await page.getByRole('tab', { name: 'Canvas', exact: true }).click();
          await page.locator('canvas, .dropzone').first().waitFor();
          await page.getByRole('tab', { name: 'Resultados', exact: true }).click();
          return null;
        },
      },
      {
        name: 'recorrer workflows disponibles',
        async run() {
          await libraryTab('Workflows');
          const selector = page.locator('.workflow-select select');
          try { await selector.waitFor({ timeout: 5_000 }); } catch { return 'sin selector de workflows'; }
          const values = (await Promise.all(
            (await selector.locator('option').all()).map((option) => option.getAttribute('value')),
          )).filter(Boolean);
          if (values.length === 0) return 'sin workflows disponibles';
          for (const value of values) await selector.selectOption(value);
          return null;
        },
      },
      {
        name: 'abrir Vigía y comprobar soporte',
        async run() {
          await navigateArea(page, 'Operaciones');
          await page.getByRole('heading', { name: /Vigía del sistema/i }).waitFor();
          await page.getByRole('link', { name: /Descargar bundle/i }).waitFor();
          return null;
        },
      },
      {
        name: 'abrir la paleta de comandos',
        async run() {
          await page.keyboard.press('Control+K');
          await page.getByRole('dialog').waitFor();
          await page.keyboard.press('Escape');
          return null;
        },
      },
      {
        name: 'abrir la ayuda de atajos',
        async run() {
          await page.keyboard.press('?');
          await page.getByRole('dialog', { name: 'Atajos de teclado' }).waitFor();
          await page.keyboard.press('Escape');
          return null;
        },
      },
    ];

    console.log('\n  interacciones:');
    for (const scene of scenes) await runInteraction(page, scene, failures, skipped);

    // Operaciones mantiene un poll de cola. Cerrar el viewport desktop evita
    // que ese tráfico compita con la carga fría de galería en runners lentos.
    await page.close();
    const mobile = await browser.newPage({ viewport: { width: 390, height: 844 } });
    mobile.setDefaultTimeout(READY_TIMEOUT_MS);
    mobile.on('pageerror', (error) => failures.push(`mobile pageerror: ${error.message}`));
    await mobile.goto(APP_URL, { waitUntil: 'domcontentloaded' });
    await mobile.locator('#root > .app').waitFor();
    console.log('\n  responsive:');
    await captureAreas(mobile, 'mobile', failures, timings);
    const horizontalOverflow = await mobile.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth + 2,
    );
    if (horizontalOverflow) failures.push('mobile: el documento tiene overflow horizontal');
    await mobile.close();

    writeFileSync(join(OUTPUT_DIR, 'report.json'), JSON.stringify({
      schema: 'forja-ui-smoke-v1',
      url: APP_URL,
      failures,
      skipped,
      timings_ms: timings,
    }, null, 2));

    if (STRICT_DATA && skipped.length > 0) {
      failures.push(`modo estricto: ${skipped.length} interacción(es) omitida(s)`);
    }
  } finally {
    await browser?.close();
  }

  if (failures.length > 0) {
    console.error(`\n${failures.length} problema(s):`);
    for (const failure of failures) console.error(`  - ${failure}`);
    console.error(`\nCapturas en ${OUTPUT_DIR}`);
    process.exitCode = 1;
    return;
  }

  console.log(`\nR10 visual: ${AREAS.length} áreas en escritorio y móvil; ${skipped.length} omisión(es) honesta(s).`);
  console.log(`Capturas y métricas en ${OUTPUT_DIR}`);
}

main().catch((error) => {
  console.error(`Smoke R10 abortado: ${error.stack ?? error.message}`);
  process.exitCode = 1;
});
