'use client';

import React, { createContext, useContext, useMemo, useState } from 'react';
import styles from './workbench.module.css';
import {
  CloseDependencyItem,
  DemoAuditEvent,
  ExceptionRecord,
  ExceptionReviewStatus,
  INITIAL_AUDIT_EVENTS,
  INITIAL_CLOSE_DEPENDENCIES,
  INITIAL_EXCEPTION_RECORDS,
  INITIAL_RECONCILIATION_ITEMS,
  MatchStatus,
  ReconciliationItem,
  ReconciliationSource,
  SeverityLevel,
  WORKBENCH_REVIEWERS,
  WorkspaceKey,
} from './workbenchData';

interface WorkbenchContextValue {
  reconciliations: ReconciliationItem[];
  exceptions: ExceptionRecord[];
  dependencies: CloseDependencyItem[];
  auditEvents: DemoAuditEvent[];
  selectedRecId: string;
  setSelectedRecId: (id: string) => void;
  selectedExceptionId: string;
  setSelectedExceptionId: (id: string) => void;
  partnerSignedOff: boolean;
  updateExceptionStatus: (id: string, nextStatus: ExceptionReviewStatus) => void;
  updateExceptionAssignee: (id: string, assignee: string) => void;
  togglePartnerSignoff: () => void;
  resetDemoState: () => void;
}

const WorkbenchContext = createContext<WorkbenchContextValue | null>(null);

export function WorkbenchDemoProvider({ children }: { children: React.ReactNode }) {
  const [reconciliations] = useState<ReconciliationItem[]>(INITIAL_RECONCILIATION_ITEMS);
  const [exceptions, setExceptions] = useState<ExceptionRecord[]>(INITIAL_EXCEPTION_RECORDS);
  const [dependencies, setDependencies] = useState<CloseDependencyItem[]>(
    INITIAL_CLOSE_DEPENDENCIES
  );
  const [auditEvents, setAuditEvents] = useState<DemoAuditEvent[]>(INITIAL_AUDIT_EVENTS);
  const [selectedRecId, setSelectedRecId] = useState<string>('REC-103');
  const [selectedExceptionId, setSelectedExceptionId] = useState<string>('EX-2041');
  const [partnerSignedOff, setPartnerSignedOff] = useState<boolean>(false);

  function appendAudit(reference: string, action: string, detail: string, actor = 'Arjun Nair') {
    setAuditEvents((prev) => [
      {
        id: `EV-${305 + prev.length}`,
        timestamp: '08 Dec 2026 · Just now',
        actor,
        role: 'Partner / Reviewer (Demo)',
        reference,
        action,
        detail,
      },
      ...prev,
    ]);
  }

  function updateExceptionStatus(id: string, nextStatus: ExceptionReviewStatus) {
    const target = exceptions.find((ex) => ex.id === id);
    if (!target || target.reviewStatus === nextStatus) return;

    setExceptions((prev) =>
      prev.map((ex) => (ex.id === id ? { ...ex, reviewStatus: nextStatus } : ex))
    );

    if (nextStatus === 'Approved' && id === 'EX-2041') {
      setDependencies((prev) =>
        prev.map((dep) =>
          dep.id === 'DEP-02'
            ? { ...dep, outstandingCount: 0, approvalState: 'Verified' }
            : dep
        )
      );
    }

    appendAudit(
      id,
      `Status → ${nextStatus}`,
      `Updated ${target.title} (${target.client}) to ${nextStatus} in illustrative preview.`
    );
  }

  function updateExceptionAssignee(id: string, assignee: string) {
    const target = exceptions.find((ex) => ex.id === id);
    if (!target || target.assignee === assignee) return;

    setExceptions((prev) =>
      prev.map((ex) => (ex.id === id ? { ...ex, assignee } : ex))
    );
    appendAudit(
      id,
      'Reviewer assigned',
      `Assigned ${id} to ${assignee} in illustrative preview.`
    );
  }

  function togglePartnerSignoff() {
    const next = !partnerSignedOff;
    setPartnerSignedOff(next);
    appendAudit(
      'DEC-2026-CLOSE',
      next ? 'Partner sign-off recorded' : 'Sign-off reset',
      next
        ? 'Authorised partner recorded period close approval in demonstration audit log.'
        : 'Partner sign-off demonstration state reset.'
    );
  }

  function resetDemoState() {
    setExceptions(INITIAL_EXCEPTION_RECORDS);
    setDependencies(INITIAL_CLOSE_DEPENDENCIES);
    setAuditEvents(INITIAL_AUDIT_EVENTS);
    setPartnerSignedOff(false);
    setSelectedRecId('REC-103');
    setSelectedExceptionId('EX-2041');
  }

  return (
    <WorkbenchContext.Provider
      value={{
        reconciliations,
        exceptions,
        dependencies,
        auditEvents,
        selectedRecId,
        setSelectedRecId,
        selectedExceptionId,
        setSelectedExceptionId,
        partnerSignedOff,
        updateExceptionStatus,
        updateExceptionAssignee,
        togglePartnerSignoff,
        resetDemoState,
      }}
    >
      {children}
    </WorkbenchContext.Provider>
  );
}

