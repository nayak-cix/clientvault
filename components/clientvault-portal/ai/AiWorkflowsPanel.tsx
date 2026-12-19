'use client';

import { useCallback, useEffect, useState } from 'react';
import styles from '../portal.module.css';
import { formatApiError, generateIdempotencyKey } from '@/lib/api';
import {
  AgentWorkflowDetailResponse,
  AgentWorkflowRunResponse,
  WorkflowState,
  WorkflowType,
  cancelWorkflow,
  createWorkflowRun,
  decideWorkflowApproval,
  fetchWorkflowDetail,
  fetchWorkflowRuns,
  pauseWorkflow,
  resumeWorkflow,
} from '@/lib/ai-api';
import { ApiPeriodRecord } from '@/lib/api';
import { ClientEntity, ExceptionItem } from '../WorkbenchData';

interface AiWorkflowsPanelProps {
  mode: 'live' | 'demo';
  clients: ClientEntity[];
  periods: ApiPeriodRecord[];
  exceptions: ExceptionItem[];
  exceptionUuidByRef: Record<string, string>;
  activeRoleCode: string | null;
  initialWorkflowType?: WorkflowType;
  initialExceptionUuid?: string;
  initialClientId?: string;
  onInspectTraces?: (workflowRunId: string) => void;
}

const AGENT_DEFINITIONS: {
  type: WorkflowType;
  label: string;
  subtitle: string;
}[] = [
  {
    type: 'financial_investigation',
    label: 'Financial Investigation Agent',
    subtitle: 'Investigates financial exceptions using historical transactions, RAG policies, and root-cause synthesis.',
  },
  {
    type: 'reconciliation_investigation',
    label: 'Reconciliation Agent',
    subtitle: 'Analyzes unmatched transactions and ledger variances; queues sensitive reconciliations via HITL.',
  },
  {
    type: 'document_intelligence',
    label: 'Document Intelligence Agent',
    subtitle: 'Reviews extracted document fields, cross-references vendors, and flags ambiguities for review.',
  },
  {
    type: 'close_coordination',
    label: 'Financial Close Coordinator Agent',
    subtitle: 'Monitors exceptions, reconciliations, and close blockers. Advisory only — never auto-closes periods.',
  },
];

const ACTIVE_RUN_STATES = new Set<WorkflowState>([
  'queued',
  'gathering_evidence',
  'retrieving_knowledge',
  'analyzing',
  'recommending',
  'executing_approved_action',
]);

function stateTone(state: WorkflowState): 'good' | 'warning' | 'danger' | 'neutral' {
  if (state === 'completed') return 'good';
  if (state === 'awaiting_approval' || state === 'paused') return 'warning';
  if (state === 'failed' || state === 'cancelled') return 'danger';
  return 'neutral';
}

