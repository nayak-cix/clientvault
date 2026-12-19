'use client';

import { useCallback, useEffect, useState } from 'react';
import styles from '../portal.module.css';
import { formatApiError } from '@/lib/api';
import {
  ToolApprovalRequestResponse,
  ToolInvokeResponse,
  decideToolApproval,
  fetchToolApprovals,
} from '@/lib/ai-api';

interface AiApprovalsPanelProps {
  mode: 'live' | 'demo';
  activeMembershipId: string | null;
  activeRoleCode: string | null;
}

export default function AiApprovalsPanel({
  mode,
  activeMembershipId,
  activeRoleCode,
}: AiApprovalsPanelProps) {
  const [approvals, setApprovals] = useState<ToolApprovalRequestResponse[]>([]);
  const [statusFilter, setStatusFilter] = useState('pending');
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);

  const [selected, setSelected] = useState<ToolApprovalRequestResponse | null>(null);
  const [decisionNotes, setDecisionNotes] = useState('');
  const [executeImmediately, setExecuteImmediately] = useState(true);
  const [lastOutcome, setLastOutcome] = useState<ToolInvokeResponse | null>(null);

  const [loading, setLoading] = useState(false);
  const [busyDecide, setBusyDecide] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);

  const loadApprovals = useCallback(async () => {
    if (mode !== 'live') return;
    setLoading(true);
    try {
      const res = await fetchToolApprovals({
        page,
        page_size: 20,
        status: statusFilter || undefined,
      });
      setApprovals(res.data);
      setTotalPages(res.pagination.total_pages);
      if (selected) {
        const refreshed = res.data.find((a) => a.id === selected.id);
        if (refreshed) setSelected(refreshed);
      } else if (res.data.length > 0) {
        setSelected(res.data[0]);
      }
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to load HITL approval queue.'));
    } finally {
      setLoading(false);
    }
  }, [mode, page, statusFilter, selected]);

  useEffect(() => {
    void loadApprovals();
  }, [loadApprovals]);

  async function handleDecision(decision: 'approved' | 'rejected') {
    if (!selected || mode !== 'live' || busyDecide) return;
    if (activeMembershipId && selected.requested_by_membership_id === activeMembershipId) {
      setErrorMsg(
        'Separation of Duties restriction: You cannot approve or reject your own requested action.'
      );
      return;
    }
    setBusyDecide(true);
    setErrorMsg(null);
    setInfoMsg(null);
    setLastOutcome(null);
    try {
      const res = await decideToolApproval(selected.id, {
        decision,
        decision_notes: decisionNotes.trim() || undefined,
        execute_immediately: decision === 'approved' ? executeImmediately : false,
      });
      setSelected(res.approval);
      setLastOutcome(res.execution);
      setDecisionNotes('');
      setInfoMsg(
        `Request ${res.approval.tool_name} marked "${res.approval.status}"${
          res.execution ? ` and executed (${res.execution.status})` : ''
        }.`
      );
      await loadApprovals();
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Approval decision failed.'));
    } finally {
      setBusyDecide(false);
    }
  }

  const isSelfRequested = Boolean(
    selected && activeMembershipId && selected.requested_by_membership_id === activeMembershipId
  );

  return (
    <div className={styles.aiSectionStack}>
      {mode !== 'live' && (
        <div className={styles.aiBannerWarn}>
          <span>
            Standalone preview mode: Human-in-the-loop approvals require a live authenticated session.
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

      <div className={styles.aiSplitGrid}>
        <section className={styles.panelTable}>
          <div className={styles.panelHeader}>
            <div>
              <h2>HITL Approval Queue ({approvals.length})</h2>
              <p>
                Sensitive mutations bound to exact request hashes and Separation of Duties controls.
              </p>
            </div>
            <div className={styles.aiInlineActions}>
              <select
                aria-label="Filter approval status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setPage(1);
                  setSelected(null);
                }}
              >
                <option value="pending">Pending</option>
                <option value="approved">Approved</option>
                <option value="executed">Executed</option>
                <option value="rejected">Rejected</option>
                <option value="">All requests</option>
              </select>
              <button
                type="button"
                className={styles.btnSecondary}
                disabled={mode !== 'live' || loading}
                onClick={() => void loadApprovals()}
              >
                Refresh
              </button>
            </div>
          </div>

          <div className={styles.tableScroll}>
            <table>
              <thead>
                <tr>
                  <th>Action Tool</th>
                  <th>Status</th>
                  <th>Requester</th>
                  <th>Requested At</th>
                </tr>
              </thead>
              <tbody>
                {approvals.map((item) => {
                  const selfOwned =
                    Boolean(activeMembershipId) &&
                    item.requested_by_membership_id === activeMembershipId;
                  return (
                    <tr
                      key={item.id}
                      className={selected?.id === item.id ? styles.selectedRow : undefined}
                      onClick={() => {
                        setSelected(item);
                        setLastOutcome(null);
                        setErrorMsg(null);
                      }}
                    >
                      <td>
                        <div className={styles.issueCell}>
                          <strong className={styles.aiMono}>
                            {item.tool_name}@{item.tool_version}
                          </strong>
                          <small>{item.rationale.slice(0, 90)}</small>
                        </div>
                      </td>
                      <td>
                        <span
                          className={`${styles.status} ${
                            item.status === 'executed' || item.status === 'approved'
                              ? styles.good
                              : item.status === 'pending'
                              ? styles.warning
                              : styles.danger
                          }`}
                        >
                          {item.status}
                        </span>
                      </td>
                      <td className={styles.aiMono}>
                        {item.requested_by_membership_id.slice(0, 8)}
                        {selfOwned ? ' (You · SoD locked)' : ''}
                      </td>
                      <td className={styles.mutedCell}>
                        {new Date(item.created_at).toLocaleString()}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {approvals.length === 0 && (
              <div className={styles.emptyState}>
                <p>{loading ? 'Loading approval requests…' : 'No approval requests in this queue.'}</p>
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

        <section className={styles.aiCard}>
          {!selected ? (
            <div className={styles.emptyState}>
              <p>Select an approval request to inspect exact arguments, provenance, and sign-off controls.</p>
            </div>
          ) : (
            <div className={styles.aiSectionStack}>
              <div className={styles.aiCardHeader} style={{ marginBottom: 0 }}>
                <div>
                  <h3 className={styles.aiMono}>
                    {selected.tool_name}@{selected.tool_version}
                  </h3>
                  <p className={styles.aiMono}>
                    approval_id={selected.id} · v{selected.version}
                  </p>
                </div>
                <span
                  className={`${styles.status} ${
                    selected.status === 'executed' || selected.status === 'approved'
                      ? styles.good
                      : selected.status === 'pending'
                      ? styles.warning
                      : styles.danger
                  }`}
                >
                  {selected.status}
                </span>
              </div>

              <div className={styles.aiFactBox}>
                <span className={styles.calloutLabel}>Business Rationale &amp; Hash Binding</span>
                <p style={{ margin: '4px 0', fontSize: 12.5 }}>{selected.rationale}</p>
                <small className={styles.aiMono}>request_hash={selected.request_hash}</small>
              </div>

              <div>
                <span className={styles.calloutLabel}>Exact Bound Action Payload</span>
                <pre className={styles.aiCodeBox}>
                  {JSON.stringify(selected.action_payload, null, 2)}
                </pre>
              </div>

              {selected.evidence_refs.length > 0 && (
                <div>
                  <span className={styles.calloutLabel}>Supporting Evidence Provenance</span>
                  <pre className={styles.aiCodeBox}>
                    {JSON.stringify(selected.evidence_refs, null, 2)}
                  </pre>
                </div>
              )}

              {selected.status === 'pending' ? (
                <div className={styles.aiSectionStack} style={{ gap: 10 }}>
                  {isSelfRequested && (
                    <div className={styles.aiBannerWarn}>
                      <span>
                        Separation of Duties: Requested by your active membership ({activeMembershipId?.slice(0, 8)}). Another authorized reviewer ({activeRoleCode ? 'not requester' : 'approver'}) must decide.
                      </span>
                    </div>
                  )}

                  <label className={styles.aiField}>
                    <span>Reviewer Decision Notes</span>
                    <textarea
                      value={decisionNotes}
                      onChange={(e) => setDecisionNotes(e.target.value)}
                      placeholder="Enter sign-off justification or rejection reason..."
                    />
                  </label>

                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={executeImmediately}
                      onChange={(e) => setExecuteImmediately(e.target.checked)}
                    />
                    Execute approved action immediately upon approval
                  </label>

                  <div className={styles.aiInlineActions}>
                    <button
                      type="button"
                      className={styles.btnPrimary}
                      style={{ marginLeft: 0 }}
                      disabled={busyDecide || isSelfRequested}
                      onClick={() => void handleDecision('approved')}
                    >
                      {busyDecide ? 'Recording…' : 'Approve Request'}
                    </button>
                    <button
                      type="button"
                      className={styles.btnWarn}
                      disabled={busyDecide || isSelfRequested}
                      onClick={() => void handleDecision('rejected')}
                    >
                      Reject Request
                    </button>
                  </div>
                </div>
              ) : (
                <div className={styles.aiCitationCard}>
                  <span className={styles.calloutLabel}>Recorded Decision</span>
                  <p style={{ margin: '4px 0', fontSize: 12.5 }}>
                    Status: <strong>{selected.status}</strong> · Decided at:{' '}
                    {selected.decided_at ? new Date(selected.decided_at).toLocaleString() : 'n/a'}
                  </p>
                  {selected.decision_notes && (
                    <p style={{ margin: '4px 0', fontSize: 12 }}>{selected.decision_notes}</p>
                  )}
                  {selected.executed_tool_execution_id && (
                    <small className={styles.aiMono}>
                      execution_id={selected.executed_tool_execution_id}
                    </small>
                  )}
                </div>
              )}

              {lastOutcome && (
                <div>
                  <span className={styles.calloutLabel}>Immediate Execution Outcome</span>
                  <pre className={styles.aiCodeBox}>{JSON.stringify(lastOutcome, null, 2)}</pre>
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
