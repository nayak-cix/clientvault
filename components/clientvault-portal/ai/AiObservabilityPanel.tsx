'use client';

import { useCallback, useEffect, useState } from 'react';
import styles from '../portal.module.css';
import { formatApiError } from '@/lib/api';
import {
  AiExecutionTraceResponse,
  ObservabilityMetricsResponse,
  fetchExecutionTraces,
  fetchObservabilityMetrics,
} from '@/lib/ai-api';

interface AiObservabilityPanelProps {
  mode: 'live' | 'demo';
  initialWorkflowRunId?: string;
}

export default function AiObservabilityPanel({
  mode,
  initialWorkflowRunId = '',
}: AiObservabilityPanelProps) {
  const [metrics, setMetrics] = useState<ObservabilityMetricsResponse | null>(null);
  const [traces, setTraces] = useState<AiExecutionTraceResponse[]>([]);
  const [selectedTrace, setSelectedTrace] = useState<AiExecutionTraceResponse | null>(null);

  const [operationFilter, setOperationFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [correlationFilter, setCorrelationFilter] = useState('');
  const [workflowFilter, setWorkflowFilter] = useState(initialWorkflowRunId);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);

  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (initialWorkflowRunId) {
      setWorkflowFilter(initialWorkflowRunId);
      setPage(1);
    }
  }, [initialWorkflowRunId]);

  const loadObservability = useCallback(async () => {
    if (mode !== 'live') return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const [m, t] = await Promise.all([
        fetchObservabilityMetrics(operationFilter || undefined),
        fetchExecutionTraces({
          operation_type: operationFilter || undefined,
          status: statusFilter || undefined,
          correlation_id: correlationFilter.trim() || undefined,
          workflow_run_id: workflowFilter.trim() || undefined,
          page,
          page_size: 20,
        }),
      ]);
      setMetrics(m);
      setTraces(t.data);
      setTotalPages(t.pagination.total_pages);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to load observability traces and metrics.'));
    } finally {
      setLoading(false);
    }
  }, [mode, operationFilter, statusFilter, correlationFilter, workflowFilter, page]);

  useEffect(() => {
    void loadObservability();
  }, [loadObservability]);

  return (
    <div className={styles.aiSectionStack}>
      {mode !== 'live' && (
        <div className={styles.aiBannerWarn}>
          <span>
            Standalone preview mode: Live sanitized AI execution traces, token accounting, and cost breakdowns require an authenticated firm session.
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

      {/* Aggregated Telemetry Cards */}
      {metrics && (
        <section className={styles.controlSummaryStrip}>
          <div className={styles.summaryCell}>
            <span className={styles.summaryLabel}>Execution Traces</span>
            <strong className={`${styles.summaryValue} ${styles.tabular}`}>
              {metrics.total_traces}
            </strong>
            <span className={styles.summarySub}>
              {metrics.failed_traces} failed ({(metrics.failure_rate * 100).toFixed(1)}%)
            </span>
          </div>
          <div className={styles.summaryCell}>
            <span className={styles.summaryLabel}>Total Tokens</span>
            <strong className={`${styles.summaryValue} ${styles.tabular}`}>
              {metrics.total_tokens.toLocaleString()}
            </strong>
            <span className={styles.summarySub}>
              {metrics.prompt_tokens.toLocaleString()} in ·{' '}
              {metrics.completion_tokens.toLocaleString()} out
            </span>
          </div>
          <div className={styles.summaryCell}>
            <span className={styles.summaryLabel}>Estimated Model Cost</span>
            <strong className={`${styles.summaryValue} ${styles.tabular}`}>
              ${Number(metrics.estimated_cost_usd).toFixed(6)}
            </strong>
            <span className={styles.summarySub}>Explicit configured token pricing</span>
          </div>
          <div className={styles.summaryCell}>
            <span className={styles.summaryLabel}>Avg Latency &amp; Retries</span>
            <strong className={`${styles.summaryValue} ${styles.tabular}`}>
              {metrics.avg_latency_ms.toFixed(1)} ms
            </strong>
            <span className={styles.summarySub}>Total retries: {metrics.total_retries}</span>
          </div>
        </section>
      )}

      {/* Operation & Model Breakdowns */}
      {metrics && (
        <div className={styles.aiSplitGrid}>
          <section className={styles.panelTable}>
            <div className={styles.panelHeader}>
              <div>
                <h2>Breakdown by Operation Type</h2>
                <p>Trace counts, token usage, cost, and average latency.</p>
              </div>
            </div>
            <div className={styles.tableScroll}>
              <table>
                <thead>
                  <tr>
                    <th>Operation</th>
                    <th>Count</th>
                    <th>Tokens</th>
                    <th>Cost (USD)</th>
                    <th>Avg Latency</th>
                  </tr>
                </thead>
                <tbody>
                  {metrics.by_operation.map((op) => (
                    <tr key={op.operation_type}>
                      <td className={styles.aiMono}>{op.operation_type}</td>
                      <td className={styles.tabular}>{op.count}</td>
                      <td className={styles.tabular}>{op.total_tokens.toLocaleString()}</td>
                      <td className={styles.tabular}>${op.estimated_cost_usd.toFixed(6)}</td>
                      <td className={styles.tabular}>{op.avg_latency_ms.toFixed(1)} ms</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className={styles.panelTable}>
            <div className={styles.panelHeader}>
              <div>
                <h2>Breakdown by Provider &amp; Model</h2>
                <p>Usage distribution across configured providers and models.</p>
              </div>
            </div>
            <div className={styles.tableScroll}>
              <table>
                <thead>
                  <tr>
                    <th>Provider / Model</th>
                    <th>Count</th>
                    <th>Tokens</th>
                    <th>Cost (USD)</th>
                  </tr>
                </thead>
                <tbody>
                  {metrics.by_model.map((m) => (
                    <tr key={`${m.provider_name}-${m.model_name}`}>
                      <td className={styles.aiMono}>
                        {m.provider_name} / {m.model_name}
                      </td>
                      <td className={styles.tabular}>{m.count}</td>
                      <td className={styles.tabular}>{m.total_tokens.toLocaleString()}</td>
                      <td className={styles.tabular}>${m.estimated_cost_usd.toFixed(6)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}

      {/* Trace Filters + Table + Sanitized Detail */}
      <section className={styles.panelTable}>
        <div className={styles.panelHeader}>
          <div>
            <h2>Sanitized Execution Traces</h2>
            <p>
              Append-only telemetry with correlation IDs and workflow/tool links. Sensitive financial data and raw prompts are redacted by backend policy.
            </p>
          </div>
          <button
            type="button"
            className={styles.btnSecondary}
            disabled={mode !== 'live' || loading}
            onClick={() => void loadObservability()}
          >
            {loading ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>

        <div className={styles.aiFormGrid} style={{ padding: '12px 20px', borderBottom: '1px solid var(--cv-border)' }}>
          <label className={styles.aiField}>
            <span>Operation Type</span>
            <select
              value={operationFilter}
              onChange={(e) => {
                setOperationFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All operations</option>
              <option value="rag_retrieval">RAG Retrieval</option>
              <option value="tool_execution">Tool Execution</option>
              <option value="agent_step">Agent Step</option>
              <option value="extraction">Document Extraction</option>
              <option value="analysis">Exception Analysis</option>
              <option value="evaluation">Evaluation Run</option>
            </select>
          </label>
          <label className={styles.aiField}>
            <span>Status</span>
            <select
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All statuses</option>
              <option value="succeeded">Succeeded</option>
              <option value="pending_approval">Pending Approval</option>
              <option value="rejected">Rejected</option>
              <option value="failed">Failed</option>
              <option value="timed_out">Timed Out</option>
              <option value="fallback">Fallback</option>
            </select>
          </label>
          <label className={styles.aiField}>
            <span>Correlation ID</span>
            <input
              type="text"
              value={correlationFilter}
              onChange={(e) => {
                setCorrelationFilter(e.target.value);
                setPage(1);
              }}
              placeholder="Filter correlation_id"
            />
          </label>
          <label className={styles.aiField}>
            <span>Workflow Run ID</span>
            <input
              type="text"
              value={workflowFilter}
              onChange={(e) => {
                setWorkflowFilter(e.target.value);
                setPage(1);
              }}
              placeholder="Filter workflow UUID"
            />
          </label>
        </div>

        <div className={styles.tableScroll}>
          <table>
            <thead>
              <tr>
                <th>Operation</th>
                <th>Provider / Model / Prompt</th>
                <th>Status</th>
                <th>Tokens / Cost</th>
                <th>Latency / Retries</th>
                <th>Correlation</th>
                <th>Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {traces.map((tr) => (
                <tr
                  key={tr.id}
                  className={selectedTrace?.id === tr.id ? styles.selectedRow : undefined}
                  onClick={() => setSelectedTrace(tr)}
                >
                  <td className={styles.aiMono}>{tr.operation_type}</td>
                  <td>
                    <div className={styles.issueCell}>
                      <strong className={styles.aiMono}>
                        {tr.provider_name}/{tr.model_name}
                      </strong>
                      <small className={styles.aiMono}>prompt={tr.prompt_version}</small>
                    </div>
                  </td>
                  <td>
                    <span
                      className={`${styles.status} ${
                        tr.status === 'succeeded'
                          ? styles.good
                          : tr.status === 'pending_approval' || tr.status === 'fallback'
                          ? styles.warning
                          : styles.danger
                      }`}
                    >
                      {tr.status}
                    </span>
                  </td>
                  <td className={styles.tabular}>
                    {tr.total_tokens} (${Number(tr.estimated_cost_usd).toFixed(6)})
                  </td>
                  <td className={styles.tabular}>
                    {tr.latency_ms} ms · r={tr.retry_count}
                  </td>
                  <td className={styles.aiMono}>{tr.correlation_id || '—'}</td>
                  <td className={styles.mutedCell}>
                    {new Date(tr.created_at).toLocaleString()}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {traces.length === 0 && (
            <div className={styles.emptyState}>
              <p>{loading ? 'Loading execution traces…' : 'No traces matched the active filters.'}</p>
            </div>
          )}
        </div>

        {selectedTrace && (
          <div style={{ padding: '14px 20px', borderTop: '1px solid var(--cv-border)' }}>
            <div className={styles.aiCardHeader} style={{ marginBottom: 8 }}>
              <div>
                <h3>Trace Provenance {selectedTrace.id}</h3>
                <p className={styles.aiMono}>
                  workflow_run_id={selectedTrace.workflow_run_id || 'none'} · tool_execution_id=
                  {selectedTrace.tool_execution_id || 'none'} · rag_log_id=
                  {selectedTrace.rag_retrieval_log_id || 'none'}
                </p>
              </div>
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={() => setSelectedTrace(null)}
              >
                Close
              </button>
            </div>
            <pre className={styles.aiCodeBox}>
              {JSON.stringify(
                {
                  correlation_id: selectedTrace.correlation_id,
                  request_id: selectedTrace.request_id,
                  error_category: selectedTrace.error_category,
                  error_code: selectedTrace.error_code,
                  rag_metadata: selectedTrace.rag_metadata,
                  sanitized_metadata: selectedTrace.sanitized_metadata,
                },
                null,
                2
              )}
            </pre>
          </div>
        )}

        <div className={styles.aiPaginationBar} style={{ padding: '12px 20px' }}>
          <span>
            Page {page} of {Math.max(1, totalPages)}
          </span>
          <div className={styles.aiInlineActions}>
            <button
              type="button"
              className={styles.btnSecondary}
              disabled={page <= 1 || loading}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              Previous
            </button>
            <button
              type="button"
              className={styles.btnSecondary}
              disabled={page >= totalPages || loading}
              onClick={() => setPage((p) => p + 1)}
            >
              Next
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
