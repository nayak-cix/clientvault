'use client';

import { useCallback, useEffect, useState } from 'react';
import styles from '../portal.module.css';
import { formatApiError } from '@/lib/api';
import {
  AccountingPolicyResponse,
  PolicyCategory,
  RagAnswerResponse,
  RagCitationResponse,
  RagIndexSyncResponse,
  RagRetrieveResponse,
  RagSourceType,
  SensitivityLevel,
  answerRagQuery,
  createAccountingPolicy,
  fetchAccountingPolicies,
  retrieveRagContext,
  syncRagIndex,
} from '@/lib/ai-api';
import { ClientEntity } from '../WorkbenchData';

interface AiKnowledgePanelProps {
  mode: 'live' | 'demo';
  clients: ClientEntity[];
  initialQuery?: string;
}

const SOURCE_TYPE_OPTIONS: { value: RagSourceType; label: string }[] = [
  { value: 'accounting_policy', label: 'Accounting Policies' },
  { value: 'exception', label: 'Financial Exceptions' },
  { value: 'reconciliation_case', label: 'Reconciliation Cases' },
  { value: 'invoice', label: 'Historical Invoices' },
  { value: 'document', label: 'Financial Documents' },
  { value: 'vendor_customer', label: 'Vendors & Customers' },
  { value: 'close_record', label: 'Close Records' },
  { value: 'audit_event', label: 'Audit Events' },
];