export function useWorkbenchDemo(): WorkbenchContextValue {
  const ctx = useContext(WorkbenchContext);
  if (!ctx) {
    throw new Error('FinancialWorkbench must be used inside WorkbenchDemoProvider or standalone.');
  }
  return ctx;
}

const useWorkbenchState = useWorkbenchDemo;

function matchPillClass(status: MatchStatus): string {
  switch (status) {
    case 'Matched':
      return 'cv-pill cv-pill-ok';
    case 'Timing Difference':
      return 'cv-pill cv-pill-warn';
    case 'Partial Match':
      return 'cv-pill cv-pill-review';
    case 'Unmatched':
      return 'cv-pill cv-pill-danger';
  }
}

function severityPillClass(severity: SeverityLevel | 'None'): string {
  switch (severity) {
    case 'Critical':
    case 'High':
      return 'cv-pill cv-pill-danger';
    case 'Medium':
      return 'cv-pill cv-pill-warn';
    case 'Low':
      return 'cv-pill cv-pill-review';
    default:
      return 'cv-pill cv-pill-stone';
  }
}

function exceptionStatusPillClass(status: ExceptionReviewStatus): string {
  switch (status) {
    case 'Approved':
      return 'cv-pill cv-pill-ok';
    case 'Reviewed':
      return 'cv-pill cv-pill-review';
    case 'Evidence Requested':
      return 'cv-pill cv-pill-warn';
    case 'Escalated':
      return 'cv-pill cv-pill-danger';
    default:
      return 'cv-pill cv-pill-stone';
  }
}

function dependencyPillClass(state: CloseDependencyItem['approvalState']): string {
  switch (state) {
    case 'Verified':
      return 'cv-pill cv-pill-ok';
    case 'Awaiting Sign-off':
      return 'cv-pill cv-pill-teal';
    case 'Pending Review':
      return 'cv-pill cv-pill-warn';
    case 'Blocked':
      return 'cv-pill cv-pill-danger';
  }
}

interface FinancialWorkbenchProps {
  workspaceMode?: 'unified' | WorkspaceKey;
  initialWorkspace?: WorkspaceKey;
  title?: string;
  subtitle?: string;
  onJumpToExceptions?: (exceptionId: string) => void;
}