export default function AiWorkflowsPanel({
  mode,
  clients,
  periods,
  exceptions,
  exceptionUuidByRef,
  activeRoleCode,
  initialWorkflowType,
  initialExceptionUuid,
  initialClientId,
  onInspectTraces,
}: AiWorkflowsPanelProps) {
  const [workflowType, setWorkflowType] = useState<WorkflowType>(
    initialWorkflowType || 'close_coordination'
  );
  const [clientId, setClientId] = useState<string>(initialClientId || '');
  const [periodId, setPeriodId] = useState<string>('');
  const [exceptionId, setExceptionId] = useState<string>(initialExceptionUuid || '');
  const [documentId, setDocumentId] = useState<string>('');
  const [reconciliationRunId, setReconciliationRunId] = useState<string>('');
  const [objectiveNote, setObjectiveNote] = useState<string>('');
  const [executeSync, setExecuteSync] = useState(true);
  const [pendingIdemKey, setPendingIdemKey] = useState<string | null>(null);

  const [runs, setRuns] = useState<AgentWorkflowRunResponse[]>([]);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const [stateFilter, setStateFilter] = useState<WorkflowState | ''>('');
  const [typeFilter, setTypeFilter] = useState<WorkflowType | ''>('');

  const [selectedDetail, setSelectedDetail] = useState<AgentWorkflowDetailResponse | null>(null);
  const [approvalNotes, setApprovalNotes] = useState('');
  const [cancelReason, setCancelReason] = useState('');

  const [busyList, setBusyList] = useState(false);
  const [busyAction, setBusyAction] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    if (initialWorkflowType) setWorkflowType(initialWorkflowType);
    if (initialClientId) setClientId(initialClientId);
    if (initialExceptionUuid) setExceptionId(initialExceptionUuid);
  }, [initialWorkflowType, initialClientId, initialExceptionUuid]);

  useEffect(() => {
    if (!clientId && clients.length > 0) {
      setClientId(clients[0].id);
    }
  }, [clients, clientId]);

  const clientPeriods = periods.filter((p) => !clientId || p.client_id === clientId);

  const loadRuns = useCallback(async () => {
    if (mode !== 'live') return;
    setBusyList(true);
    try {
      const res = await fetchWorkflowRuns({
        page,
        page_size: 15,
        workflow_type: typeFilter || undefined,
        current_state: stateFilter || undefined,
      });
      setRuns(res.data);
      setTotalPages(res.pagination.total_pages);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to load agent workflows.'));
    } finally {
      setBusyList(false);
    }
  }, [mode, page, typeFilter, stateFilter]);

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  const loadDetail = useCallback(
    async (workflowId: string) => {
      if (mode !== 'live') return;
      try {
        const detail = await fetchWorkflowDetail(workflowId);
        setSelectedDetail(detail);
      } catch (err) {
        setErrorMsg(formatApiError(err, 'Unable to load workflow detail.'));
      }
    },
    [mode]
  );

  // Bounded refresh only while inspecting a currently executing workflow (max 5 polls x 4s).
  useEffect(() => {
    const activeWorkflowId = selectedDetail?.workflow.id;
    const activeState = selectedDetail?.workflow.current_state;
    if (mode !== 'live' || !activeWorkflowId || !activeState || !ACTIVE_RUN_STATES.has(activeState)) {
      return;
    }
    let ticks = 0;
    const timer = window.setInterval(() => {
      ticks += 1;
      if (ticks > 5) {
        window.clearInterval(timer);
        return;
      }
      void loadDetail(activeWorkflowId);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [mode, selectedDetail?.workflow.id, selectedDetail?.workflow.current_state, loadDetail]);

  async function handleStartWorkflow(e: React.FormEvent) {
    e.preventDefault();
    if (mode !== 'live' || busyAction) return;
    if (!clientId) {
      setErrorMsg('Select a Client Entity before starting an agent workflow.');
      return;
    }
    const idemKey = pendingIdemKey ?? generateIdempotencyKey(`wf-${workflowType}`);
    setPendingIdemKey(idemKey);
    setBusyAction(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await createWorkflowRun(
        {
          workflow_type: workflowType,
          client_id: clientId,
          period_id: periodId || null,
          exception_id: exceptionId.trim() || null,
          document_id: documentId.trim() || null,
          reconciliation_run_id: reconciliationRunId.trim() || null,
          input_parameters: objectiveNote.trim()
            ? { operator_note: objectiveNote.trim() }
            : {},
          execute_synchronously: executeSync,
        },
        idemKey
      );
      setPendingIdemKey(null);
      setStatusMsg(
        `Workflow ${res.workflow.id.slice(0, 8)} state: ${res.workflow.current_state}${
          res.idempotentReplay ? ' (idempotent replay)' : ''
        }.`
      );
      await loadRuns();
      await loadDetail(res.workflow.id);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Failed to launch agent workflow.'));
    } finally {
      setBusyAction(false);
    }
  }

  async function handleLifecycleControl(action: 'pause' | 'resume' | 'cancel') {
    if (!selectedDetail || mode !== 'live' || busyAction) return;
    const wf = selectedDetail.workflow;
    setBusyAction(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      if (action === 'pause') {
        await pauseWorkflow(wf.id, wf.version, 'Paused by dashboard operator');
      } else if (action === 'resume') {
        await resumeWorkflow(wf.id, wf.version);
      } else {
        await cancelWorkflow(
          wf.id,
          wf.version,
          cancelReason.trim() || 'Cancelled by dashboard operator'
        );
      }
      setStatusMsg(`Workflow transitioned via ${action}.`);
      await loadRuns();
      await loadDetail(wf.id);
    } catch (err) {
      setErrorMsg(formatApiError(err, `Unable to ${action} workflow.`));
    } finally {
      setBusyAction(false);
    }
  }

  async function handleWorkflowApprovalDecision(decision: 'approved' | 'rejected') {
    if (!selectedDetail || mode !== 'live' || busyAction) return;
    const wf = selectedDetail.workflow;
    if (!wf.pending_approval_request_id) return;
    setBusyAction(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const updated = await decideWorkflowApproval(wf.id, wf.pending_approval_request_id, {
        decision,
        decision_notes: approvalNotes.trim() || undefined,
        resume_immediately: true,
      });
      setSelectedDetail(updated);
      setApprovalNotes('');
      setStatusMsg(`Approval ${decision}; workflow state is now "${updated.workflow.current_state}".`);
      await loadRuns();
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Approval decision failed.'));
    } finally {
      setBusyAction(false);
    }
  }

  const wf = selectedDetail?.workflow ?? null;
  const finalReport = wf?.final_report as
    | {
        verified_facts?: string[];
        retrieved_citations?: Array<Record<string, unknown>>;
        model_hypotheses?: Array<{ summary?: string; confidence?: string } | string>;
        recommendations?: Array<Record<string, unknown>>;
        summary?: string;
      }
    | null
    | undefined;

  return (
    <div className={styles.aiSectionStack}>
      {mode !== 'live' && (
        <div className={styles.aiBannerWarn}>
          <span>
            Standalone preview mode: Persistent agent orchestration and checkpoint resume require a live
            authenticated session.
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

      {statusMsg && (
        <div className={styles.aiBannerOk} role="status">
          <span>{statusMsg}</span>
          <button type="button" className={styles.btnSecondary} onClick={() => setStatusMsg(null)}>
            Dismiss
          </button>
        </div>
      )}

      {/* Agent Workflow Launcher */}
      <section className={styles.aiCard}>
        <div className={styles.aiCardHeader}>
          <div>
            <h3>Launch Governed Financial Agent Workflow</h3>
            <p>
              All agents invoke tools exclusively through Phase 2 ToolExecutionService and pause cleanly for human approval on sensitive actions.
            </p>
          </div>
          <span className={`${styles.status} ${styles.neutral}`}>
            Role: {activeRoleCode || (mode === 'demo' ? 'preview' : 'member')}
          </span>
        </div>

        <div className={styles.aiTabsRow}>
          {AGENT_DEFINITIONS.map((agent) => (
            <button
              key={agent.type}
              type="button"
              className={workflowType === agent.type ? styles.aiTabBtnActive : styles.aiTabBtn}
              onClick={() => {
                setWorkflowType(agent.type);
                setPendingIdemKey(null);
              }}
            >
              {agent.label}
            </button>
          ))}
        </div>

        <p style={{ margin: '0 0 12px', fontSize: 12.5, color: 'var(--cv-ink-secondary)' }}>
          {AGENT_DEFINITIONS.find((a) => a.type === workflowType)?.subtitle}
        </p>

        <form onSubmit={handleStartWorkflow}>
          <div className={styles.aiFormGrid}>
            <label className={styles.aiField}>
              <span>Client Entity *</span>
              <select
                required
                value={clientId}
                onChange={(e) => {
                  setClientId(e.target.value);
                  setPeriodId('');
                  setPendingIdemKey(null);
                }}
              >
                <option value="">Select client…</option>
                {clients.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>

            <label className={styles.aiField}>
              <span>Accounting Period</span>
              <select
                value={periodId}
                onChange={(e) => {
                  setPeriodId(e.target.value);
                  setPendingIdemKey(null);
                }}
              >
                <option value="">Optional / active period</option>
                {clientPeriods.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.period_name} ({p.close_status})
                  </option>
                ))}
              </select>
            </label>

            {workflowType === 'financial_investigation' && (
              <label className={styles.aiField}>
                <span>Exception Target</span>
                <select
                  value={exceptionId}
                  onChange={(e) => {
                    setExceptionId(e.target.value);
                    setPendingIdemKey(null);
                  }}
                >
                  <option value="">Select open exception…</option>
                  {exceptions.map((ex) => {
                    const uuid = exceptionUuidByRef[ex.id];
                    if (!uuid) return null;
                    return (
                      <option key={uuid} value={uuid}>
                        {ex.id} — {ex.issue.slice(0, 48)}
                      </option>
                    );
                  })}
                </select>
              </label>
            )}

            {workflowType === 'document_intelligence' && (
              <label className={styles.aiField}>
                <span>Document UUID</span>
                <input
                  type="text"
                  value={documentId}
                  onChange={(e) => setDocumentId(e.target.value)}
                  placeholder="Optional document UUID"
                />
              </label>
            )}

            {workflowType === 'reconciliation_investigation' && (
              <label className={styles.aiField}>
                <span>Reconciliation Run UUID</span>
                <input
                  type="text"
                  value={reconciliationRunId}
                  onChange={(e) => setReconciliationRunId(e.target.value)}
                  placeholder="Optional reconciliation run UUID"
                />
              </label>
            )}

            <label className={styles.aiField}>
              <span>Investigation Note</span>
              <input
                type="text"
                value={objectiveNote}
                onChange={(e) => setObjectiveNote(e.target.value)}
                placeholder="Optional scope focus or guidance"
              />
            </label>
          </div>

          <div className={styles.aiInlineActions}>
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={executeSync}
                onChange={(e) => setExecuteSync(e.target.checked)}
              />
              Execute stages immediately
            </label>
            <button
              type="submit"
              className={styles.btnPrimary}
              style={{ marginLeft: 0 }}
              disabled={mode !== 'live' || busyAction}
            >
              {busyAction ? 'Orchestrating…' : 'Start Agent Workflow'}
            </button>
          </div>
        </form>
      </section>

      {/* Runs List + Selected Workflow Inspector */}
      <div className={styles.aiSplitGrid}>
        <section className={styles.panelTable}>
          <div className={styles.panelHeader}>
            <div>
              <h2>Workflow Runs ({runs.length})</h2>
              <p>Persistent, checkpointed state-machine executions.</p>
            </div>
            <div className={styles.aiInlineActions}>
              <select
                aria-label="Filter agent type"
                value={typeFilter}
                onChange={(e) => {
                  setTypeFilter(e.target.value as WorkflowType | '');
                  setPage(1);
                }}
              >
                <option value="">All agents</option>
                {AGENT_DEFINITIONS.map((a) => (
                  <option key={a.type} value={a.type}>
                    {a.label}
                  </option>
                ))}
              </select>
              <select
                aria-label="Filter workflow state"
                value={stateFilter}
                onChange={(e) => {
                  setStateFilter(e.target.value as WorkflowState | '');
                  setPage(1);
                }}
              >
                <option value="">All states</option>
                <option value="awaiting_approval">Awaiting Approval</option>
                <option value="completed">Completed</option>
                <option value="paused">Paused</option>
                <option value="queued">Queued</option>
                <option value="failed">Failed</option>
                <option value="cancelled">Cancelled</option>
              </select>
              <button
                type="button"
                className={styles.btnSecondary}
                disabled={mode !== 'live' || busyList}
                onClick={() => void loadRuns()}
              >
                Refresh
              </button>
            </div>
          </div>

          <div className={styles.tableScroll}>
            <table>
              <thead>
                <tr>
                  <th>Agent</th>
                  <th>State</th>
                  <th>Attempts</th>
                  <th>Updated</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => (
                  <tr
                    key={run.id}
                    className={wf?.id === run.id ? styles.selectedRow : undefined}
                    onClick={() => void loadDetail(run.id)}
                  >
                    <td>
                      <div className={styles.issueCell}>
                        <strong>{run.workflow_type.replace(/_/g, ' ')}</strong>
                        <small className={styles.aiMono}>{run.id.slice(0, 8)} · v{run.version}</small>
                      </div>
                    </td>
                    <td>
                      <span className={`${styles.status} ${styles[stateTone(run.current_state)]}`}>
                        {run.current_state.replace(/_/g, ' ')}
                      </span>
                    </td>
                    <td className={styles.tabular}>
                      {run.attempt_count}/{run.max_attempts}
                    </td>
                    <td className={styles.mutedCell}>
                      {new Date(run.updated_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {runs.length === 0 && (
              <div className={styles.emptyState}>
                <p>{busyList ? 'Loading workflows…' : 'No workflow runs found.'}</p>
              </div>
            )}
          </div>

          <div className={styles.aiPaginationBar} style={{ padding: '12px 20px' }}>
            <span>
              Page {page} of {Math.max(1, totalPages)}
            </span>
            <div className={styles.aiInlineActions}>
              <button
                type="button"
                className={styles.btnSecondary}
                disabled={page <= 1 || busyList}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </button>
              <button
                type="button"
                className={styles.btnSecondary}
                disabled={page >= totalPages || busyList}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </button>
            </div>
          </div>
        </section>

        {/* Workflow Detail, Step Provenance & Controls */}
        <section className={styles.aiCard}>
          {!wf ? (
            <div className={styles.emptyState}>
              <p>Select a workflow run to inspect step provenance, evidence, checkpoints, and controls.</p>
            </div>
          ) : (
            <div className={styles.aiSectionStack}>
              <div className={styles.aiCardHeader} style={{ marginBottom: 0 }}>
                <div>
                  <h3>{wf.workflow_type.replace(/_/g, ' ')}</h3>
                  <p className={styles.aiMono}>
                    id={wf.id} · lock v{wf.version}
                  </p>
                </div>
                <span className={`${styles.status} ${styles[stateTone(wf.current_state)]}`}>
                  {wf.current_state.replace(/_/g, ' ')}
                </span>
              </div>

              {wf.failure_reason && (
                <div className={styles.aiBannerError}>
                  <span>
                    Failure ({wf.failure_code || 'error'}): {wf.failure_reason}
                  </span>
                </div>
              )}

              {/* Lifecycle Controls */}
              <div className={styles.aiInlineActions}>
                <button
                  type="button"
                  className={styles.btnSecondary}
                  disabled={busyAction}
                  onClick={() => void loadDetail(wf.id)}
                >
                  Refresh Status
                </button>
                {ACTIVE_RUN_STATES.has(wf.current_state) && wf.current_state !== 'queued' && (
                  <button
                    type="button"
                    className={styles.btnSecondary}
                    disabled={busyAction}
                    onClick={() => void handleLifecycleControl('pause')}
                  >
                    Pause
                  </button>
                )}
                {(wf.current_state === 'paused' ||
                  wf.current_state === 'queued' ||
                  wf.current_state === 'failed') && (
                  <button
                    type="button"
                    className={styles.btnPrimary}
                    style={{ marginLeft: 0 }}
                    disabled={busyAction}
                    onClick={() => void handleLifecycleControl('resume')}
                  >
                    Resume Checkpoint
                  </button>
                )}
                {!['completed', 'failed', 'cancelled'].includes(wf.current_state) && (
                  <>
                    <input
                      type="text"
                      value={cancelReason}
                      onChange={(e) => setCancelReason(e.target.value)}
                      placeholder="Cancellation reason"
                      style={{
                        border: '1px solid var(--cv-border-strong)',
                        borderRadius: 'var(--cv-radius-xs)',
                        padding: '6px 8px',
                        fontSize: 12,
                      }}
                    />
                    <button
                      type="button"
                      className={styles.btnWarn}
                      disabled={busyAction}
                      onClick={() => void handleLifecycleControl('cancel')}
                    >
                      Cancel
                    </button>
                  </>
                )}
                {onInspectTraces && (
                  <button
                    type="button"
                    className={styles.btnSecondary}
                    onClick={() => onInspectTraces(wf.id)}
                  >
                    Inspect Execution Traces
                  </button>
                )}
              </div>

              {/* Pending Workflow Approval Gate */}
              {wf.current_state === 'awaiting_approval' && wf.pending_approval_request_id && (
                <div className={styles.aiBannerWarn} style={{ flexDirection: 'column', alignItems: 'stretch' }}>
                  <div>
                    <strong>Human-in-the-Loop Approval Required</strong>
                    <p style={{ margin: '4px 0 0', fontSize: 12 }}>
                      Approval ID: <code className={styles.aiMono}>{wf.pending_approval_request_id}</code>.
                      Separation of Duties prevents the requester from approving their own request.
                    </p>
                  </div>
                  <div className={styles.aiInlineActions}>
                    <input
                      type="text"
                      value={approvalNotes}
                      onChange={(e) => setApprovalNotes(e.target.value)}
                      placeholder="Decision notes for audit trail..."
                      style={{
                        flex: 1,
                        border: '1px solid var(--cv-border-strong)',
                        borderRadius: 'var(--cv-radius-xs)',
                        padding: '6px 8px',
                        fontSize: 12,
                      }}
                    />
                    <button
                      type="button"
                      className={styles.btnPrimary}
                      style={{ marginLeft: 0 }}
                      disabled={busyAction}
                      onClick={() => void handleWorkflowApprovalDecision('approved')}
                    >
                      Approve &amp; Resume
                    </button>
                    <button
                      type="button"
                      className={styles.btnWarn}
                      disabled={busyAction}
                      onClick={() => void handleWorkflowApprovalDecision('rejected')}
                    >
                      Reject
                    </button>
                  </div>
                </div>
              )}

              {/* Evidence & Investigation Report */}
              {finalReport && (
                <div>
                  {finalReport.summary && (
                    <p style={{ margin: '0 0 8px', fontSize: 13, fontWeight: 500 }}>
                      {finalReport.summary}
                    </p>
                  )}
                  <div className={styles.aiFactBox}>
                    <span className={styles.calloutLabel}>
                      Verified Facts ({finalReport.verified_facts?.length ?? 0})
                    </span>
                    <ul className={styles.aiListCompact}>
                      {(finalReport.verified_facts ?? []).slice(0, 6).map((fact, idx) => (
                        <li key={idx}>{fact}</li>
                      ))}
                    </ul>
                  </div>

                  {finalReport.model_hypotheses && finalReport.model_hypotheses.length > 0 && (
                    <div className={styles.aiHypothesisBox}>
                      <span className={styles.calloutLabel}>Model Hypotheses (Advisory Only)</span>
                      <ul className={styles.aiListCompact}>
                        {finalReport.model_hypotheses.slice(0, 5).map((h, idx) => (
                          <li key={idx}>
                            {typeof h === 'string'
                              ? h
                              : `${h.summary || JSON.stringify(h)} (${h.confidence || 'advisory'})`}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {finalReport.recommendations && finalReport.recommendations.length > 0 && (
                    <div className={styles.aiCitationCard}>
                      <span className={styles.calloutLabel}>Recommendations</span>
                      <pre className={styles.aiCodeBox}>
                        {JSON.stringify(finalReport.recommendations, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              )}

              {/* Chronological Step History */}
              <div>
                <h4 style={{ margin: '0 0 8px', fontSize: 13 }}>
                  Execution Steps ({selectedDetail?.steps.length ?? 0})
                </h4>
                <ol className={styles.auditTimeline}>
                  {(selectedDetail?.steps ?? []).map((step) => (
                    <li key={step.id}>
                      <div className={styles.auditHead}>
                        <strong>
                          #{step.step_order} · {step.agent_name} ({step.from_state} → {step.to_state})
                        </strong>
                        <span className={styles.tabular}>
                          {step.status} · {step.latency_ms} ms
                        </span>
                      </div>
                      <p>
                        Tools executed: {step.tool_execution_ids.length} · Citations:{' '}
                        {step.citations.length} · Attempt #{step.attempt_number}
                      </p>
                      {step.error_detail && (
                        <p className={styles.actionError}>{step.error_detail}</p>
                      )}
                    </li>
                  ))}
                </ol>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
