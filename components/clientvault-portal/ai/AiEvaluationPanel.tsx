'use client';

import { useCallback, useEffect, useState } from 'react';
import styles from '../portal.module.css';
import { formatApiError } from '@/lib/api';
import {
  EvalDimension,
  EvaluationDatasetDetailResponse,
  EvaluationDatasetResponse,
  EvaluationRunCompareResponse,
  EvaluationRunDetailResponse,
  EvaluationRunResponse,
  addEvaluationCase,
  compareEvaluationRunsApi,
  createEvaluationDataset,
  fetchEvaluationDatasetDetail,
  fetchEvaluationDatasets,
  fetchEvaluationRegressions,
  fetchEvaluationRunDetail,
  fetchEvaluationRuns,
  seedBuiltinEvaluationDataset,
  startEvaluationRun,
} from '@/lib/ai-api';

interface AiEvaluationPanelProps {
  mode: 'live' | 'demo';
}

const DIMENSIONS: { value: EvalDimension; label: string }[] = [
  { value: 'extraction', label: 'Document Extraction' },
  { value: 'rag', label: 'Hybrid RAG' },
  { value: 'tool_calling', label: 'Secure Tool Calling' },
  { value: 'agent', label: 'Agent Workflows' },
];

export default function AiEvaluationPanel({ mode }: AiEvaluationPanelProps) {
  const [dimension, setDimension] = useState<EvalDimension>('extraction');
  const [datasets, setDatasets] = useState<EvaluationDatasetResponse[]>([]);
  const [selectedDataset, setSelectedDataset] =
    useState<EvaluationDatasetDetailResponse | null>(null);
  const [runs, setRuns] = useState<EvaluationRunResponse[]>([]);
  const [regressions, setRegressions] = useState<EvaluationRunResponse[]>([]);
  const [selectedRunDetail, setSelectedRunDetail] =
    useState<EvaluationRunDetailResponse | null>(null);

  // Create dataset / case forms
  const [showCreateDs, setShowCreateDs] = useState(false);
  const [newDsKey, setNewDsKey] = useState('');
  const [newDsTitle, setNewDsTitle] = useState('');
  const [newDsDesc, setNewDsDesc] = useState('');

  const [showAddCase, setShowAddCase] = useState(false);
  const [caseKey, setCaseKey] = useState('');
  const [caseTitle, setCaseTitle] = useState('');
  const [caseInputJson, setCaseInputJson] = useState('{}');
  const [caseExpectedJson, setCaseExpectedJson] = useState('{}');

  // Start run form
  const [runDatasetId, setRunDatasetId] = useState('');
  const [providerName, setProviderName] = useState('deterministic_fallback');
  const [modelName, setModelName] = useState('gpt-4o-mini');
  const [promptVersion, setPromptVersion] = useState('v1.0');
  const [baselineRunId, setBaselineRunId] = useState('');

  // Run comparison
  const [compareCurrentId, setCompareCurrentId] = useState('');
  const [compareBaselineId, setCompareBaselineId] = useState('');
  const [compareResult, setCompareResult] = useState<EvaluationRunCompareResponse | null>(null);

  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);

  const loadDimensionData = useCallback(async () => {
    if (mode !== 'live') return;
    setLoading(true);
    try {
      const [dsRes, runsRes, regRes] = await Promise.all([
        fetchEvaluationDatasets({ dimension, page_size: 25 }),
        fetchEvaluationRuns({ dimension, page_size: 25 }),
        fetchEvaluationRegressions({ dimension, page_size: 25 }),
      ]);
      setDatasets(dsRes.data);
      setRuns(runsRes.data);
      setRegressions(regRes.data);
      setSelectedDataset(null);
      setSelectedRunDetail(null);
      setCompareResult(null);
      setRunDatasetId(dsRes.data[0]?.id ?? '');
      setBaselineRunId('');
      setCompareCurrentId(runsRes.data[0]?.id ?? '');
      setCompareBaselineId(runsRes.data[1]?.id ?? runsRes.data[0]?.id ?? '');
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to load evaluation datasets and runs.'));
    } finally {
      setLoading(false);
    }
  }, [mode, dimension]);

  useEffect(() => {
    void loadDimensionData();
  }, [loadDimensionData]);

  async function handleInspectDataset(datasetId: string) {
    if (mode !== 'live') return;
    try {
      const detail = await fetchEvaluationDatasetDetail(datasetId);
      setSelectedDataset(detail);
      setRunDatasetId(datasetId);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to load dataset cases.'));
    }
  }

  async function handleSeedBenchmark() {
    if (mode !== 'live' || busyAction) return;
    setBusyAction(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      const seeded = await seedBuiltinEvaluationDataset({ dimension });
      setInfoMsg(
        `Seeded ${seeded.dataset.dataset_key} v${seeded.dataset.version} (${seeded.cases.length} cases).`
      );
      await loadDimensionData();
      setSelectedDataset(seeded);
      setRunDatasetId(seeded.dataset.id);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to seed benchmark dataset.'));
    } finally {
      setBusyAction(false);
    }
  }

  async function handleCreateDataset(e: React.FormEvent) {
    e.preventDefault();
    if (mode !== 'live' || busyAction) return;
    setBusyAction(true);
    setErrorMsg(null);
    try {
      const created = await createEvaluationDataset({
        dataset_key: newDsKey.trim(),
        dimension,
        title: newDsTitle.trim(),
        description: newDsDesc.trim() || undefined,
      });
      setShowCreateDs(false);
      setNewDsKey('');
      setNewDsTitle('');
      setNewDsDesc('');
      setInfoMsg(`Created dataset ${created.dataset.dataset_key} v${created.dataset.version}.`);
      await loadDimensionData();
      setSelectedDataset(created);
      setRunDatasetId(created.dataset.id);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to create dataset.'));
    } finally {
      setBusyAction(false);
    }
  }

  async function handleAddCase(e: React.FormEvent) {
    e.preventDefault();
    if (mode !== 'live' || !selectedDataset || busyAction) return;
    let parsedIn: Record<string, unknown>;
    let parsedExp: Record<string, unknown>;
    try {
      parsedIn = JSON.parse(caseInputJson || '{}') as Record<string, unknown>;
      parsedExp = JSON.parse(caseExpectedJson || '{}') as Record<string, unknown>;
    } catch {
      setErrorMsg('Input payload and expected output must be valid JSON objects.');
      return;
    }
    setBusyAction(true);
    setErrorMsg(null);
    try {
      await addEvaluationCase(selectedDataset.dataset.id, {
        case_key: caseKey.trim(),
        title: caseTitle.trim(),
        input_payload: parsedIn,
        expected_output: parsedExp,
      });
      setCaseKey('');
      setCaseTitle('');
      setShowAddCase(false);
      const refreshed = await fetchEvaluationDatasetDetail(selectedDataset.dataset.id);
      setSelectedDataset(refreshed);
      setInfoMsg('Added evaluation test case to dataset.');
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to add evaluation case.'));
    } finally {
      setBusyAction(false);
    }
  }

  async function handleStartRun(e: React.FormEvent) {
    e.preventDefault();
    if (mode !== 'live' || busyAction || !runDatasetId) return;
    setBusyAction(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      const res = await startEvaluationRun({
        dataset_id: runDatasetId,
        provider_name: providerName.trim(),
        model_name: modelName.trim(),
        prompt_version: promptVersion.trim(),
        baseline_run_id: baselineRunId || null,
      });
      setSelectedRunDetail(res);
      setInfoMsg(
        `Evaluation run finished: ${res.run.passed_cases}/${res.run.total_cases} passed${
          res.run.regression_detected ? ' · REGRESSION DETECTED' : ''
        }.`
      );
      const [runsRes, regRes] = await Promise.all([
        fetchEvaluationRuns({ dimension, page_size: 25 }),
        fetchEvaluationRegressions({ dimension, page_size: 25 }),
      ]);
      setRuns(runsRes.data);
      setRegressions(regRes.data);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Failed to run evaluation suite.'));
    } finally {
      setBusyAction(false);
    }
  }

  async function handleCompareRuns() {
    if (mode !== 'live' || !compareCurrentId || !compareBaselineId) return;
    setErrorMsg(null);
    try {
      const cmp = await compareEvaluationRunsApi(compareCurrentId, compareBaselineId);
      setCompareResult(cmp);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to compare evaluation runs.'));
    }
  }

  return (
    <div className={styles.aiSectionStack}>
      {mode !== 'live' && (
        <div className={styles.aiBannerWarn}>
          <span>
            Standalone preview mode: Evaluation datasets, runs, and quality-gate comparisons require an authenticated session.
          </span>
        </div>
      )}

      {errorMsg && (
        <div className={styles.aiBannerError} role="alert">
          <span>{errorMsg}</span>
          <button type="button" className={styles.btnSecondary} onClick={() => setErrorMsg(null)}>
            Dismiss
          </button>
        </div>
      )}

      {infoMsg && (
        <div className={styles.aiBannerOk} role="status">
          <span>{infoMsg}</span>
          <button type="button" className={styles.btnSecondary} onClick={() => setInfoMsg(null)}>
            Dismiss
          </button>
        </div>
      )}

      {/* Dimension Selector & Controls */}
      <section className={styles.aiCard}>
        <div className={styles.aiCardHeader}>
          <div>
            <h3>Evaluation Dimensions &amp; Quality Gates</h3>
            <p>
              Separate deterministic evaluations for Extraction, Hybrid RAG, Tool Calling, and Agent Workflows.
            </p>
          </div>
          <div className={styles.aiInlineActions}>
            <button
              type="button"
              className={styles.btnSecondary}
              disabled={mode !== 'live' || busyAction}
              onClick={handleSeedBenchmark}
            >
              Seed Built-In Benchmark
            </button>
            <button
              type="button"
              className={styles.btnPrimary}
              style={{ marginLeft: 0 }}
              disabled={mode !== 'live'}
              onClick={() => setShowCreateDs((v) => !v)}
            >
              {showCreateDs ? 'Close Form' : 'New Dataset'}
            </button>
          </div>
        </div>

        <div className={styles.aiTabsRow} role="tablist" aria-label="Evaluation dimensions">
          {DIMENSIONS.map((d) => (
            <button
              key={d.value}
              type="button"
              role="tab"
              aria-selected={dimension === d.value}
              className={dimension === d.value ? styles.aiTabBtnActive : styles.aiTabBtn}
              onClick={() => setDimension(d.value)}
            >
              {d.label}
            </button>
          ))}
        </div>

        {showCreateDs && (
          <form onSubmit={handleCreateDataset} style={{ marginBottom: 14 }}>
            <div className={styles.aiFormGrid}>
              <label className={styles.aiField}>
                <span>Dataset Key</span>
                <input
                  required
                  value={newDsKey}
                  onChange={(e) => setNewDsKey(e.target.value)}
                  placeholder={`custom-${dimension}-suite`}
                />
              </label>
              <label className={styles.aiField}>
                <span>Title</span>
                <input
                  required
                  value={newDsTitle}
                  onChange={(e) => setNewDsTitle(e.target.value)}
                  placeholder="Q4 Close Regression Suite"
                />
              </label>
              <label className={styles.aiField}>
                <span>Description</span>
                <input
                  value={newDsDesc}
                  onChange={(e) => setNewDsDesc(e.target.value)}
                  placeholder="Optional dataset description"
                />
              </label>
            </div>
            <button type="submit" className={styles.btnPrimary} style={{ marginLeft: 0 }} disabled={busyAction}>
              Create Versioned Dataset
            </button>
          </form>
        )}

        {/* Run Evaluation Form */}
        <form onSubmit={handleStartRun}>
          <div className={styles.aiFormGrid}>
            <label className={styles.aiField}>
              <span>Dataset Version</span>
              <select
                required
                value={runDatasetId}
                onChange={(e) => setRunDatasetId(e.target.value)}
              >
                <option value="">Select dataset…</option>
                {datasets.map((ds) => (
                  <option key={ds.id} value={ds.id}>
                    {ds.dataset_key} (v{ds.version}) — {ds.title}
                  </option>
                ))}
              </select>
            </label>
            <label className={styles.aiField}>
              <span>Provider</span>
              <input value={providerName} onChange={(e) => setProviderName(e.target.value)} required />
            </label>
            <label className={styles.aiField}>
              <span>Model Identifier</span>
              <input value={modelName} onChange={(e) => setModelName(e.target.value)} required />
            </label>
            <label className={styles.aiField}>
              <span>Prompt Version</span>
              <input value={promptVersion} onChange={(e) => setPromptVersion(e.target.value)} required />
            </label>
            <label className={styles.aiField}>
              <span>Baseline Run (Optional)</span>
              <select value={baselineRunId} onChange={(e) => setBaselineRunId(e.target.value)}>
                <option value="">None (threshold checks only)</option>
                {runs.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.model_name}@{r.prompt_version} ({r.passed_cases}/{r.total_cases})
                  </option>
                ))}
              </select>
            </label>
          </div>
          <button
            type="submit"
            className={styles.btnPrimary}
            style={{ marginLeft: 0 }}
            disabled={mode !== 'live' || busyAction || !runDatasetId}
          >
            {busyAction ? 'Running Suite…' : `Run ${dimension.replace(/_/g, ' ')} Evaluation`}
          </button>
        </form>
      </section>

      {/* Regressions Banner if any */}
      {regressions.length > 0 && (
        <section className={styles.aiCard}>
          <div className={styles.aiCardHeader} style={{ marginBottom: 8 }}>
            <div>
              <h3>Quality Gate Regressions Detected ({regressions.length})</h3>
              <p>Runs failing minimum pass rate, hallucination tolerance, or historical baseline comparison.</p>
            </div>
            <span className={`${styles.status} ${styles.danger}`}>Regression Alert</span>
          </div>
          <ul className={styles.aiListCompact}>
            {regressions.slice(0, 5).map((r) => (
              <li key={r.id}>
                <strong>
                  {r.model_name}@{r.prompt_version}
                </strong>{' '}
                ({r.passed_cases}/{r.total_cases} passed):{' '}
                {(r.regression_summary?.breached_gates ?? []).join('; ')}
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* Datasets & Case Inspector */}
      <div className={styles.aiSplitGrid}>
        <section className={styles.panelTable}>
          <div className={styles.panelHeader}>
            <div>
              <h2>Versioned Datasets ({datasets.length})</h2>
              <p>Dimension: {dimension}</p>
            </div>
          </div>
          <div className={styles.tableScroll}>
            <table>
              <thead>
                <tr>
                  <th>Key</th>
                  <th>Version</th>
                  <th>Title</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {datasets.map((ds) => (
                  <tr
                    key={ds.id}
                    className={
                      selectedDataset?.dataset.id === ds.id ? styles.selectedRow : undefined
                    }
                    onClick={() => void handleInspectDataset(ds.id)}
                  >
                    <td className={styles.aiMono}>{ds.dataset_key}</td>
                    <td className={styles.tabular}>v{ds.version}</td>
                    <td>{ds.title}</td>
                    <td>
                      <span className={`${styles.status} ${styles.good}`}>{ds.status}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {datasets.length === 0 && (
              <div className={styles.emptyState}>
                <p>
                  {loading
                    ? 'Loading datasets…'
                    : 'No datasets yet for this dimension. Click "Seed Built-In Benchmark" to start.'}
                </p>
              </div>
            )}
          </div>
        </section>

        <section className={styles.aiCard}>
          <div className={styles.aiCardHeader}>
            <div>
              <h3>
                {selectedDataset
                  ? `${selectedDataset.dataset.dataset_key} v${selectedDataset.dataset.version} Cases (${selectedDataset.cases.length})`
                  : 'Evaluation Test Cases'}
              </h3>
              <p>Inspect ground-truth inputs, expected invariants, and add adversarial cases.</p>
            </div>
            {selectedDataset && (
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={() => setShowAddCase((v) => !v)}
              >
                {showAddCase ? 'Cancel' : 'Add Test Case'}
              </button>
            )}
          </div>

          {showAddCase && selectedDataset && (
            <form onSubmit={handleAddCase} style={{ marginBottom: 12 }}>
              <div className={styles.aiFormGrid}>
                <label className={styles.aiField}>
                  <span>Case Key</span>
                  <input required value={caseKey} onChange={(e) => setCaseKey(e.target.value)} />
                </label>
                <label className={styles.aiField}>
                  <span>Title</span>
                  <input required value={caseTitle} onChange={(e) => setCaseTitle(e.target.value)} />
                </label>
              </div>
              <label className={styles.aiField} style={{ marginBottom: 8 }}>
                <span>Input Payload (JSON)</span>
                <textarea
                  className={styles.aiMono}
                  value={caseInputJson}
                  onChange={(e) => setCaseInputJson(e.target.value)}
                />
              </label>
              <label className={styles.aiField} style={{ marginBottom: 8 }}>
                <span>Expected Output / Invariants (JSON)</span>
                <textarea
                  className={styles.aiMono}
                  value={caseExpectedJson}
                  onChange={(e) => setCaseExpectedJson(e.target.value)}
                />
              </label>
              <button type="submit" className={styles.btnPrimary} style={{ marginLeft: 0 }} disabled={busyAction}>
                Save Case
              </button>
            </form>
          )}

          {!selectedDataset ? (
            <div className={styles.emptyState}>
              <p>Select a dataset row to inspect test cases.</p>
            </div>
          ) : (
            selectedDataset.cases.map((c) => (
              <div key={c.id} className={styles.aiCitationCard}>
                <div className={styles.aiCitationHead}>
                  <strong className={styles.aiMono}>{c.case_key}</strong>
                  <span>{c.title}</span>
                  <span className={`${styles.status} ${styles.neutral}`}>{c.grading_mode}</span>
                </div>
                <small className={styles.mutedCell}>Tags: {c.tags.join(', ') || 'none'}</small>
              </div>
            ))
          )}
        </section>
      </div>

      {/* Runs History + Detailed Metrics & Run Comparison */}
      <section className={styles.panelTable}>
        <div className={styles.panelHeader}>
          <div>
            <h2>Evaluation Runs ({runs.length})</h2>
            <p>Click a run to inspect per-case scores, metrics, deterministic checks, and failures.</p>
          </div>
          <div className={styles.aiInlineActions}>
            <select
              aria-label="Current run for comparison"
              value={compareCurrentId}
              onChange={(e) => setCompareCurrentId(e.target.value)}
            >
              <option value="">Candidate run…</option>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.model_name}@{r.prompt_version} ({r.passed_cases}/{r.total_cases})
                </option>
              ))}
            </select>
            <select
              aria-label="Baseline run for comparison"
              value={compareBaselineId}
              onChange={(e) => setCompareBaselineId(e.target.value)}
            >
              <option value="">Baseline run…</option>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.model_name}@{r.prompt_version} ({r.passed_cases}/{r.total_cases})
                </option>
              ))}
            </select>
            <button
              type="button"
              className={styles.btnSecondary}
              disabled={mode !== 'live' || !compareCurrentId || !compareBaselineId}
              onClick={handleCompareRuns}
            >
              Compare Runs
            </button>
          </div>
        </div>

        <div className={styles.tableScroll}>
          <table>
            <thead>
              <tr>
                <th>Model &amp; Prompt</th>
                <th>Dataset v</th>
                <th>Pass Rate</th>
                <th>Avg Score</th>
                <th>Regression</th>
                <th>Cost / Latency</th>
                <th>Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr
                  key={r.id}
                  className={selectedRunDetail?.run.id === r.id ? styles.selectedRow : undefined}
                  onClick={() => void fetchEvaluationRunDetail(r.id).then(setSelectedRunDetail)}
                >
                  <td>
                    <div className={styles.issueCell}>
                      <strong>
                        {r.provider_name} / {r.model_name}
                      </strong>
                      <small className={styles.aiMono}>prompt={r.prompt_version}</small>
                    </div>
                  </td>
                  <td className={styles.tabular}>v{r.dataset_version}</td>
                  <td className={styles.tabular}>
                    {r.passed_cases}/{r.total_cases} (
                    {((r.summary_metrics?.pass_rate ?? 0) * 100).toFixed(1)}%)
                  </td>
                  <td className={styles.tabular}>
                    {Number(r.summary_metrics?.avg_score ?? 0).toFixed(4)}
                  </td>
                  <td>
                    <span
                      className={`${styles.status} ${
                        r.regression_detected ? styles.danger : styles.good
                      }`}
                    >
                      {r.regression_detected ? 'Regressed' : 'Passed Gate'}
                    </span>
                  </td>
                  <td className={styles.tabular}>
                    ${Number(r.estimated_cost_usd).toFixed(6)} · {r.total_latency_ms} ms
                  </td>
                  <td className={styles.mutedCell}>
                    {new Date(r.created_at).toLocaleString()}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {compareResult && (
        <section className={styles.aiCard}>
          <div className={styles.aiCardHeader}>
            <div>
              <h3>
                Run Comparison: {compareResult.current_model} vs. {compareResult.baseline_model}
              </h3>
              <p>
                Evaluator {compareResult.evaluator_version} · Tolerance ±
                {(compareResult.tolerance * 100).toFixed(1)}%
              </p>
            </div>
            <span
              className={`${styles.status} ${
                compareResult.regression_detected ? styles.danger : styles.good
              }`}
            >
              {compareResult.regression_detected ? 'Regression Detected' : 'Within Tolerance'}
            </span>
          </div>
          {compareResult.breached_gates.length > 0 && (
            <div className={styles.aiBannerError} style={{ marginBottom: 10 }}>
              <span>Breached gates: {compareResult.breached_gates.join(' · ')}</span>
            </div>
          )}
          <pre className={styles.aiCodeBox}>
            {JSON.stringify(compareResult.metric_deltas, null, 2)}
          </pre>
        </section>
      )}

      {selectedRunDetail && (
        <section className={styles.aiCard}>
          <div className={styles.aiCardHeader}>
            <div>
              <h3>
                Run Summary Metrics ({selectedRunDetail.run.model_name}@
                {selectedRunDetail.run.prompt_version})
              </h3>
              <p>Methodology: {selectedRunDetail.run.methodology} · Evaluator: {selectedRunDetail.run.evaluator_version}</p>
            </div>
          </div>
          <pre className={styles.aiCodeBox} style={{ marginBottom: 12 }}>
            {JSON.stringify(selectedRunDetail.run.summary_metrics, null, 2)}
          </pre>
          <h4 style={{ margin: '0 0 8px', fontSize: 13 }}>
            Case Results ({selectedRunDetail.results.length})
          </h4>
          {selectedRunDetail.results.map((res) => (
            <div key={res.id} className={styles.aiCitationCard}>
              <div className={styles.aiCitationHead}>
                <strong className={styles.aiMono}>{res.case_key}</strong>
                <span className={`${styles.status} ${res.passed ? styles.good : styles.danger}`}>
                  {res.passed ? 'PASS' : 'FAIL'}
                </span>
                <span className={styles.tabular}>score={Number(res.score).toFixed(4)}</span>
                <span className={styles.mutedCell}>{res.latency_ms} ms</span>
              </div>
              {res.failure_reason && <p className={styles.actionError}>{res.failure_reason}</p>}
              <pre className={styles.aiCodeBox}>
                {JSON.stringify(
                  { metrics: res.metrics, deterministic_checks: res.deterministic_checks },
                  null,
                  2
                )}
              </pre>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
