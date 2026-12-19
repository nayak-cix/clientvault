import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import path from 'node:path';

const outDir = '/tmp/cv-phase5-fe-test';

execFileSync(
  process.execPath,
  [
    path.resolve('node_modules/typescript/bin/tsc'),
    'lib/api.ts',
    'lib/ai-api.ts',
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
const aiApi = require(path.join(outDir, 'ai-api.js'));

function makeJsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => body,
  };
}

function makeHtmlResponse(status) {
  return {
    ok: false,
    status,
    headers: new Headers({ 'content-type': 'text/html' }),
    json: async () => ({}),
  };
}

test('attaches X-CSRF-Token only on state-changing requests and propagates Idempotency-Key', async () => {
  const calls = [];
  api.setCsrfToken('csrf-secret-xyz');
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    if (String(url).includes('/ai/workflows') && init.method === 'POST') {
      return makeJsonResponse(201, {
        data: { id: 'wf-1', current_state: 'completed', version: 1 },
        meta: { idempotent_replay: false },
      });
    }
    return makeJsonResponse(200, { data: [], pagination: { page: 1, page_size: 25, total_items: 0, total_pages: 0 } });
  };

  await aiApi.fetchToolCatalog();
  assert.equal(calls[0].init.method, 'GET');
  assert.equal(calls[0].init.credentials, 'include');
  assert.equal(new Headers(calls[0].init.headers).get('X-CSRF-Token'), null);

  const idem = api.generateIdempotencyKey('wf');
  const res = await aiApi.createWorkflowRun(
    { workflow_type: 'close_coordination', client_id: '00000000-0000-4000-8000-000000000001' },
    idem
  );
  assert.equal(res.workflow.id, 'wf-1');
  const hdrs = new Headers(calls[1].init.headers);
  assert.equal(hdrs.get('X-CSRF-Token'), 'csrf-secret-xyz');
  assert.equal(hdrs.get('Idempotency-Key'), idem);
  assert.equal(calls[1].init.credentials, 'include');
});

test('formats 401, 403, 404, 409, 422 validation details, 5xx, and gateway 404 cleanly', async () => {
  const statuses = [
    [401, { error: { code: 'unauthorized', message: 'Session expired' } }, /401/],
    [403, { error: { code: 'forbidden', message: 'SoD violation' } }, /403/],
    [404, { error: { code: 'not_found', message: 'Missing dataset' } }, /404/],
    [409, { error: { code: 'conflict', message: 'Version mismatch' } }, /409/],
    [
      422,
      {
        error: {
          code: 'validation_error',
          message: 'Invalid fields',
          details: [{ loc: ['body', 'amount'], msg: 'must be positive' }],
        },
      },
      /422.*body\.amount: must be positive/,
    ],
    [500, { error: { code: 'internal_error', message: 'Upstream failure' } }, /500/],
  ];

  for (const [status, body, regex] of statuses) {
    globalThis.fetch = async () => makeJsonResponse(status, body);
    await assert.rejects(
      () => aiApi.fetchObservabilityMetrics(),
      (err) => {
        assert.ok(err instanceof api.ApiError);
        const msg = api.formatApiError(err);
        assert.match(msg, regex);
        return true;
      }
    );
  }

  globalThis.fetch = async () => makeHtmlResponse(404);
  await assert.rejects(
    () => aiApi.fetchObservabilityMetrics(),
    (err) => err instanceof api.BackendUnavailableError
  );
});

test('passes optimistic lock version on workflow pause and cancel & query params on eval compare', async () => {
  const seen = [];
  api.setCsrfToken('csrf-lock-test');
  globalThis.fetch = async (url, init) => {
    seen.push({ url: String(url), init });
    return makeJsonResponse(200, { data: { id: 'wf-2', regression_detected: false } });
  };

  await aiApi.pauseWorkflow('wf-2', 3, 'Holding for evidence');
  assert.match(seen[0].url, /\/ai\/workflows\/wf-2\/pause$/);
  assert.deepEqual(JSON.parse(seen[0].init.body), { version: 3, reason: 'Holding for evidence' });

  await aiApi.compareEvaluationRunsApi('run-cur', 'run-base', 0.05);
  assert.match(
    seen[1].url,
    /\/ai\/evaluations\/compare\?current_run_id=run-cur&baseline_run_id=run-base&tolerance=0\.05$/
  );
});