export default function AiKnowledgePanel({
  mode,
  clients,
  initialQuery = '',
}: AiKnowledgePanelProps) {
  const [queryText, setQueryText] = useState(
    initialQuery || 'What is the controller approval threshold for invoice variance adjustments?'
  );
  const [clientId, setClientId] = useState<string>('');
  const [selectedSources, setSelectedSources] = useState<RagSourceType[]>([]);
  const [minConfidence, setMinConfidence] = useState('0.15');
  const [topK, setTopK] = useState('6');
  const [maxSensitivity, setMaxSensitivity] = useState<SensitivityLevel>('confidential');

  const [answerResult, setAnswerResult] = useState<RagAnswerResponse | null>(null);
  const [retrieveResult, setRetrieveResult] = useState<RagRetrieveResponse | null>(null);
  const [policies, setPolicies] = useState<AccountingPolicyResponse[]>([]);
  const [syncResult, setSyncResult] = useState<RagIndexSyncResponse | null>(null);

  const [busyQuery, setBusyQuery] = useState(false);
  const [busyPolicies, setBusyPolicies] = useState(false);
  const [busySync, setBusySync] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Policy creation form
  const [showCreatePolicy, setShowCreatePolicy] = useState(false);
  const [policyCode, setPolicyCode] = useState('');
  const [policyTitle, setPolicyTitle] = useState('');
  const [policyCategory, setPolicyCategory] = useState<PolicyCategory>('close_procedure');
  const [policySensitivity, setPolicySensitivity] = useState<SensitivityLevel>('standard');
  const [policyContent, setPolicyContent] = useState('');

  useEffect(() => {
    if (initialQuery) {
      setQueryText(initialQuery);
    }
  }, [initialQuery]);

  const loadPolicies = useCallback(async () => {
    if (mode !== 'live') return;
    setBusyPolicies(true);
    try {
      const rows = await fetchAccountingPolicies(clientId ? { client_id: clientId } : undefined);
      setPolicies(rows);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to load accounting policies.'));
    } finally {
      setBusyPolicies(false);
    }
  }, [mode, clientId]);

  useEffect(() => {
    void loadPolicies();
  }, [loadPolicies]);

  function toggleSourceType(val: RagSourceType) {
    setSelectedSources((prev) =>
      prev.includes(val) ? prev.filter((item) => item !== val) : [...prev, val]
    );
  }

  async function handleRunGroundedQa() {
    if (mode !== 'live' || busyQuery) return;
    const trimmed = queryText.trim();
    if (trimmed.length < 2) {
      setErrorMsg('Enter a financial question (at least 2 characters).');
      return;
    }
    setBusyQuery(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const k = Math.min(50, Math.max(1, Number(topK) || 6));
      const minConf = Math.min(1, Math.max(0, Number(minConfidence) || 0.15));
      const sourceTypes = selectedSources.length > 0 ? selectedSources : undefined;
      const [qa, ret] = await Promise.all([
        answerRagQuery({
          query: trimmed,
          top_k: k,
          client_id: clientId || null,
          source_types: sourceTypes,
          min_confidence: minConf,
        }),
        retrieveRagContext({
          query: trimmed,
          top_k: k,
          client_id: clientId || null,
          source_types: sourceTypes,
          min_confidence: minConf,
          max_sensitivity: maxSensitivity,
        }),
      ]);
      setAnswerResult(qa);
      setRetrieveResult(ret);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to query financial knowledge store.'));
    } finally {
      setBusyQuery(false);
    }
  }

  async function handleSyncIndex() {
    if (mode !== 'live' || busySync) return;
    setBusySync(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await syncRagIndex({
        client_id: clientId || null,
        source_types: selectedSources.length > 0 ? selectedSources : undefined,
        force: false,
      });
      setSyncResult(res);
      setStatusMsg(
        `Index synced: ${res.indexed_count} indexed, ${res.chunk_count} chunk(s), ${res.skipped_unchanged_count} unchanged.`
      );
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Index synchronization failed.'));
    } finally {
      setBusySync(false);
    }
  }

  async function handleCreatePolicy(e: React.FormEvent) {
    e.preventDefault();
    if (mode !== 'live' || busyPolicies) return;
    setBusyPolicies(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const created = await createAccountingPolicy({
        client_id: clientId || null,
        policy_code: policyCode.trim(),
        title: policyTitle.trim(),
        category: policyCategory,
        content_text: policyContent.trim(),
        sensitivity_level: policySensitivity,
      });
      setPolicies((prev) => [created, ...prev]);
      setPolicyCode('');
      setPolicyTitle('');
      setPolicyContent('');
      setShowCreatePolicy(false);
      setStatusMsg(`Policy "${created.policy_code}" created and indexed for retrieval.`);
    } catch (err) {
      setErrorMsg(formatApiError(err, 'Unable to create accounting policy.'));
    } finally {
      setBusyPolicies(false);
    }
  }

  const citations: RagCitationResponse[] =
    answerResult?.retrieved_evidence_citations ?? retrieveResult?.citations ?? [];

  return (
    <div className={styles.aiSectionStack}>
      {mode !== 'live' && (
        <div className={styles.aiBannerWarn}>
          <span>
            Standalone preview mode: Hybrid RAG knowledge retrieval requires an authenticated live
            ClientVault session so document-level ABAC and PostgreSQL FORCE RLS are enforced.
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

      {/* Grounded Query & Hybrid Retrieval Controls */}
      <section className={styles.aiCard}>
        <div className={styles.aiCardHeader}>
          <div>
            <h3>Permission-Aware Financial Knowledge &amp; Grounded Q&amp;A</h3>
            <p>
              Hybrid BM25 + dense vector retrieval filtered by firm RLS, role RBAC, and client/document ABAC.
            </p>
          </div>
          <div className={styles.aiInlineActions}>
            <button
              type="button"
              className={styles.btnSecondary}
              disabled={mode !== 'live' || busySync}
              onClick={handleSyncIndex}
            >
              {busySync ? 'Syncing index…' : 'Sync RAG Index'}
            </button>
          </div>
        </div>

        <div className={styles.aiFormGrid}>
          <label className={styles.aiField} style={{ gridColumn: 'span 2' }}>
            <span>Financial Investigation Question</span>
            <input
              type="text"
              value={queryText}
              onChange={(e) => setQueryText(e.target.value)}
              placeholder="Ask about historical invoices, reconciliation variance, policies, or exceptions..."
            />
          </label>

          <label className={styles.aiField}>
            <span>Client Scope</span>
            <select value={clientId} onChange={(e) => setClientId(e.target.value)}>
              <option value="">All authorized clients</option>
              {clients.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>

          <label className={styles.aiField}>
            <span>Max Sensitivity</span>
            <select
              value={maxSensitivity}
              onChange={(e) => setMaxSensitivity(e.target.value as SensitivityLevel)}
            >
              <option value="standard">Standard</option>
              <option value="restricted">Restricted</option>
              <option value="confidential">Confidential</option>
            </select>
          </label>

          <label className={styles.aiField}>
            <span>Top-K Results</span>
            <input
              type="number"
              min={1}
              max={50}
              value={topK}
              onChange={(e) => setTopK(e.target.value)}
            />
          </label>

          <label className={styles.aiField}>
            <span>Min Confidence Threshold</span>
            <input
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={minConfidence}
              onChange={(e) => setMinConfidence(e.target.value)}
            />
          </label>
        </div>

        <div className={styles.aiInlineActions} style={{ marginBottom: 12 }}>
          <span style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--cv-ink-secondary)' }}>
            Sources:
          </span>
          {SOURCE_TYPE_OPTIONS.map((opt) => {
            const active = selectedSources.includes(opt.value);
            return (
              <button
                key={opt.value}
                type="button"
                className={active ? styles.aiTabBtnActive : styles.aiTabBtn}
                onClick={() => toggleSourceType(opt.value)}
              >
                {opt.label}
              </button>
            );
          })}
        </div>

        <div className={styles.aiInlineActions}>
          <button
            type="button"
            className={styles.btnPrimary}
            style={{ marginLeft: 0 }}
            disabled={mode !== 'live' || busyQuery}
            onClick={handleRunGroundedQa}
          >
            {busyQuery ? 'Retrieving authorized evidence…' : 'Run Grounded Retrieval & Q&A'}
          </button>
          {syncResult && (
            <span className={styles.mutedCell}>
              Last sync: {syncResult.indexed_count} doc(s), {syncResult.chunk_count} chunk(s)
            </span>
          )}
        </div>
      </section>

      {/* Answer + Source Citations Split */}
      {(answerResult || retrieveResult) && (
        <div className={styles.aiSplitGrid}>
          <section className={styles.aiCard}>
            <div className={styles.aiCardHeader}>
              <div>
                <h3>Grounded Synthesis</h3>
                <p>
                  Provider: {answerResult?.provider_name || 'retrieval'} /{' '}
                  {answerResult?.model_name || 'hybrid'} · Top confidence:{' '}
                  <strong className={styles.tabular}>
                    {((answerResult?.top_score ?? retrieveResult?.top_score ?? 0) * 100).toFixed(1)}%
                  </strong>
                </p>
              </div>
              <span
                className={`${styles.status} ${
                  answerResult?.insufficient_evidence ? styles.warning : styles.good
                }`}
              >
                {answerResult?.insufficient_evidence ? 'Insufficient evidence' : 'Evidence-backed'}
              </span>
            </div>

            {answerResult?.insufficient_evidence ? (
              <div className={styles.aiBannerWarn}>
                <span>
                  Insufficient authorized evidence met the minimum confidence threshold (
                  {retrieveResult?.min_confidence ?? minConfidence}). ClientVault refused to fabricate
                  financial facts.
                </span>
              </div>
            ) : null}

            {answerResult?.injection_signals && answerResult.injection_signals.length > 0 && (
              <div className={styles.aiBannerWarn} style={{ marginTop: 10 }}>
                <span>
                  Untrusted document prompt-injection markers neutralized:{' '}
                  {answerResult.injection_signals.join(', ')}
                </span>
              </div>
            )}

            <p style={{ fontSize: 13.5, lineHeight: 1.6, margin: '12px 0' }}>
              {answerResult?.answer || 'No grounded answer returned.'}
            </p>

            <div className={styles.aiFactBox}>
              <span className={styles.calloutLabel}>Verified Facts (Retrieved Records)</span>
              {answerResult && answerResult.verified_facts.length > 0 ? (
                <ul className={styles.aiListCompact}>
                  {answerResult.verified_facts.map((fact, idx) => (
                    <li key={idx}>{fact}</li>
                  ))}
                </ul>
              ) : (
                <p className={styles.emptyInline}>No verified facts met the retrieval threshold.</p>
              )}
            </div>

            <div className={styles.aiHypothesisBox}>
              <span className={styles.calloutLabel}>
                Model-Generated Hypotheses (Advisory Only · Requires Human Verification)
              </span>
              {answerResult && answerResult.model_hypotheses.length > 0 ? (
                <ul className={styles.aiListCompact}>
                  {answerResult.model_hypotheses.map((hyp, idx) => (
                    <li key={idx}>{hyp}</li>
                  ))}
                </ul>
              ) : (
                <p className={styles.emptyInline}>No unverified hypotheses emitted.</p>
              )}
            </div>
          </section>

          <section className={styles.aiCard}>
            <div className={styles.aiCardHeader}>
              <div>
                <h3>Authorized Source Citations ({citations.length})</h3>
                <p>
                  RRF hybrid ranking · Retrieval latency{' '}
                  <span className={styles.tabular}>{retrieveResult?.latency_ms ?? 0} ms</span>
                </p>
              </div>
            </div>

            {citations.length === 0 ? (
              <div className={styles.emptyState}>
                <p>No authorized documents matched this query within your ABAC scope.</p>
              </div>
            ) : (
              citations.map((cit) => (
                <article key={cit.chunk_id} className={styles.aiCitationCard}>
                  <div className={styles.aiCitationHead}>
                    <span className={styles.drawerRef}>[{cit.citation_id}]</span>
                    <strong>{cit.title}</strong>
                    <span className={`${styles.status} ${styles.neutral}`}>{cit.source_type}</span>
                    <span className={`${styles.status} ${styles.warning}`}>
                      {cit.sensitivity_level}
                    </span>
                    <span className={`${styles.tabular} ${styles.mutedCell}`}>
                      Score {(cit.confidence_score * 100).toFixed(1)}% (lex {cit.lexical_score.toFixed(2)} · dense {cit.dense_score.toFixed(2)})
                    </span>
                  </div>
                  <p style={{ margin: 0, fontSize: 12.5, lineHeight: 1.5, color: 'var(--cv-ink-secondary)' }}>
                    {cit.excerpt}
                  </p>
                  <small className={styles.aiMono} style={{ color: 'var(--cv-ink-muted)' }}>
                    source_id={cit.source_id} · chunk #{cit.chunk_index}
                    {cit.page_number ? ` · page ${cit.page_number}` : ''}
                  </small>
                </article>
              ))
            )}
          </section>
        </div>
      )}

      {/* Accounting Policies Library */}
      <section className={styles.panelTable}>
        <div className={styles.panelHeader}>
          <div>
            <h2>Tenant Accounting Policies &amp; Close Rules</h2>
            <p>
              Indexed policy records available to agents and RAG retrieval according to sensitivity level.
            </p>
          </div>
          <div className={styles.aiInlineActions}>
            <button
              type="button"
              className={styles.btnSecondary}
              disabled={mode !== 'live' || busyPolicies}
              onClick={() => void loadPolicies()}
            >
              Refresh Policies
            </button>
            <button
              type="button"
              className={styles.btnPrimary}
              style={{ marginLeft: 0 }}
              disabled={mode !== 'live'}
              onClick={() => setShowCreatePolicy((v) => !v)}
            >
              {showCreatePolicy ? 'Cancel' : 'New Accounting Policy'}
            </button>
          </div>
        </div>

        {showCreatePolicy && (
          <form onSubmit={handleCreatePolicy} style={{ padding: '14px 20px', borderBottom: '1px solid var(--cv-border)' }}>
            <div className={styles.aiFormGrid}>
              <label className={styles.aiField}>
                <span>Policy Code</span>
                <input
                  required
                  minLength={2}
                  maxLength={64}
                  value={policyCode}
                  onChange={(e) => setPolicyCode(e.target.value)}
                  placeholder="POL-RECON-01"
                />
              </label>
              <label className={styles.aiField}>
                <span>Title</span>
                <input
                  required
                  minLength={2}
                  maxLength={255}
                  value={policyTitle}
                  onChange={(e) => setPolicyTitle(e.target.value)}
                  placeholder="Monthly Bank Variance Signoff"
                />
              </label>
              <label className={styles.aiField}>
                <span>Category</span>
                <select
                  value={policyCategory}
                  onChange={(e) => setPolicyCategory(e.target.value as PolicyCategory)}
                >
                  <option value="close_procedure">Close Procedure</option>
                  <option value="reconciliation_threshold">Reconciliation Threshold</option>
                  <option value="approval_matrix">Approval Matrix</option>
                  <option value="revenue_recognition">Revenue Recognition</option>
                  <option value="expense_classification">Expense Classification</option>
                  <option value="tax_compliance">Tax Compliance</option>
                  <option value="general">General</option>
                </select>
              </label>
              <label className={styles.aiField}>
                <span>Sensitivity Level</span>
                <select
                  value={policySensitivity}
                  onChange={(e) => setPolicySensitivity(e.target.value as SensitivityLevel)}
                >
                  <option value="standard">Standard</option>
                  <option value="restricted">Restricted</option>
                  <option value="confidential">Confidential</option>
                </select>
              </label>
            </div>
            <label className={styles.aiField} style={{ marginBottom: 10 }}>
              <span>Policy Rule Content</span>
              <textarea
                required
                minLength={10}
                value={policyContent}
                onChange={(e) => setPolicyContent(e.target.value)}
                placeholder="State authoritative accounting control rule and signoff thresholds..."
              />
            </label>
            <button type="submit" className={styles.btnPrimary} style={{ marginLeft: 0 }} disabled={busyPolicies}>
              {busyPolicies ? 'Saving & Indexing…' : 'Create & Index Policy'}
            </button>
          </form>
        )}

        <div className={styles.tableScroll}>
          <table>
            <thead>
              <tr>
                <th>Code</th>
                <th>Title</th>
                <th>Category</th>
                <th>Sensitivity</th>
                <th>Version</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {policies.map((pol) => (
                <tr key={pol.id}>
                  <td className={styles.aiMono}>{pol.policy_code}</td>
                  <td>
                    <div className={styles.issueCell}>
                      <strong>{pol.title}</strong>
                      <small>{pol.content_text.slice(0, 120)}</small>
                    </div>
                  </td>
                  <td className={styles.mutedCell}>{pol.category}</td>
                  <td>
                    <span className={`${styles.status} ${styles.warning}`}>
                      {pol.sensitivity_level}
                    </span>
                  </td>
                  <td className={styles.tabular}>v{pol.version}</td>
                  <td>
                    <span className={`${styles.status} ${styles.good}`}>{pol.status}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {policies.length === 0 && (
            <div className={styles.emptyState}>
              <p>
                {busyPolicies
                  ? 'Loading firm accounting policies…'
                  : 'No accounting policies indexed yet.'}
              </p>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
