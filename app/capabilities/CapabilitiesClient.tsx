'use client';

import { useState } from 'react';
import Link from 'next/link';
import Reveal from '@/components/Reveal';
import FinancialWorkbench, {
  WorkbenchDemoProvider,
  useWorkbenchDemo,
} from '@/components/workbench/FinancialWorkbench';
import {
  CloseDependencyItem,
  ExceptionReviewStatus,
  SeverityLevel,
  WORKBENCH_REVIEWERS,
} from '@/components/workbench/workbenchData';
import styles from './capabilities.module.css';

function severityPill(severity: SeverityLevel) {
  if (severity === 'Critical' || severity === 'High') return 'cv-pill cv-pill-danger';
  if (severity === 'Medium') return 'cv-pill cv-pill-warn';
  return 'cv-pill cv-pill-review';
}

function statusPill(status: ExceptionReviewStatus) {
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

function depPill(state: CloseDependencyItem['approvalState']) {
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

function HeroTelemetryMatrix() {
  const { reconciliations, exceptions, partnerSignedOff } = useWorkbenchDemo();

  const matchedCount = reconciliations.filter((r) => r.matchStatus === 'Matched').length;
  const openCount = exceptions.filter((e) => e.reviewStatus !== 'Approved').length;
  const unresolvedExposure = exceptions
    .filter((e) => e.reviewStatus !== 'Approved')
    .reduce((sum, e) => sum + e.exposureNumeric, 0);
  const resolvedOrReviewed = exceptions.filter(
    (e) => e.reviewStatus === 'Approved' || e.reviewStatus === 'Reviewed'
  ).length;
  const readinessPct = partnerSignedOff
    ? 100
    : Math.min(96, 58 + Math.round((resolvedOrReviewed / exceptions.length) * 34));

  return (
    <div className={styles.telemetryCard} aria-label="Live capabilities portfolio snapshot">
      <div className={styles.telemetryHead}>
        <strong>Close Intelligence Snapshot</strong>
        <span className="cv-demo-badge">Live demo state</span>
      </div>

      <div className={styles.telemetryGrid}>
        <div className={styles.telemetryTile}>
          <span>Accounts Matched</span>
          <strong>
            {matchedCount} / {reconciliations.length}
          </strong>
        </div>
        <div className={styles.telemetryTile}>
          <span>Open Exceptions</span>
          <strong>{openCount} items</strong>
        </div>
        <div className={styles.telemetryTile}>
          <span>Unresolved Exposure</span>
          <strong>₹ {unresolvedExposure.toLocaleString('en-IN')}</strong>
        </div>
        <div className={styles.telemetryTile}>
          <span>Partner Gate</span>
          <strong>{partnerSignedOff ? 'Signed Off' : 'Pending'}</strong>
        </div>
      </div>

      <div className={styles.readinessBarWrap}>
        <div className={styles.readinessBarLabel}>
          <span>Period Close Readiness</span>
          <span className="tabular">{readinessPct}%</span>
        </div>
        <div className={styles.readinessTrack}>
          <div className={styles.readinessFill} style={{ width: `${readinessPct}%` }} />
        </div>
      </div>
    </div>
  );
}

function ExceptionLineageCanvas() {
  const {
    exceptions,
    selectedExceptionId,
    setSelectedExceptionId,
    updateExceptionStatus,
    updateExceptionAssignee,
  } = useWorkbenchDemo();

  const [tab, setTab] = useState<'evidence' | 'cause' | 'next'>('evidence');
  const selected =
    exceptions.find((e) => e.id === selectedExceptionId) ?? exceptions[0];

  return (
    <div className={styles.lineageGrid}>
      <div className={styles.lineageList} role="listbox" aria-label="Illustrative exceptions">
        {exceptions.map((ex) => {
          const isSelected = ex.id === selected.id;
          return (
            <button
              key={ex.id}
              type="button"
              role="option"
              aria-selected={isSelected}
              className={`${styles.lineageItem}${isSelected ? ` ${styles.lineageItemSelected}` : ''}`}
              onClick={() => setSelectedExceptionId(ex.id)}
            >
              <div className={styles.lineageItemTop}>
                <code>
                  {ex.id} · {ex.category}
                </code>
                <span className={severityPill(ex.severity)}>{ex.severity}</span>
              </div>
              <strong>{ex.title}</strong>
              <small>
                {ex.client} · {ex.exposureAmount} · {ex.reviewStatus}
              </small>
            </button>
          );
        })}
      </div>

      <div className={styles.lineageCanvas}>
        <div className={styles.lineageHeader}>
          <div>
            <span className={styles.lineageTagInline}>
              {selected.id} · {selected.category} · {selected.exposureAmount} exposure
            </span>
            <h3>{selected.title}</h3>
            <p>
              {selected.client} · {selected.period} · Assigned to {selected.assignee}
            </p>
          </div>
          <span className={statusPill(selected.reviewStatus)}>{selected.reviewStatus}</span>
        </div>

        <div className={styles.lineageTabs} role="tablist" aria-label="Exception investigation views">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'evidence'}
            className={`${styles.lineageTab}${tab === 'evidence' ? ` ${styles.lineageTabActive}` : ''}`}
            onClick={() => setTab('evidence')}
          >
            Evidence &amp; Lineage
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'cause'}
            className={`${styles.lineageTab}${tab === 'cause' ? ` ${styles.lineageTabActive}` : ''}`}
            onClick={() => setTab('cause')}
          >
            Probable Cause
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'next'}
            className={`${styles.lineageTab}${tab === 'next' ? ` ${styles.lineageTabActive}` : ''}`}
            onClick={() => setTab('next')}
          >
            Next Step &amp; Review
          </button>
        </div>

        {tab === 'evidence' && (
          <div role="tabpanel">
            <div className={styles.lineageDiagram}>
              <div className={styles.lineageBox}>
                <span>LEDGER &amp; INVOICE REFERENCES</span>
                <strong>{selected.linkedLedgerEntries.join(' · ')}</strong>
              </div>
              <span className={styles.lineageArrow} aria-hidden="true">
                ↔
              </span>
              <div className={styles.lineageBox}>
                <span>REMITTANCE &amp; SOURCE PROOF</span>
                <strong>
                  {selected.invoiceReference} · {selected.bankRemittanceRef}
                </strong>
              </div>
            </div>
            <p className={styles.lineagePanelText}>{selected.evidenceSummary}</p>
          </div>
        )}

        {tab === 'cause' && (
          <div role="tabpanel">
            <div className={styles.lineageDiagram}>
              <div className={styles.lineageBox}>
                <span>AI-ASSISTED HYPOTHESIS (ADVISORY)</span>
                <strong>{selected.likelyCauseTitle}</strong>
              </div>
              <span className={styles.lineageArrow} aria-hidden="true">
                →
              </span>
              <div className={styles.lineageBox}>
                <span>TIMING VS. POSTING CHECK</span>
                <strong>{selected.distinctionNote}</strong>
              </div>
            </div>
            <p className={styles.lineagePanelText}>{selected.likelyCauseDetail}</p>
          </div>
        )}

        {tab === 'next' && (
          <div role="tabpanel">
            <div className={styles.lineageDiagram}>
              <div className={styles.lineageBox}>
                <span>RECOMMENDED FOLLOW-UP</span>
                <strong>{selected.recommendedNextStep}</strong>
              </div>
              <span className={styles.lineageArrow} aria-hidden="true">
                →
              </span>
              <div className={styles.lineageBox}>
                <span>REVIEWER ASSIGNMENT (DEMO)</span>
                <select
                  className="cv-select"
                  value={selected.assignee}
                  onChange={(e) => updateExceptionAssignee(selected.id, e.target.value)}
                  aria-label="Assign exception reviewer"
                  style={{ marginTop: 6 }}
                >
                  {WORKBENCH_REVIEWERS.map((rev) => (
                    <option key={rev} value={rev}>
                      {rev}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </div>
        )}

        <div className={styles.lineageActions}>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="cv-btn cv-btn-ghost-dark"
              onClick={() => updateExceptionStatus(selected.id, 'Evidence Requested')}
            >
              Request Evidence
            </button>
            <button
              type="button"
              className="cv-btn cv-btn-ghost-dark"
              onClick={() => updateExceptionStatus(selected.id, 'Reviewed')}
            >
              Mark Reviewed
            </button>
            <button
              type="button"
              className="cv-btn cv-btn-teal"
              onClick={() => updateExceptionStatus(selected.id, 'Approved')}
            >
              Approve (Demo)
            </button>
          </div>
          <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.68)' }}>
            Updates sync to Section 04 audit trail
          </span>
        </div>
      </div>
    </div>
  );
}

function CloseGovernanceStream() {
  const {
    reconciliations,
    exceptions,
    dependencies,
    auditEvents,
    partnerSignedOff,
    togglePartnerSignoff,
  } = useWorkbenchDemo();

  const matchedCount = reconciliations.filter((r) => r.matchStatus === 'Matched').length;
  const openCount = exceptions.filter((e) => e.reviewStatus !== 'Approved').length;
  const unresolvedExposure = exceptions
    .filter((e) => e.reviewStatus !== 'Approved')
    .reduce((sum, e) => sum + e.exposureNumeric, 0);
  const resolvedOrReviewed = exceptions.filter(
    (e) => e.reviewStatus === 'Approved' || e.reviewStatus === 'Reviewed'
  ).length;
  const readinessPct = partnerSignedOff
    ? 100
    : Math.min(96, 58 + Math.round((resolvedOrReviewed / exceptions.length) * 34));

  return (
    <>
      <div className={styles.boundaryMatrix} aria-label="Governed automation boundaries">
        <div className={`${styles.boundaryCol} ${styles.boundaryAuto}`}>
          <div className="cv-eyebrow">
            <span className="cv-eyebrow-dot" />
            <span>Automated Preparation</span>
          </div>
          <h3>What ClientVault Prepares</h3>
          <ul className={styles.boundaryList}>
            <li>Hash-verified intake of bank feeds, GL extracts, AP bills, and settlements.</li>
            <li>Cross-system matching and automatic clearing of zero-variance accounts.</li>
            <li>Grouping related postings, PDFs, and remittances into structured exceptions.</li>
            <li>Advisory root-cause hypotheses separating timing cut-offs from posting errors.</li>
          </ul>
        </div>

        <div className={`${styles.boundaryCol} ${styles.boundaryHuman}`}>
          <div className="cv-eyebrow">
            <span className="cv-eyebrow-dot" />
            <span>Human Authority</span>
          </div>
          <h3>What Authorised Personnel Control</h3>
          <ul className={styles.boundaryList}>
            <li>All reversing journal entries and ledger adjustments in your system of record.</li>
            <li>Materiality judgement, reviewer escalation, and client evidence sign-off.</li>
            <li>Dual-actor partner approval before locking a client close period.</li>
            <li>Statutory filings, tax positions, and external audit representations.</li>
          </ul>
        </div>
      </div>

      <div className={styles.closeSummaryBar} aria-label="Close readiness metrics">
        <div className={styles.closeStat}>
          <span>Close readiness</span>
          <strong>{readinessPct}%</strong>
        </div>
        <div className={styles.closeStat}>
          <span>Accounts matched</span>
          <strong>
            {matchedCount} / {reconciliations.length}
          </strong>
        </div>
        <div className={styles.closeStat}>
          <span>Open exceptions</span>
          <strong>{openCount}</strong>
        </div>
        <div className={styles.closeStat}>
          <span>Quantified exposure</span>
          <strong>₹ {unresolvedExposure.toLocaleString('en-IN')}</strong>
        </div>
      </div>

      <div className={styles.closeSplit}>
        <div>
          <h3 style={{ margin: '0 0 14px', fontSize: 16, color: 'var(--cv-navy)' }}>
            Close dependencies &amp; document completeness
          </h3>
          <div className={styles.depStream}>
            {dependencies.map((dep) => (
              <div key={dep.id} className={styles.depRow}>
                <div>
                  <strong>{dep.stage}</strong>
                  <small>{dep.detail}</small>
                  <span className={styles.depMeta}>
                    {dep.owner} · {dep.evidenceStatus} · {dep.outstandingCount} open
                  </span>
                </div>
                <span className={depPill(dep.approvalState)}>{dep.approvalState}</span>
              </div>
            ))}
          </div>
        </div>

        <div>
          <div className={styles.signoffStrip}>
            <h3>Authorised partner sign-off gate</h3>
            <p>
              {partnerSignedOff
                ? 'Partner sign-off recorded in the illustrative close log. External accounting ledgers remain unmodified.'
                : 'Outstanding material items and client documents stay visible until an authorised partner signs off.'}
            </p>
            <button
              type="button"
              className={`cv-btn ${partnerSignedOff ? 'cv-btn-secondary' : 'cv-btn-primary'}`}
              onClick={togglePartnerSignoff}
            >
              {partnerSignedOff ? 'Reset sign-off preview' : 'Record partner sign-off (Demo)'}
            </button>
          </div>

          <h3 style={{ margin: '0 0 6px', fontSize: 15, color: 'var(--cv-navy)' }}>
            Chronological audit stream
          </h3>
          <ul className={styles.auditStream}>
            {auditEvents.slice(0, 5).map((ev) => (
              <li key={ev.id}>
                <strong>
                  {ev.action} · {ev.reference}
                </strong>
                <p>{ev.detail}</p>
                <small>
                  {ev.actor} · {ev.timestamp}
                </small>
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className={styles.governanceRule} role="note" aria-label="Financial governance control policy">
        <div>
          <strong>HUMAN CONTROL INVARIANT</strong>
          <span>
            Automation assists financial operations. Authorised human personnel retain control over financial decisions and statutory filings.
          </span>
        </div>
        <Link className="cv-btn cv-btn-primary" href="/contact">
          Request a Pilot
        </Link>
      </div>
    </>
  );
}

export default function CapabilitiesClient() {
  function scrollToExceptions() {
    const el = document.getElementById('exceptions');
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  return (
    <div className={styles.page}>
      <WorkbenchDemoProvider>
        {/* SECTION 01 — PRODUCT CAPABILITIES HERO + LIVE SNAPSHOT + WORKBENCH */}
        <section className={styles.heroBand}>
          <div className={styles.heroGlow} aria-hidden="true" />
          <div className={`page-width ${styles.heroInner}`}>
            <div className={styles.heroTopGrid}>
              <div>
                <div className="cv-eyebrow">
                  <span className="cv-eyebrow-dot" />
                  <span>Product Capabilities</span>
                </div>
                <h1 className={styles.heroTitle}>
                  Financial intelligence
                  <span>beyond reconciliation.</span>
                </h1>
                <p className={styles.heroLede}>
                  ClientVault connects financial records across ledgers, bank feeds, invoices, and settlements—surfacing discrepancies, linking source evidence, and coordinating accountable close workflows.
                </p>
                <div className={styles.heroActions}>
                  <Link className="cv-btn cv-btn-primary" href="/contact">
                    Request a Pilot
                  </Link>
                  <Link className="cv-btn cv-btn-secondary" href="/firm-access?mode=demo">
                    Open Full Portal Demo
                  </Link>
                </div>

                <nav className={styles.anchorNav} aria-label="Capability sections">
                  <a href="#reconciliation" className={styles.anchorPill}>
                    01 · Reconciliation
                  </a>
                  <a href="#exceptions" className={styles.anchorPill}>
                    02 · Exception Lineage
                  </a>
                  <a href="#close-readiness" className={styles.anchorPill}>
                    03 · Close Governance
                  </a>
                </nav>
              </div>

              <HeroTelemetryMatrix />
            </div>

            <FinancialWorkbench
              workspaceMode="unified"
              initialWorkspace="reconciliation"
              title="ClientVault Unified Operations Workbench"
              subtitle="Switch between Reconciliation, Exceptions, and Close readiness"
            />
          </div>
        </section>

        {/* SECTION 02 — INTELLIGENT RECONCILIATION */}
        <section id="reconciliation" className={styles.reconBand}>
          <div className="page-width">
            <Reveal>
              <div className={styles.editorialHead}>
                <div>
                  <div className="cv-eyebrow">
                    <span className="cv-eyebrow-dot" />
                    <span>01 · Reconciliation Engine</span>
                  </div>
                  <h2>Cross-system reconciliation without spreadsheet stitching.</h2>
                </div>
                <p>
                  Compare general ledgers, bank statements, AP sub-ledgers, vendor invoices, and gateway settlements in one view—isolating duplicates, timing differences, and unmatched lines with direct evidence references.
                </p>
              </div>

              <div className={styles.reconFlowGrid} aria-label="Reconciliation source channels">
                <div className={styles.reconNode}>
                  <span className={styles.reconNodeTag}>Source 01</span>
                  <h3>General Ledger</h3>
                  <p>Trial balances, clearing accounts, and journal posting references.</p>
                </div>
                <div className={styles.reconNode}>
                  <span className={styles.reconNodeTag}>Source 02</span>
                  <h3>Bank Statements</h3>
                  <p>Value-dated feeds, UTR remittance IDs, and uncleared cash lines.</p>
                </div>
                <div className={styles.reconNode}>
                  <span className={styles.reconNodeTag}>Source 03</span>
                  <h3>Invoices &amp; AP</h3>
                  <p>Supplier PDFs, duplicate bill detection, and voucher completeness.</p>
                </div>
                <div className={styles.reconNode}>
                  <span className={styles.reconNodeTag}>Source 04</span>
                  <h3>Settlements</h3>
                  <p>Gateway payout batches, fee deductions, and T+1 cut-off matching.</p>
                </div>
              </div>

              <FinancialWorkbench
                workspaceMode="reconciliation"
                title="Reconciliation Matching Stream"
                subtitle="Filter by source, sort variances, and select any row to inspect cross-system references"
                onJumpToExceptions={() => scrollToExceptions()}
              />
            </Reveal>
          </div>
        </section>

        {/* SECTION 03 — EXCEPTION INTELLIGENCE (DARK LINEAGE CANVAS) */}
        <section id="exceptions" className={styles.darkBand}>
          <div className={styles.darkGlow} aria-hidden="true" />
          <div className="page-width" style={{ position: 'relative', zIndex: 1 }}>
            <Reveal>
              <div className={styles.editorialHead}>
                <div>
                  <div className="cv-eyebrow cv-eyebrow-light">
                    <span className="cv-eyebrow-dot" />
                    <span>02 · Exception Investigation</span>
                  </div>
                  <h2>Grouped exception intelligence and root-cause lineage.</h2>
                </div>
                <p>
                  Related discrepancies collapse into one structured exception linking ledger postings, original invoice references, bank remittance advice, supported exposure estimates, and advisory root-cause context.
                </p>
              </div>

              <ExceptionLineageCanvas />
            </Reveal>
          </div>
        </section>

        {/* SECTION 04 — CLOSE GOVERNANCE & BOUNDARY MATRIX */}
        <section id="close-readiness" className={styles.governanceBand}>
          <div className="page-width">
            <Reveal>
              <div className={styles.editorialHead}>
                <div>
                  <div className="cv-eyebrow">
                    <span className="cv-eyebrow-dot" />
                    <span>03 · Close Governance</span>
                  </div>
                  <h2>Accountable close readiness, approval gates, and audit history.</h2>
                </div>
                <p>
                  Monitor outstanding reconciliations, unresolved material exceptions, pending client documents, and reviewer assignments while preserving every approval decision chronologically.
                </p>
              </div>

              <CloseGovernanceStream />
            </Reveal>
          </div>
        </section>
      </WorkbenchDemoProvider>
    </div>
  );
}
