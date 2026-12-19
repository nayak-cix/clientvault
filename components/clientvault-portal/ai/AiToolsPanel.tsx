'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import styles from '../portal.module.css';
import { formatApiError, generateIdempotencyKey } from '@/lib/api';
import {
  ToolDefinitionResponse,
  ToolExecutionRecordResponse,
  ToolInvokeResponse,
  ToolProposeResponse,
  fetchToolCatalog,
  fetchToolExecutions,
  invokeTool,
  proposeTools,
} from '@/lib/ai-api';
import { ClientEntity } from '../WorkbenchData';

interface AiToolsPanelProps {
  mode: 'live' | 'demo';
  clients: ClientEntity[];
  onNavigateApprovals: () => void;
}

export default function AiToolsPanel({
  mode,
  clients,
  onNavigateApprovals,
}: AiToolsPanelProps) {
  const [catalog, setCatalog] = useState<ToolDefinitionResponse[]>([]);
  const [executions, setExecutions] = useState<ToolExecutionRecordResponse[]>([]);
  const [execPage, setExecPage] = useState(1);
  const [execTotalPages, setExecTotalPages] = useState(0);
  const [execStatusFilter, setExecStatusFilter] = useState('');

  const [selectedToolName, setSelectedToolName] = useState<string>('');
  const [argsJsonText, setArgsJsonText] = useState('{}');
  const [rationale, setRationale] = useState('');
  const [pendingIdemKey, setPendingIdemKey] = useState<string | null>(null);
  const [lastInvokeResult, setLastInvokeResult] = useState<ToolInvokeResponse | null>(null);
  const [selectedExecDetail, setSelectedExecDetail] =
    useState<ToolExecutionRecordResponse | null>(null);

  // Proposal generator state (separates untrusted LLM proposal from execution)
  const [proposalObjective, setProposalObjective] = useState('');
  const [proposalClientId, setProposalClientId] = useState('');
  const [proposalResult, setProposalResult] = useState<ToolProposeResponse | null>(null);

  const [loading, setLoading] = useState(false);
  const [busyInvoke, setBusyInvoke] = useState(false);
  const [busyPropose, setBusyPropose] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);

  const selectedTool = useMemo(
    () => catalog.find((t) => t.name === selectedToolName) ?? null,
    [catalog, selectedToolName]
  );

  const loadData = useCallback(async () => {
    if (mode !== 'live') return;
    setLoading(true);
    try {
      const [toolsList, execResp] = await Promise.all([
        fetchToolCatalog(),
        fetchToolExecutions({
          page: execPage,
          page_size: 15,
          status: execStatusFilter || undefined,
        }),
      ]);
      setCatalog(toolsList);
      setExecutions(execResp.data);
      setExecTotalPages(execResp.pagination.total_pages);
      if (!selectedToolName && toolsList.length > 0) {
        const firstAuthorized = toolsList.find((t) => t.actor_authorized) ?? toolsList[0];
        setSelectedToolName(firstAuthorized.name);
      }
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to load governed tools.'));
    } finally {
      setLoading(false);
    }
  }, [mode, execPage, execStatusFilter, selectedToolName]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  function handleSelectTool(tool: ToolDefinitionResponse) {
    setSelectedToolName(tool.name);
    setPendingIdemKey(null);
    setErrorMsg(null);
    setLastInvokeResult(null);
    const props = (tool.input_json_schema?.properties ?? {}) as Record<string, unknown>;
    const skeleton: Record<string, unknown> = {};
    const required = new Set<string>(
      Array.isArray(tool.input_json_schema?.required)
        ? (tool.input_json_schema.required as string[])
        : []
    );
    for (const key of Object.keys(props)) {
      if (required.has(key)) {
        skeleton[key] = key === 'client_id' && clients[0] ? clients[0].id : '';
      }
    }
    setArgsJsonText(JSON.stringify(skeleton, null, 2));
  }

  async function handleExecuteTool() {
    if (mode !== 'live' || !selectedTool || busyInvoke) return;
    let parsedArgs: Record<string, unknown>;
    try {
      const raw = JSON.parse(argsJsonText || '{}');
      if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
        setErrorMsg('Tool arguments must be a JSON object.');
        return;
      }
      parsedArgs = raw as Record<string, unknown>;
    } catch {
      setErrorMsg('Invalid JSON syntax in tool arguments.');
      return;
    }

    const idemKey = pendingIdemKey ?? generateIdempotencyKey(`tool-${selectedTool.name}`);
    setPendingIdemKey(idemKey);
    setBusyInvoke(true);
    setErrorMsg(null);
    setInfoMsg(null);

    try {
      const res = await invokeTool(
        selectedTool.name,
        {
          tool_version: selectedTool.version,
          arguments: parsedArgs,
          rationale: rationale.trim() || null,
        },
        idemKey
      );
      setLastInvokeResult(res);
      setPendingIdemKey(null);
      if (res.status === 'pending_approval') {
        setInfoMsg(
          `Tool "${res.tool_name}" requires human approval. Request ${res.approval_request_id} queued.`
        );
      } else {
        setInfoMsg(
          `Tool "${res.tool_name}" finished (${res.status})${
            res.idempotent_replay ? ' · idempotent replay' : ''
          }.`
        );
      }
      await loadData();
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Tool execution failed.'));
    } finally {
      setBusyInvoke(false);
    }
  }

  async function handleProposeTools() {
    if (mode !== 'live' || busyPropose) return;
    if (proposalObjective.trim().length < 3) {
      setErrorMsg('Enter an objective (at least 3 characters) to generate tool proposals.');
      return;
    }
    setBusyPropose(true);
    setErrorMsg(null);
    try {
      const res = await proposeTools({
        objective: proposalObjective.trim(),
        client_id: proposalClientId || null,
      });
      setProposalResult(res);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to generate tool proposals.'));
    } finally {
      setBusyPropose(false);
    }
  }

  return (
    <div className={styles.aiSectionStack}>
      {mode !== 'live' && (
        <div className={styles.aiBannerWarn}>
          <span>
            Standalone preview mode: Secure tool execution and RBAC/ABAC checks require an active live session.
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
          <div className={styles.aiInlineActions}>
            {lastInvokeResult?.status === 'pending_approval' && (
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={onNavigateApprovals}
              >
                Open HITL Approval Queue
              </button>
            )}
            <button type="button" className={styles.btnSecondary} onClick={() => setInfoMsg(null)}>
              Dismiss
            </button>
          </div>
        </div>
      )}

      <div className={styles.aiSplitGrid}>
        {/* Governed Tool Registry Table */}
        <section className={styles.panelTable}>
          <div className={styles.panelHeader}>
            <div>
              <h2>Governed Tool Registry ({catalog.length})</h2>
              <p>Typed, versioned internal services. Arbitrary SQL/shell execution is prohibited.</p>
            </div>
            <button
              type="button"
              className={styles.btnSecondary}
              disabled={mode !== 'live' || loading}
              onClick={() => void loadData()}
            >
              Refresh
            </button>
          </div>

          <div className={styles.tableScroll}>
            <table>
              <thead>
                <tr>
                  <th>Tool</th>
                  <th>Mode</th>
                  <th>Approval</th>
                  <th>Your Access</th>
                </tr>
              </thead>
              <tbody>
                {catalog.map((t) => {
                  const isSel = t.name === selectedToolName;
                  return (
                    <tr
                      key={`${t.name}@${t.version}`}
                      className={isSel ? styles.selectedRow : undefined}
                      onClick={() => handleSelectTool(t)}
                    >
                      <td>
                        <div className={styles.issueCell}>
                          <strong className={styles.aiMono}>{t.name}</strong>
                          <small>
                            v{t.version} · {t.category}
                          </small>
                        </div>
                      </td>
                      <td>
                        <span
                          className={`${styles.status} ${
                            t.access_mode === 'read_only' ? styles.neutral : styles.warning
                          }`}
                        >
                          {t.access_mode === 'read_only' ? 'Read-only' : 'State-changing'}
                        </span>
                      </td>
                      <td>
                        {t.requires_human_approval ? (
                          <span className={`${styles.status} ${styles.warning}`}>HITL Gate</span>
                        ) : (
                          <span className={styles.mutedCell}>Direct</span>
                        )}
                      </td>
                      <td>
                        <span
                          className={`${styles.status} ${
                            t.actor_authorized ? styles.good : styles.danger
                          }`}
                        >
                          {t.actor_authorized ? 'Authorized' : 'Restricted'}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {catalog.length === 0 && (
              <div className={styles.emptyState}>
                <p>{loading ? 'Loading governed tools…' : 'No tools available.'}</p>
              </div>
            )}
          </div>
        </section>

        {/* Inspector + Validated Invocation */}
        <section className={styles.aiCard}>
          <div className={styles.aiCardHeader}>
            <div>
              <h3>{selectedTool ? `${selectedTool.name} (v${selectedTool.version})` : 'Select a Tool'}</h3>
              <p>
                {selectedTool
                  ? selectedTool.description
                  : 'Select a governed tool to inspect its Pydantic contract and invoke safely.'}
              </p>
            </div>
            {selectedTool && (
              <span
                className={`${styles.status} ${
                  selectedTool.actor_authorized ? styles.good : styles.danger
                }`}
              >
                {selectedTool.actor_authorized ? 'Authorized' : 'Missing RBAC'}
              </span>
            )}
          </div>

          {selectedTool && (
            <>
              <div className={styles.aiInlineActions} style={{ marginBottom: 10 }}>
                <span className={styles.mutedCell}>
                  Required permissions:{' '}
                  <code className={styles.aiMono}>
                    {selectedTool.required_permissions.join(', ') || 'authenticated'}
                  </code>
                </span>
                <span className={styles.mutedCell}>
                  Timeout: {selectedTool.timeout_seconds}s · Retries: {selectedTool.max_retries}
                </span>
              </div>

              <details style={{ marginBottom: 10 }}>
                <summary style={{ cursor: 'pointer', fontSize: 12, fontWeight: 600 }}>
                  Inspect Input JSON Schema
                </summary>
                <pre className={styles.aiCodeBox}>
                  {JSON.stringify(selectedTool.input_json_schema, null, 2)}
                </pre>
              </details>

              <label className={styles.aiField} style={{ marginBottom: 10 }}>
                <span>Typed Arguments (JSON · Validated by Backend Pydantic)</span>
                <textarea
                  className={styles.aiMono}
                  value={argsJsonText}
                  onChange={(e) => {
                    setArgsJsonText(e.target.value);
                    setPendingIdemKey(null);
                  }}
                />
              </label>

              {selectedTool.requires_human_approval && (
                <label className={styles.aiField} style={{ marginBottom: 10 }}>
                  <span>Approval Rationale (Required for HITL Audit Trail)</span>
                  <input
                    type="text"
                    value={rationale}
                    onChange={(e) => setRationale(e.target.value)}
                    placeholder="Document business reason for human reviewer..."
                  />
                </label>
              )}

              <div className={styles.aiInlineActions}>
                <button
                  type="button"
                  className={styles.btnPrimary}
                  style={{ marginLeft: 0 }}
                  disabled={mode !== 'live' || busyInvoke || !selectedTool.actor_authorized}
                  onClick={handleExecuteTool}
                >
                  {busyInvoke
                    ? 'Executing…'
                    : selectedTool.requires_human_approval
                    ? 'Submit via HITL Approval Gate'
                    : 'Execute Read-Only Tool'}
                </button>
                {!selectedTool.actor_authorized && (
                  <span className={styles.actionError} style={{ margin: 0 }}>
                    Your active role lacks required permission ({selectedTool.required_permissions.join(', ')}).
                  </span>
                )}
              </div>

              {lastInvokeResult && (
                <div style={{ marginTop: 12 }}>
                  <div className={styles.aiCitationHead}>
                    <strong>Execution Result: {lastInvokeResult.status}</strong>
                    <span className={styles.mutedCell}>
                      {lastInvokeResult.latency_ms} ms · attempts={lastInvokeResult.attempt_count}
                    </span>
                    {lastInvokeResult.idempotent_replay && (
                      <span className={`${styles.status} ${styles.neutral}`}>Idempotent replay</span>
                    )}
                  </div>
                  <pre className={styles.aiCodeBox}>
                    {JSON.stringify(lastInvokeResult.output, null, 2)}
                  </pre>
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {/* Untrusted LLM Proposal Inspection (Never Auto-Executes) */}
      <section className={styles.aiCard}>
        <div className={styles.aiCardHeader}>
          <div>
            <h3>Untrusted LLM Tool Proposal Inspector</h3>
            <p>
              Generates schema-validated proposals from an objective without executing state changes. Inspect before invoking.
            </p>
          </div>
        </div>
        <div className={styles.aiFormGrid}>
          <label className={styles.aiField} style={{ gridColumn: 'span 2' }}>
            <span>Investigation Objective</span>
            <input
              type="text"
              value={proposalObjective}
              onChange={(e) => setProposalObjective(e.target.value)}
              placeholder="e.g. Inspect open exceptions and unmatched transactions for active close client"
            />
          </label>
          <label className={styles.aiField}>
            <span>Client Context (Optional)</span>
            <select value={proposalClientId} onChange={(e) => setProposalClientId(e.target.value)}>
              <option value="">Firm-wide scope</option>
              {clients.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <button
          type="button"
          className={styles.btnSecondary}
          disabled={mode !== 'live' || busyPropose}
          onClick={handleProposeTools}
        >
          {busyPropose ? 'Generating validated proposals…' : 'Propose Safe Tool Calls'}
        </button>

        {proposalResult && (
          <div style={{ marginTop: 12 }}>
            <p className={styles.mutedCell}>
              Provider: {proposalResult.provider_name} / {proposalResult.model_name} ·{' '}
              {proposalResult.latency_ms} ms · Proposals: {proposalResult.proposals.length}
            </p>
            {proposalResult.proposals.map((p, idx) => (
              <div key={idx} className={styles.aiCitationCard}>
                <div className={styles.aiCitationHead}>
                  <strong className={styles.aiMono}>{p.tool_name}</strong>
                  <span className={`${styles.status} ${styles.neutral}`}>v{p.tool_version}</span>
                  <span
                    className={`${styles.status} ${
                      p.requires_human_approval ? styles.warning : styles.good
                    }`}
                  >
                    {p.requires_human_approval ? 'Requires HITL approval' : p.access_mode}
                  </span>
                  <button
                    type="button"
                    className={styles.btnSecondary}
                    onClick={() => {
                      setSelectedToolName(p.tool_name);
                      setArgsJsonText(JSON.stringify(p.validated_arguments, null, 2));
                      setRationale(p.rationale);
                      setPendingIdemKey(null);
                    }}
                  >
                    Load into Runner
                  </button>
                </div>
                <p style={{ margin: '4px 0', fontSize: 12 }}>{p.rationale}</p>
                <pre className={styles.aiCodeBox}>
                  {JSON.stringify(p.validated_arguments, null, 2)}
                </pre>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Immutable Execution Audit History */}
      <section className={styles.panelTable}>
        <div className={styles.panelHeader}>
          <div>
            <h2>Tool Execution History</h2>
            <p>Append-only execution records with idempotency keys, request hashes, and error details.</p>
          </div>
          <label className={styles.aiField} style={{ minWidth: 160 }}>
            <span>Filter Status</span>
            <select
              value={execStatusFilter}
              onChange={(e) => {
                setExecStatusFilter(e.target.value);
                setExecPage(1);
              }}
            >
              <option value="">All statuses</option>
              <option value="succeeded">Succeeded</option>
              <option value="pending_approval">Pending Approval</option>
              <option value="rejected_auth">Rejected (Auth)</option>
              <option value="rejected_validation">Rejected (Validation)</option>
              <option value="failed">Failed</option>
              <option value="timed_out">Timed Out</option>
            </select>
          </label>
        </div>

        <div className={styles.tableScroll}>
          <table>
            <thead>
              <tr>
                <th>Tool</th>
                <th>Source</th>
                <th>Status</th>
                <th>Latency</th>
                <th>Attempts</th>
                <th>Error / Idempotency</th>
                <th>Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {executions.map((ex) => (
                <tr
                  key={ex.id}
                  className={selectedExecDetail?.id === ex.id ? styles.selectedRow : undefined}
                  onClick={() => setSelectedExecDetail(ex)}
                >
                  <td className={styles.aiMono}>
                    {ex.tool_name}@{ex.tool_version}
                  </td>
                  <td className={styles.mutedCell}>{ex.proposal_source}</td>
                  <td>
                    <span
                      className={`${styles.status} ${
                        ex.status === 'succeeded'
                          ? styles.good
                          : ex.status === 'pending_approval'
                          ? styles.warning
                          : styles.danger
                      }`}
                    >
                      {ex.status}
                    </span>
                  </td>
                  <td className={styles.tabular}>{ex.latency_ms} ms</td>
                  <td className={styles.tabular}>{ex.attempt_count}</td>
                  <td className={styles.mutedCell}>
                    {ex.error_code
                      ? `${ex.error_code}: ${ex.error_detail || ''}`
                      : ex.idempotency_key || 'none'}
                  </td>
                  <td className={styles.mutedCell}>
                    {new Date(ex.created_at).toLocaleString()}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {executions.length === 0 && (
            <div className={styles.emptyState}>
              <p>No tool execution records found for the selected filter.</p>
            </div>
          )}
        </div>

        {selectedExecDetail && (
          <div style={{ padding: '14px 20px', borderTop: '1px solid var(--cv-border)' }}>
            <div className={styles.aiCardHeader} style={{ marginBottom: 8 }}>
              <div>
                <h3>Execution Record {selectedExecDetail.id}</h3>
                <p className={styles.aiMono}>request_hash: {selectedExecDetail.request_hash}</p>
              </div>
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={() => setSelectedExecDetail(null)}
              >
                Close
              </button>
            </div>
            <pre className={styles.aiCodeBox}>
              {JSON.stringify(
                {
                  input_summary: selectedExecDetail.input_summary,
                  output_summary: selectedExecDetail.output_summary,
                  error_code: selectedExecDetail.error_code,
                  error_detail: selectedExecDetail.error_detail,
                },
                null,
                2
              )}
            </pre>
          </div>
        )}

        <div className={styles.aiPaginationBar} style={{ padding: '12px 20px' }}>
          <span>
            Page {execPage} of {Math.max(1, execTotalPages)}
          </span>
          <div className={styles.aiInlineActions}>
            <button
              type="button"
              className={styles.btnSecondary}
              disabled={execPage <= 1 || loading}
              onClick={() => setExecPage((p) => Math.max(1, p - 1))}
            >
              Previous
            </button>
            <button
              type="button"
              className={styles.btnSecondary}
              disabled={execPage >= execTotalPages || loading}
              onClick={() => setExecPage((p) => p + 1)}
            >
              Next
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
