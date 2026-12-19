'use client';

import { useEffect, useState } from 'react';
import styles from './portal.module.css';
import {
  AuditEvent,
  ExceptionClassification,
  ExceptionItem,
  TEAM_MEMBERS,
  UserRole,
} from './WorkbenchData';

interface InvestigationPanelProps {
  item: ExceptionItem | null;
  role: UserRole;
  isLiveMode: boolean;
  auditEvents: AuditEvent[];
  busy?: boolean;
  onClose: () => void;
  onAssign: (id: string, assignee: string) => void;
  onClassify: (id: string, classification: ExceptionClassification) => void;
  onLaunchAiInvestigation?: (item: ExceptionItem) => void;
  onQueryRagKnowledge?: (item: ExceptionItem) => void;
  onAction: (
    id: string,
    actionType: 'request_evidence' | 'mark_reviewed' | 'approve' | 'escalate',
    note: string
  ) => Promise<string | null> | string | null;
}

export default function InvestigationPanel({
  item,
  role,
  isLiveMode,
  auditEvents,
  busy = false,
  onClose,
  onAssign,
  onClassify,
  onLaunchAiInvestigation,
  onQueryRagKnowledge,
  onAction,
}: InvestigationPanelProps) {
  const [tab, setTab] = useState<'evidence' | 'ai' | 'audit'>('evidence');
  const [note, setNote] = useState('');
  const [actionError, setActionError] = useState('');

  useEffect(() => {
    setNote('');
    setActionError('');
  }, [item?.id]);

  useEffect(() => {
    if (!item) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [item, onClose]);

  if (!item) return null;

  const itemAudit = auditEvents.filter((ev) => ev.referenceId === item.id);
  const canApprove = role === 'partner';
  const isAlreadyApproved = item.status === 'Approved';

  async function triggerAction(
    type: 'request_evidence' | 'mark_reviewed' | 'approve' | 'escalate'
  ) {
    setActionError('');
    const err = await onAction(item!.id, type, note.trim());
    if (err) {
      setActionError(err);
    } else {
      setNote('');
    }
  }

  return (
    <aside
      className={styles.drawer}
      aria-label={`Investigation workspace for ${item.id}`}
    >
      <div className={styles.drawerHeader}>
        <div>
          <div className={styles.drawerMetaRow}>
            <span className={styles.drawerRef}>{item.id}</span>
            <span
              className={`${styles.classBadge} ${
                item.classification === 'confirmed_error'
                  ? styles.classConfirmed
                  : styles.classAnomaly
              }`}
            >
              {item.classification === 'confirmed_error'
                ? 'Confirmed accounting error'
                : 'System-detected anomaly'}
            </span>
            <span className={`${styles.status} ${styles[`sev${item.priority}`]}`}>
              {item.priority}
            </span>
          </div>
          <h2 className={styles.drawerTitle}>{item.issue}</h2>
          <p className={styles.drawerSub}>
            {item.client} · {item.sourceAccount} · {item.period}
          </p>
        </div>
        <button
          type="button"
          className={styles.drawerClose}
          onClick={onClose}
          aria-label="Close investigation panel"
        >
          ✕
        </button>
      </div>

      {/* Financial context bar */}
      <div className={styles.drawerContextGrid}>
        <div>
          <span>Impact ({item.currency})</span>
          <strong className={styles.tabular}>{item.amountFormatted}</strong>
        </div>
        <div>
          <span>Materiality</span>
          <strong>{item.materiality}</strong>
        </div>
        <div>
          <span>Ageing</span>
          <strong>{item.age}</strong>
        </div>
        <div>
          <span>Status</span>
          <strong>{item.status}</strong>
        </div>
      </div>

      {/* Why flagged & Required Action */}
      <div className={styles.flagCallout}>
        <div>
          <span className={styles.calloutLabel}>Why flagged</span>
          <p>{item.flaggedReason}</p>
        </div>
        <div>
          <span className={styles.calloutLabel}>Action required</span>
          <p>{item.requiredAction}</p>
        </div>
      </div>

      {/* Assignment & Classification Controls */}
      <div className={styles.controlStrip}>
        <label className={styles.controlField}>
          <span>Assignee</span>
          {isLiveMode ? (
            <input
              type="text"
              readOnly
              value={item.assignee}
              aria-label="Assigned exception owner"
              className={styles.readonlyInput}
            />
          ) : (
            <select
              value={item.assignee}
              onChange={(e) => onAssign(item.id, e.target.value)}
              aria-label="Assign exception owner"
            >
              {TEAM_MEMBERS.map((member) => (
                <option key={member} value={member}>
                  {member}
                </option>
              ))}
            </select>
          )}
        </label>

        <label className={styles.controlField}>
          <span>Classification</span>
          <select
            value={item.classification}
            disabled={busy}
            onChange={(e) =>
              onClassify(item.id, e.target.value as ExceptionClassification)
            }
            aria-label="Exception classification"
          >
            <option value="system_anomaly">System-detected anomaly</option>
            <option value="confirmed_error">Confirmed accounting error</option>
          </select>
        </label>
      </div>

      {/* Drill-down Tabs */}
      <div className={styles.drawerTabs} role="tablist" aria-label="Investigation details">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'evidence'}
          className={tab === 'evidence' ? styles.drawerTabActive : styles.drawerTab}
          onClick={() => setTab('evidence')}
        >
          Evidence &amp; Ledger
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'ai'}
          className={tab === 'ai' ? styles.drawerTabActive : styles.drawerTab}
          onClick={() => setTab('ai')}
        >
          AI Advisory
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'audit'}
          className={tab === 'audit' ? styles.drawerTabActive : styles.drawerTab}
          onClick={() => setTab('audit')}
        >
          Audit Trail ({itemAudit.length})
        </button>
      </div>

      <div className={styles.drawerBody}>
        {tab === 'evidence' && (
          <div className={styles.evidenceView}>
            <div className={styles.compareBox}>
              <div>
                <span className={styles.boxLabel}>{item.sourceSummary.externalLabel}</span>
                <p>{item.sourceSummary.externalValue}</p>
              </div>
              <div>
                <span className={styles.boxLabel}>{item.sourceSummary.ledgerLabel}</span>
                <p>{item.sourceSummary.ledgerValue}</p>
              </div>
            </div>

            <div className={styles.refRow}>
              <span className={styles.boxLabel}>Transaction reference</span>
              <code className={styles.codeRef}>{item.transactionRef}</code>
            </div>

            <div className={styles.refBlock}>
              <span className={styles.boxLabel}>
                {isLiveMode ? 'Linked source records' : 'Linked source artifacts (demo)'}
              </span>
              {item.sourceSummary.evidenceRefs.length === 0 ? (
                <p className={styles.emptyInline}>No linked evidence files recorded yet.</p>
              ) : (
                <div className={styles.artifactList}>
                  {item.sourceSummary.evidenceRefs.map((ref) => (
                    <span key={ref} className={styles.artifactChip}>
                      {ref}
                    </span>
                  ))}
                </div>
              )}
            </div>

            {item.lastComment && (
              <div className={styles.reviewerNoteBox}>
                <span className={styles.boxLabel}>
                  Latest review note · {item.lastReviewer ?? 'Staff'}
                </span>
                <p>{item.lastComment}</p>
              </div>
            )}
          </div>
        )}

        {tab === 'ai' && (
          <div className={styles.aiView}>
            <div className={styles.aiGuardBanner}>
              <strong>Advisory finding — human review required</strong>
              <p>
                AI findings explain matching rationale and probable causes. They never auto-post journal entries or approve accounting adjustments.
              </p>
            </div>

            <div className={styles.aiCard}>
              <div className={styles.aiCardHead}>
                <span>Matching &amp; exception rationale</span>
                <span className={styles.confidencePill}>
                  Confidence: {item.aiFinding.confidence}
                </span>
              </div>
              <p className={styles.aiSummary}>{item.aiFinding.summary}</p>
              <p className={styles.aiDetail}>{item.aiFinding.rationale}</p>
              <p className={styles.aiBasis}>
                <strong>Basis:</strong> {item.aiFinding.confidenceNote}
              </p>
              {(onLaunchAiInvestigation || onQueryRagKnowledge) && (
                <div className={styles.aiInlineActions} style={{ marginTop: 10 }}>
                  {onLaunchAiInvestigation && (
                    <button
                      type="button"
                      className={styles.btnPrimary}
                      style={{ marginLeft: 0 }}
                      onClick={() => onLaunchAiInvestigation(item)}
                    >
                      Launch AI Investigation
                    </button>
                  )}
                  {onQueryRagKnowledge && (
                    <button
                      type="button"
                      className={styles.btnSecondary}
                      onClick={() => onQueryRagKnowledge(item)}
                    >
                      Query RAG Policies
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        {tab === 'audit' && (
          <div className={styles.auditView}>
            {itemAudit.length === 0 ? (
              <p className={styles.emptyInline}>
                No recorded events for {item.id} yet.
              </p>
            ) : (
              <ul className={styles.auditTimeline}>
                {itemAudit.map((ev) => (
                  <li key={ev.id}>
                    <div className={styles.auditHead}>
                      <strong>{ev.action}</strong>
                      <span>{ev.timestamp}</span>
                    </div>
                    <p>{ev.detail}</p>
                    <small>
                      {ev.actor} · {ev.role}
                    </small>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      {/* Review Note & Action Controls */}
      <div className={styles.drawerFooter}>
        <label className={styles.noteInputWrap}>
          <span>Review / audit note</span>
          <textarea
            rows={2}
            value={note}
            disabled={busy}
            onChange={(e) => setNote(e.target.value)}
            placeholder="Record verification rationale, evidence requested, or sign-off note..."
          />
        </label>

        {actionError && (
          <p className={styles.actionError} role="alert">
            {actionError}
          </p>
        )}

        {!canApprove && (
          <div className={styles.permissionNotice} role="status">
            <strong>Permission restriction (Preparer mode):</strong> You can investigate, request evidence, and mark items reviewed. Final partner approval requires Partner / Approver permissions.
          </div>
        )}

        <div className={styles.actionRow}>
          <button
            type="button"
            className={styles.btnSecondary}
            disabled={busy}
            onClick={() => triggerAction('request_evidence')}
          >
            Request Evidence
          </button>
          <button
            type="button"
            className={styles.btnSecondary}
            disabled={busy}
            onClick={() => triggerAction('mark_reviewed')}
          >
            Mark Reviewed
          </button>
          <button
            type="button"
            className={styles.btnWarn}
            disabled={busy}
            onClick={() => triggerAction('escalate')}
          >
            Escalate
          </button>
          <button
            type="button"
            className={styles.btnPrimary}
            disabled={busy || !canApprove || isAlreadyApproved}
            onClick={() => triggerAction('approve')}
            title={
              !canApprove
                ? 'Requires Partner / Approver permission'
                : isAlreadyApproved
                ? 'Already approved'
                : 'Approve resolution decision'
            }
          >
            {isAlreadyApproved ? 'Approved' : 'Approve'}
          </button>
        </div>
      </div>
    </aside>
  );
}