function FinancialWorkbenchInner({
  workspaceMode = 'unified',
  initialWorkspace = 'reconciliation',
  title = 'ClientVault Financial Operations Workbench',
  subtitle = 'Dec 2026 Close Period · Arbor & Co. Portfolio',
  onJumpToExceptions,
}: FinancialWorkbenchProps) {
  const {
    reconciliations,
    exceptions,
    dependencies,
    auditEvents,
    selectedRecId,
    setSelectedRecId,
    selectedExceptionId,
    setSelectedExceptionId,
    partnerSignedOff,
    updateExceptionStatus,
    updateExceptionAssignee,
    togglePartnerSignoff,
    resetDemoState,
  } = useWorkbenchState();

  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceKey>(
    workspaceMode === 'unified' ? initialWorkspace : workspaceMode
  );

  // Reconciliation filters & sorting
  const [sourceFilter, setSourceFilter] = useState<ReconciliationSource>('All');
  const [recQuery, setRecQuery] = useState('');
  const [recSort, setRecSort] = useState<'variance_desc' | 'status' | 'source'>('variance_desc');

  // Exception filters & investigation tabs
  const [sevFilter, setSevFilter] = useState<'All' | SeverityLevel>('All');
  const [statusFilter, setStatusFilter] = useState<'All' | ExceptionReviewStatus>('All');
  const [exQuery, setExQuery] = useState('');
  const [investigationTab, setInvestigationTab] = useState<'evidence' | 'cause' | 'next'>('evidence');

  const currentWorkspace: WorkspaceKey =
    workspaceMode === 'unified' ? activeWorkspace : workspaceMode;

  const filteredReconciliations = useMemo(() => {
    const q = recQuery.trim().toLowerCase();
    const list = reconciliations.filter((row) => {
      if (sourceFilter !== 'All' && row.sourceType !== sourceFilter) return false;
      if (!q) return true;
      return `${row.id} ${row.client} ${row.account} ${row.crossRef} ${row.evidenceRef} ${row.matchStatus}`
        .toLowerCase()
        .includes(q);
    });

    return [...list].sort((a, b) => {
      if (recSort === 'variance_desc') return b.varianceNumeric - a.varianceNumeric;
      if (recSort === 'status') return a.matchStatus.localeCompare(b.matchStatus);
      return a.sourceType.localeCompare(b.sourceType);
    });
  }, [reconciliations, sourceFilter, recQuery, recSort]);

  const filteredExceptions = useMemo(() => {
    const q = exQuery.trim().toLowerCase();
    return exceptions.filter((ex) => {
      if (sevFilter !== 'All' && ex.severity !== sevFilter) return false;
      if (statusFilter !== 'All' && ex.reviewStatus !== statusFilter) return false;
      if (!q) return true;
      return `${ex.id} ${ex.title} ${ex.client} ${ex.category} ${ex.invoiceReference} ${ex.bankRemittanceRef}`
        .toLowerCase()
        .includes(q);
    });
  }, [exceptions, sevFilter, statusFilter, exQuery]);

  const selectedRec =
    reconciliations.find((r) => r.id === selectedRecId) ??
    filteredReconciliations[0] ??
    reconciliations[0];

  const selectedException =
    exceptions.find((e) => e.id === selectedExceptionId) ??
    filteredExceptions[0] ??
    exceptions[0];

  const matchedCount = reconciliations.filter((r) => r.matchStatus === 'Matched').length;
  const openExceptionsCount = exceptions.filter((e) => e.reviewStatus !== 'Approved').length;
  const unresolvedExposure = exceptions
    .filter((e) => e.reviewStatus !== 'Approved')
    .reduce((sum, e) => sum + e.exposureNumeric, 0);
  const materialUnresolvedCount = exceptions.filter(
    (e) => (e.severity === 'Critical' || e.severity === 'High') && e.reviewStatus !== 'Approved'
  ).length;

  const readinessPercent = useMemo(() => {
    const resolvedOrApproved = exceptions.filter(
      (e) => e.reviewStatus === 'Approved' || e.reviewStatus === 'Reviewed'
    ).length;
    const base = 58 + Math.round((resolvedOrApproved / exceptions.length) * 34);
    return partnerSignedOff ? 100 : Math.min(96, base);
  }, [exceptions, partnerSignedOff]);

  function handleInspectException(exId: string) {
    setSelectedExceptionId(exId);
    if (workspaceMode === 'unified') {
      setActiveWorkspace('exceptions');
    } else if (onJumpToExceptions) {
      onJumpToExceptions(exId);
    }
  }

  return (
    <div className={styles.workbenchShell} role="region" aria-label={title}>
      <div className={styles.workbenchInner}>
        {/* Unified Chrome Header */}
        <div className={styles.topBar}>
          <div className={styles.topIdentity}>
            <strong className={styles.topTitle}>{title}</strong>
            <span className={styles.topMeta}>{subtitle}</span>
          </div>
          <div className={styles.topBadges}>
            <span className={styles.demoNote}>Illustrative demonstration data</span>
            <button
              type="button"
              className={styles.smallActionBtn}
              onClick={resetDemoState}
              title="Reset demonstration interactions"
            >
              Reset preview
            </button>
          </div>
        </div>

        {/* Workspace Navigation */}
        <div className={styles.workspaceBar}>
          {workspaceMode === 'unified' ? (
            <div
              className={styles.segmentedNav}
              role="tablist"
              aria-label="Financial operations workspaces"
            >
              <button
                type="button"
                role="tab"
                aria-selected={currentWorkspace === 'reconciliation'}
                className={`${styles.segmentBtn} ${
                  currentWorkspace === 'reconciliation' ? styles.segmentBtnActive : ''
                }`}
                onClick={() => setActiveWorkspace('reconciliation')}
              >
                Reconciliation
                <span className={styles.segmentCount}>{reconciliations.length}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={currentWorkspace === 'exceptions'}
                className={`${styles.segmentBtn} ${
                  currentWorkspace === 'exceptions' ? styles.segmentBtnActive : ''
                }`}
                onClick={() => setActiveWorkspace('exceptions')}
              >
                Exceptions
                <span className={styles.segmentCount}>{openExceptionsCount}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={currentWorkspace === 'close'}
                className={`${styles.segmentBtn} ${
                  currentWorkspace === 'close' ? styles.segmentBtnActive : ''
                }`}
                onClick={() => setActiveWorkspace('close')}
              >
                Close readiness
                <span className={styles.segmentCount}>{readinessPercent}%</span>
              </button>
            </div>
          ) : (
            <div className={styles.topIdentity}>
              <span className="cv-pill cv-pill-teal">
                {currentWorkspace === 'reconciliation'
                  ? 'Workspace 01 · Reconciliation'
                  : currentWorkspace === 'exceptions'
                  ? 'Workspace 02 · Exceptions'
                  : 'Workspace 03 · Close readiness'}
              </span>
              <span className={styles.workspaceHint}>
                Shared ClientVault operations workbench · Select rows or tabs to inspect
              </span>
            </div>
          )}

          <span className={styles.workspaceHint}>
            Human approval required · No auto-posted entries
          </span>
        </div>

        {/* Unified KPI Summary Strip */}
        <div className={styles.kpiStrip}>
          <div className={styles.kpiCell}>
            <span className={styles.kpiLabel}>Sources reconciled</span>
            <strong className={styles.kpiValue}>
              {matchedCount} / {reconciliations.length}
            </strong>
            <span className={styles.kpiSub}>Bank, GL, AP &amp; Settlements</span>
          </div>
          <div className={styles.kpiCell}>
            <span className={styles.kpiLabel}>Open exceptions</span>
            <strong className={styles.kpiValue}>{openExceptionsCount}</strong>
            <span className={styles.kpiSub}>
              {materialUnresolvedCount} high / critical priority
            </span>
          </div>
          <div className={styles.kpiCell}>
            <span className={styles.kpiLabel}>Quantified exposure</span>
            <strong className={styles.kpiValue}>
              ₹ {unresolvedExposure.toLocaleString('en-IN')}
            </strong>
            <span className={styles.kpiSub}>From linked source records</span>
          </div>
          <div className={styles.kpiCell}>
            <span className={styles.kpiLabel}>Close readiness</span>
            <strong className={styles.kpiValue}>{readinessPercent}%</strong>
            <span className={styles.kpiSub}>
              {partnerSignedOff ? 'Partner sign-off logged' : 'Awaiting partner sign-off'}
            </span>
          </div>
        </div>

        {/* WORKSPACE 1: RECONCILIATION */}
        {currentWorkspace === 'reconciliation' && (
          <>
            <div className={styles.toolbar}>
              <div className={styles.filterChips} role="group" aria-label="Filter by financial source">
                {(
                  [
                    'All',
                    'Bank Statement',
                    'General Ledger',
                    'Accounts Payable',
                    'Settlements',
                  ] as ReconciliationSource[]
                ).map((src) => (
                  <button
                    key={src}
                    type="button"
                    className={`${styles.filterChip} ${
                      sourceFilter === src ? styles.filterChipActive : ''
                    }`}
                    onClick={() => setSourceFilter(src)}
                  >
                    {src}
                  </button>
                ))}
              </div>

              <div className={styles.toolbarControls}>
                <input
                  type="search"
                  className={styles.searchInput}
                  value={recQuery}
                  onChange={(e) => setRecQuery(e.target.value)}
                  placeholder="Search account, ref, client…"
                  aria-label="Search reconciliation records"
                />
                <select
                  className={styles.selectInput}
                  value={recSort}
                  onChange={(e) =>
                    setRecSort(e.target.value as 'variance_desc' | 'status' | 'source')
                  }
                  aria-label="Sort reconciliation rows"
                >
                  <option value="variance_desc">Sort: Variance (High–Low)</option>
                  <option value="status">Sort: Match status</option>
                  <option value="source">Sort: Source type</option>
                </select>
              </div>
            </div>

            <div className={styles.splitGrid}>
              <div className={styles.mainPane}>
                <div className={styles.tableWrap}>
                  <table className={styles.dataTable}>
                    <thead>
                      <tr>
                        <th>Account &amp; Source</th>
                        <th>Cross-System Ref</th>
                        <th>Ledger / External</th>
                        <th>Variance</th>
                        <th>Severity</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredReconciliations.map((row) => {
                        const isSelected = selectedRec?.id === row.id;
                        return (
                          <tr
                            key={row.id}
                            className={`${styles.dataRow} ${
                              isSelected ? styles.dataRowSelected : ''
                            }`}
                            onClick={() => setSelectedRecId(row.id)}
                          >
                            <td className={styles.primaryCell}>
                              <strong>{row.account}</strong>
                              <small>
                                {row.client} · {row.sourceType}
                              </small>
                            </td>
                            <td>
                              <span className={styles.monoCode}>{row.crossRef}</span>
                              <span className={styles.amountSub}>Evid: {row.evidenceRef}</span>
                            </td>
                            <td>
                              <span className={styles.amountCell}>{row.ledgerAmount}</span>
                              <span className={styles.amountSub}>Ext: {row.externalAmount}</span>
                            </td>
                            <td className={styles.amountCell}>{row.varianceAmount}</td>
                            <td>
                              <span className={severityPillClass(row.severity)}>
                                {row.severity === 'None' ? 'Clear' : row.severity}
                              </span>
                            </td>
                            <td>
                              <span className={matchPillClass(row.matchStatus)}>
                                {row.matchStatus}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  {filteredReconciliations.length === 0 && (
                    <div className={styles.emptyTable}>
                      No illustrative reconciliation records match your current filter.
                    </div>
                  )}
                </div>
              </div>

              {selectedRec && (
                <aside className={styles.inspectorPane} aria-label="Selected reconciliation inspection">
                  <div className={styles.inspectorHead}>
                    <div>
                      <span className={styles.monoCode}>
                        {selectedRec.id} · {selectedRec.sourceType}
                      </span>
                      <h3>{selectedRec.sourcePair}</h3>
                      <p>
                        {selectedRec.client} · {selectedRec.period}
                      </p>
                    </div>
                    <span className={matchPillClass(selectedRec.matchStatus)}>
                      {selectedRec.matchStatus}
                    </span>
                  </div>

                  <div className={styles.inspectorBody}>
                    <div className={styles.compareCardGrid}>
                      <div className={styles.compareCard}>
                        <span>Accounting Ledger</span>
                        <strong>{selectedRec.ledgerAmount}</strong>
                        <small>{selectedRec.ledgerEntryRef}</small>
                      </div>
                      <div className={styles.compareCard}>
                        <span>External / Source</span>
                        <strong>{selectedRec.externalAmount}</strong>
                        <small>{selectedRec.externalRecordRef}</small>
                      </div>
                    </div>

                    <div className={styles.detailBox}>
                      <span className={styles.detailBoxLabel}>Reconciliation Finding</span>
                      <p>{selectedRec.rationale}</p>
                    </div>

                    <div className={styles.detailBox}>
                      <span className={styles.detailBoxLabel}>Linked Evidence &amp; Reference</span>
                      <div className={styles.evidenceChips}>
                        <span className={styles.evidenceChip}>{selectedRec.crossRef}</span>
                        <span className={styles.evidenceChip}>{selectedRec.evidenceRef}</span>
                      </div>
                    </div>

                    {selectedRec.linkedExceptionId && (
                      <div className={styles.actionStrip}>
                        <button
                          type="button"
                          className={`${styles.smallActionBtn} ${styles.smallActionPrimary}`}
                          onClick={() => handleInspectException(selectedRec.linkedExceptionId!)}
                        >
                          Investigate {selectedRec.linkedExceptionId} →
                        </button>
                      </div>
                    )}
                  </div>
                </aside>
              )}
            </div>
          </>
        )}

        {/* WORKSPACE 2: EXCEPTIONS */}
        {currentWorkspace === 'exceptions' && (
          <>
            <div className={styles.toolbar}>
              <div className={styles.filterChips} role="group" aria-label="Filter by severity">
                {(['All', 'Critical', 'High', 'Medium', 'Low'] as const).map((sev) => (
                  <button
                    key={sev}
                    type="button"
                    className={`${styles.filterChip} ${
                      sevFilter === sev ? styles.filterChipActive : ''
                    }`}
                    onClick={() => setSevFilter(sev)}
                  >
                    {sev === 'All' ? 'All severities' : sev}
                  </button>
                ))}
              </div>

              <div className={styles.toolbarControls}>
                <input
                  type="search"
                  className={styles.searchInput}
                  value={exQuery}
                  onChange={(e) => setExQuery(e.target.value)}
                  placeholder="Search exception, invoice, ref…"
                  aria-label="Search exceptions"
                />
                <select
                  className={styles.selectInput}
                  value={statusFilter}
                  onChange={(e) =>
                    setStatusFilter(e.target.value as 'All' | ExceptionReviewStatus)
                  }
                  aria-label="Filter by review status"
                >
                  <option value="All">All statuses</option>
                  <option value="Open">Open</option>
                  <option value="Evidence Requested">Evidence Requested</option>
                  <option value="Reviewed">Reviewed</option>
                  <option value="Approved">Approved</option>
                  <option value="Escalated">Escalated</option>
                </select>
              </div>
            </div>

            <div className={styles.splitGrid}>
              <div className={styles.mainPane}>
                <div className={styles.tableWrap}>
                  <table className={styles.dataTable}>
                    <thead>
                      <tr>
                        <th>Ref &amp; Category</th>
                        <th>Exception &amp; Client</th>
                        <th>Exposure</th>
                        <th>Severity</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredExceptions.map((ex) => {
                        const isSelected = selectedException?.id === ex.id;
                        return (
                          <tr
                            key={ex.id}
                            className={`${styles.dataRow} ${
                              isSelected ? styles.dataRowSelected : ''
                            }`}
                            onClick={() => setSelectedExceptionId(ex.id)}
                          >
                            <td>
                              <span className={styles.monoCode}>{ex.id}</span>
                              <span className={styles.amountSub}>{ex.category}</span>
                            </td>
                            <td className={styles.primaryCell}>
                              <strong>{ex.title}</strong>
                              <small>
                                {ex.client} · {ex.assignee}
                              </small>
                            </td>
                            <td className={styles.amountCell}>
                              {ex.exposureAmount}
                              <span className={styles.amountSub}>{ex.period}</span>
                            </td>
                            <td>
                              <span className={severityPillClass(ex.severity)}>{ex.severity}</span>
                            </td>
                            <td>
                              <span className={exceptionStatusPillClass(ex.reviewStatus)}>
                                {ex.reviewStatus}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  {filteredExceptions.length === 0 && (
                    <div className={styles.emptyTable}>
                      No illustrative exceptions match the active filters.
                    </div>
                  )}
                </div>
              </div>

              {selectedException && (
                <aside
                  className={styles.inspectorPane}
                  aria-label={`Exception investigation for ${selectedException.id}`}
                >
                  <div className={styles.inspectorHead}>
                    <div>
                      <span className={styles.monoCode}>
                        {selectedException.id} · {selectedException.category}
                      </span>
                      <h3>{selectedException.title}</h3>
                      <p>
                        {selectedException.client} · Exposure {selectedException.exposureAmount}
                      </p>
                    </div>
                    <span className={exceptionStatusPillClass(selectedException.reviewStatus)}>
                      {selectedException.reviewStatus}
                    </span>
                  </div>

                  <div className={styles.subTabs} role="tablist" aria-label="Investigation panels">
                    <button
                      type="button"
                      role="tab"
                      aria-selected={investigationTab === 'evidence'}
                      className={`${styles.subTabBtn} ${
                        investigationTab === 'evidence' ? styles.subTabBtnActive : ''
                      }`}
                      onClick={() => setInvestigationTab('evidence')}
                    >
                      Evidence &amp; Links
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={investigationTab === 'cause'}
                      className={`${styles.subTabBtn} ${
                        investigationTab === 'cause' ? styles.subTabBtnActive : ''
                      }`}
                      onClick={() => setInvestigationTab('cause')}
                    >
                      Likely Cause
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={investigationTab === 'next'}
                      className={`${styles.subTabBtn} ${
                        investigationTab === 'next' ? styles.subTabBtnActive : ''
                      }`}
                      onClick={() => setInvestigationTab('next')}
                    >
                      Next Step
                    </button>
                  </div>

                  <div className={styles.inspectorBody} role="tabpanel">
                    {investigationTab === 'evidence' && (
                      <>
                        <div className={styles.detailBox}>
                          <span className={styles.detailBoxLabel}>Linked Ledger Entries</span>
                          <div className={styles.evidenceChips}>
                            {selectedException.linkedLedgerEntries.map((entry) => (
                              <span key={entry} className={styles.evidenceChip}>
                                {entry}
                              </span>
                            ))}
                          </div>
                        </div>

                        <div className={styles.compareCardGrid}>
                          <div className={styles.compareCard}>
                            <span>Invoice Reference</span>
                            <small>{selectedException.invoiceReference}</small>
                          </div>
                          <div className={styles.compareCard}>
                            <span>Bank Remittance Ref</span>
                            <small>{selectedException.bankRemittanceRef}</small>
                          </div>
                        </div>

                        <div className={styles.detailBox}>
                          <span className={styles.detailBoxLabel}>Supporting Evidence Panel</span>
                          <p>{selectedException.evidenceSummary}</p>
                          <div className={styles.evidenceChips}>
                            {selectedException.evidenceDocs.map((doc) => (
                              <span key={doc} className={styles.evidenceChip}>
                                {doc}
                              </span>
                            ))}
                          </div>
                        </div>
                      </>
                    )}

                    {investigationTab === 'cause' && (
                      <>
                        <div className={styles.aiBox}>
                          <div className={styles.aiBoxLabel}>
                            <span>AI-Assisted Root-Cause Intelligence</span>
                            <span className="cv-pill cv-pill-ai">Advisory only</span>
                          </div>
                          <strong>{selectedException.likelyCauseTitle}</strong>
                          <p>{selectedException.likelyCauseDetail}</p>
                        </div>

                        <div className={styles.detailBox}>
                          <span className={styles.detailBoxLabel}>
                            Timing Difference vs. Posting Error Check
                          </span>
                          <p>{selectedException.distinctionNote}</p>
                        </div>
                      </>
                    )}

                    {investigationTab === 'next' && (
                      <>
                        <div className={styles.detailBox}>
                          <span className={styles.detailBoxLabel}>Recommended Follow-Up Action</span>
                          <p>{selectedException.recommendedNextStep}</p>
                        </div>

                        <div className={styles.detailBox}>
                          <span className={styles.detailBoxLabel}>Reviewer Assignment (Demo)</span>
                          <select
                            className={styles.selectInput}
                            value={selectedException.assignee}
                            onChange={(e) =>
                              updateExceptionAssignee(selectedException.id, e.target.value)
                            }
                            aria-label="Assign exception reviewer"
                            style={{ width: '100%' }}
                          >
                            {WORKBENCH_REVIEWERS.map((rev) => (
                              <option key={rev} value={rev}>
                                {rev}
                              </option>
                            ))}
                          </select>
                        </div>

                        <div className={styles.actionStrip}>
                          <button
                            type="button"
                            className={styles.smallActionBtn}
                            onClick={() =>
                              updateExceptionStatus(selectedException.id, 'Evidence Requested')
                            }
                          >
                            Request Evidence
                          </button>
                          <button
                            type="button"
                            className={`${styles.smallActionBtn} ${styles.smallActionCobalt}`}
                            onClick={() =>
                              updateExceptionStatus(selectedException.id, 'Reviewed')
                            }
                          >
                            Mark Reviewed
                          </button>
                          <button
                            type="button"
                            className={`${styles.smallActionBtn} ${styles.smallActionPrimary}`}
                            onClick={() =>
                              updateExceptionStatus(selectedException.id, 'Approved')
                            }
                          >
                            Approve (Demo)
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                </aside>
              )}
            </div>
          </>
        )}

        {/* WORKSPACE 3: CLOSE READINESS */}
        {currentWorkspace === 'close' && (
          <div className={styles.closeGrid}>
            <div className={styles.closeLeft}>
              <div>
                <div className={styles.progressHeader}>
                  <strong>Portfolio Close Readiness · Dec 2026</strong>
                  <span>{readinessPercent}% ready</span>
                </div>
                <div className={styles.progressTrack}>
                  <div
                    className={styles.progressFill}
                    style={{ width: `${readinessPercent}%` }}
                  />
                </div>
              </div>

              <div className={styles.dependencyList}>
                {dependencies.map((dep) => (
                  <div key={dep.id} className={styles.dependencyItem}>
                    <div>
                      <strong>{dep.stage}</strong>
                      <small>{dep.detail}</small>
                      <span className={styles.dependencyMeta}>
                        Owner: {dep.owner} · {dep.evidenceStatus} · {dep.outstandingCount} open item(s)
                      </span>
                    </div>
                    <span className={dependencyPillClass(dep.approvalState)}>
                      {dep.approvalState}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            <div className={styles.closeRight}>
              <div className={styles.signoffCard}>
                <h4>Authorised Partner Sign-Off Gate</h4>
                <p>
                  {partnerSignedOff
                    ? 'Partner sign-off recorded in the illustrative close audit log. External accounting ledgers remain unchanged.'
                    : `${materialUnresolvedCount} material exception(s) and pending client documents remain under review. Authorised firm personnel retain final close approval.`}
                </p>
                <button
                  type="button"
                  className={`${styles.smallActionBtn} ${
                    partnerSignedOff ? '' : styles.smallActionPrimary
                  }`}
                  onClick={togglePartnerSignoff}
                >
                  {partnerSignedOff ? 'Reset sign-off preview' : 'Record partner sign-off (Demo)'}
                </button>
              </div>

              <div>
                <span className={styles.detailBoxLabel}>Chronological Audit Trail</span>
                <ul className={styles.auditFeed}>
                  {auditEvents.map((ev) => (
                    <li key={ev.id}>
                      <div className={styles.auditFeedHead}>
                        <strong>{ev.action}</strong>
                        <span>{ev.timestamp}</span>
                      </div>
                      <p>{ev.detail}</p>
                      <small>
                        {ev.actor} · {ev.reference}
                      </small>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        )}

        {/* Unified Footer Strip */}
        <div className={styles.footBar}>
          <span>Illustrative dataset · Changes apply only to this preview session</span>
          <span>
            Automation assists financial operations · Authorised human personnel retain control over financial decisions
          </span>
        </div>
      </div>
    </div>
  );
}

export default function FinancialWorkbench(props: FinancialWorkbenchProps) {
  const existing = useContext(WorkbenchContext);
  if (existing) {
    return <FinancialWorkbenchInner {...props} />;
  }
  return (
    <WorkbenchDemoProvider>
      <FinancialWorkbenchInner {...props} />
    </WorkbenchDemoProvider>
  );
}
