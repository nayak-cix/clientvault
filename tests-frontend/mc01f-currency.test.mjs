import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import path from 'node:path';

const outDir = '/tmp/cv-mc01f-fe-test';

execFileSync(
  process.execPath,
  [
    path.resolve('node_modules/typescript/bin/tsc'),
    'lib/currency.ts',
    '--outDir',
    outDir,
    '--module',
    'commonjs',
    '--target',
    'es2020',
    '--esModuleInterop',
    '--skipLibCheck',
  ],
  { stdio: 'pipe' }
);

const require = createRequire(import.meta.url);
const currencyLib = require(path.join(outDir, 'currency.js'));

test('formats JPY (0dp), KWD (3dp), and USD/EUR/GBP/INR (2dp) via Intl.NumberFormat', () => {
  const jpy = currencyLib.formatCurrencyAmount(950000, 'JPY', 'en-US');
  assert.equal(jpy, '¥950,000');

  const kwd = currencyLib.formatCurrencyAmount(30.754, 'KWD', 'en-US');
  assert.ok(kwd.includes('30.754'), `Expected 3 decimals for KWD, got: ${kwd}`);

  const usd = currencyLib.formatCurrencyAmount(12500, 'USD', 'en-US');
  assert.equal(usd, '$12,500.00');

  const eur = currencyLib.formatCurrencyAmount(8200.5, 'EUR', 'en-US');
  assert.equal(eur, '€8,200.50');

  const gbp = currencyLib.formatCurrencyAmount(4100, 'GBP', 'en-US');
  assert.equal(gbp, '£4,100.00');

  const inr = currencyLib.formatCurrencyAmount(1250.5, 'INR', 'en-IN');
  assert.equal(inr, '₹1,250.50');
});

test('never falls back to INR on invalid, deprecated, or missing currency codes', () => {
  assert.equal(currencyLib.isValidIsoCurrencyCode('DEM'), false);
  assert.equal(currencyLib.isValidIsoCurrencyCode('XXX'), false);
  assert.equal(currencyLib.isValidIsoCurrencyCode('usd'), false);
  assert.equal(currencyLib.isValidIsoCurrencyCode('USD'), true);

  const fallbackDem = currencyLib.formatCurrencyAmount(100, 'DEM', 'en-US');
  assert.ok(!fallbackDem.includes('₹') && !fallbackDem.includes('INR'));
  assert.ok(fallbackDem.includes('DEM'));

  const fallbackMissing = currencyLib.formatCurrencyAmount(250, null, 'en-US');
  assert.ok(!fallbackMissing.includes('₹') && !fallbackMissing.includes('INR'));
  assert.ok(fallbackMissing.includes('UNSPECIFIED'));
});

test('groups mixed-currency exposure cleanly without summing across currencies', () => {
  const groups = currencyLib.groupExposureByCurrency(
    [
      { amountValue: 10000, currency: 'USD' },
      { amountValue: 2500, currency: 'USD' },
      { amountValue: 8200, currency: 'EUR' },
      { amountValue: 950000, currency: 'JPY' },
    ],
    'en-US'
  );

  assert.equal(groups.length, 3);
  assert.deepEqual(
    groups.map((g) => ({ currency: g.currency, amount: g.amount, formatted: g.formatted })),
    [
      { currency: 'EUR', amount: 8200, formatted: '€8,200.00' },
      { currency: 'JPY', amount: 950000, formatted: '¥950,000' },
      { currency: 'USD', amount: 12500, formatted: '$12,500.00' },
    ]
  );
});
