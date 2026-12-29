'use strict';
// Run with node --test scripts/test_admin_prices.js. No browser, credentials or network.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('Shadow counts, exact barcode display, escaped text and legacy report fallback', () => {
  const script = fs.readFileSync(path.join(__dirname, '..', 'admin.js'), 'utf8');
  const controls = new Map();
  function node(selector) {
    if (!controls.has(selector)) controls.set(selector, { dataset: {}, style: {}, value: '', textContent: 'Исходный заголовок' });
    return controls.get(selector);
  }
  const context = vm.createContext({ document: {querySelector: node}, avitoReportVisibleCount: 200 });
  vm.runInContext(script.slice(script.indexOf('const el ='), script.indexOf('function splitDisplayText'))
    + script.slice(script.indexOf('function catalogPriceReport'), script.indexOf('async function loadData')), context);
  const legacy = { status: 'xml', listings: 1, matched: 1, unmatchedCount: 0, unmatched: [] };
  context.avitoReport = context.catalogPriceReport(['avito', 'formula', 'missing'].map(priceSource => ({
    priceSource, shadowCatalogVersion: 1, title: '<title>', ean: '001234', id: 'item'
  })), legacy);
  context.showPriceSource(true);
  node('#avito-report-search').value = '001234';
  context.renderAvitoReport();
  assert.match(node('#avito-report-summary').textContent, /Ozon — 3.*Авито — 1.*Shadow — 1.*Без цены — 1/);
  assert.match(node('#avito-unmatched-list').innerHTML, /001234.*&lt;title&gt;.*Нет в наличии/);
  assert.equal(node('.xml-card').style.display, 'none');
  context.avitoReport = context.catalogPriceReport([{ id: 'item' }], legacy);
  context.showPriceSource(false);
  context.renderAvitoReport();
  assert.match(node('#avito-report-summary').textContent, /Цены из XML/);
  assert.equal(node('.xml-card').style.display, '');
  assert.equal(node('#avito-report-title').textContent, 'Исходный заголовок');
});
