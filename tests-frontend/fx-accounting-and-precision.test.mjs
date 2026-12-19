import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';

const outDir = '/tmp/cv-fx-fe-test';

execFileSync(
  process.execPath,
  [
    path.resolve('node_modules/typescript/bin/tsc'),
    'lib/api.ts',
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
const api = require(path.join(outDir, 'api.js'));
const currency = require(path.join(outDir, 'currency.js'));

function makeJsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => body,
  };
}

test('MC-02B FX API helpers propagate CSRF, Idempotency-Key, query params, and error states', async () => {
  const calls = [];
  api.setCsrfToken('csrf-fx-token-123');
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), init });
    if (String(url).includes('/fx/policies/effective')) {
      return makeJsonResponse(200, {
        data: {
          scope_type: 'client',
          revaluation_reversal_policy: 'no_reversal_cumulative',
          spot_rate_max_age_hours: 72,
          closing_rate_max_age_hours: 24,
          preferred_rate_source: 'RBI',
          allow_inverse_rates: true,
          allow_cross_currency_gl_posting: true,
          rounding_policy: 'ROUND_HALF_UP',
          max_rounding_residual_abs: '0.0500',
          require_revaluation_before_close: false,
          auto_post_requires_approval: true,
          income_expense_translation_method: 'transaction_date',
          hyperinflation_flag: false,
        },
      });
    }
    if (String(url).includes('/journals')) {
      return makeJsonResponse(200, { data: [], pagination: { page: 1, page_size: 25, total_items: 0, total_pages: 0 } });
    }
    if (String(url).includes('/fx/revaluations')) {
      return makeJsonResponse(409, {
        error: { code: 'conflict', message: 'Pending revaluation already exists for period' },
      });
    }
    if (String(url).includes('/reporting/translations')) {
      return makeJsonResponse(201, { data: { id: 'tr-1', presentation_currency: 'EUR' } });
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  const pol = await api.fetchEffectiveFxPolicy('client-1');
  assert.equal(pol.spot_rate_max_age_hours, 72);
  assert.equal(pol.closing_rate_max_age_hours, 24);
  assert.equal(calls[0].url.includes('/fx/policies/effective?client_id=client-1'), true);
  assert.equal(new Headers(calls[0].init.headers).get('X-CSRF-Token'), null);

  await api.fetchJournals({ client_id: 'client-1', period_id: 'per-1', status: 'posted' });
  assert.equal(
    calls[1].url.includes('/journals?client_id=client-1&period_id=per-1&status=posted'),
    true
  );

  await assert.rejects(
    () =>
      api.runFxRevaluation({
        client_id: 'client-1',
        period_id: 'per-1',
        idempotency_key: 'fxrev-test-key',
      }),
    (err) => err.status === 409 && api.formatApiError(err).includes('Pending revaluation')
  );
  assert.equal(new Headers(calls[2].init.headers).get('X-CSRF-Token'), 'csrf-fx-token-123');
  assert.equal(new Headers(calls[2].init.headers).get('Idempotency-Key'), 'fxrev-test-key');
  assert.equal(JSON.parse(calls[2].init.body).idempotency_key, 'fxrev-test-key');

  const tr = await api.runPresentationTranslation({
    client_id: 'client-1',
    period_id: 'per-1',
    presentation_currency: 'EUR',
    income_expense_method: 'period_average',
  });
  assert.equal(tr.presentation_currency, 'EUR');
  assert.equal(new Headers(calls[3].init.headers).get('X-CSRF-Token'), 'csrf-fx-token-123');
  assert.equal(typeof new Headers(calls[3].init.headers).get('Idempotency-Key'), 'string');
  assert.equal(
    JSON.parse(calls[3].init.body).idempotency_key,
    new Headers(calls[3].init.headers).get('Idempotency-Key')
  );
});

test('groupExposureByCurrency uses exact BigInt arithmetic without IEEE-754 drift', () => {
  const grouped = currency.groupExposureByCurrency([
    { currency: 'USD', amountValue: 0.1 },
    { currency: 'USD', amountValue: 0.2 },
    { currency: 'USD', amountValue: '1000000000000.0055' },
    { currency: 'USD', amountValue: '-0.0055' },
    { currency: 'KWD', amountValue: '10.125' },
    { currency: 'KWD', amountValue: '20.125' },
    { currency: 'JPY', amountValue: '125000' },
    { currency: 'JPY', amountValue: '25000' },
    { currency: 'EUR', amountValue: '0.0000' },
  ]);

  const byCur = Object.fromEntries(grouped.map((g) => [g.currency, g]));
  assert.equal(byCur.USD.amountDecimal, '1000000000000.3000');
  assert.equal(byCur.KWD.amountDecimal, '30.2500');
  assert.equal(byCur.JPY.amountDecimal, '150000.0000');
  assert.equal(byCur.EUR.amountDecimal, '0.0000');
});

test('FxAccountingPanel component is mounted in PortalShell with no fabricated demo FX figures', () => {
  const panelSrc = fs.readFileSync(
    path.resolve('components/clientvault-portal/FxAccountingPanel.tsx'),
    'utf8'
  );
  const shellSrc = fs.readFileSync(
    path.resolve('components/clientvault-portal/PortalShell.tsx'),
    'utf8'
  );
  const wbSrc = fs.readFileSync(
    path.resolve('components/clientvault-portal/WorkbenchData.ts'),
    'utf8'
  );

  assert.match(wbSrc, /\| 'fx'/);
  assert.match(shellSrc, /import FxAccountingPanel from '\.\/FxAccountingPanel'/);
  assert.match(shellSrc, /view === 'fx'/);
  assert.match(shellSrc, /\/dashboard\?view=fx/);

  assert.match(panelSrc, /fetchEffectiveFxPolicy/);
  assert.match(panelSrc, /fetchJournals/);
  assert.match(panelSrc, /runFxRevaluation/);
  assert.match(panelSrc, /runPresentationTranslation/);
  assert.match(panelSrc, /role="alert"/);
  assert.match(panelSrc, /No FX balances or rates are fabricated in demo mode/);
  assert.match(panelSrc, /formatCurrencyAmount/);
});
