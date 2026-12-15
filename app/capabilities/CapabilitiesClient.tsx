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
    <div className="cv-lineage-grid">
      <div className="cv-lineage-list" role="listbox" aria-label="Illustrative exceptions">
        {exceptions.map((ex) => {
          const isSelected = ex.id === selected.id;
          return (
            <button
              key={ex.id}
              type="button"
              role="option"
              aria-selected={isSelected}
              className={`cv-lineage-item${isSelected ? ' is-selected' : ''}`}
              onClick={() => setSelectedExceptionId(ex.id)}
            >
              <div className="cv-lineage-item-top">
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

      <div className="cv-lineage-canvas">
        <div className="cv-lineage-header">
          <div>
            <span className="cv-arch-tag-inline" style={{ marginBottom: 4 }}>
              {selected.id} · {selected.category} · {selected.exposureAmount} exposure
            </span>
            <h3>{selected.title}</h3>
            <p>
              {selected.client} · {selected.period} · Assigned to {selected.assignee}
            </p>
          </div>
          <span className={statusPill(selected.reviewStatus)}>{selected.reviewStatus}</span>
        </div>

        <div className="cv-lineage-tabs" role="tablist" aria-label="Exception investigation views">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'evidence'}
            className={`cv-lineage-tab${tab === 'evidence' ? ' is-active' : ''}`}
            onClick={() => setTab('evidence')}
          >
            Evidence &amp; Lineage
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'cause'}
            className={`cv-lineage-tab${tab === 'cause' ? ' is-active' : ''}`}
            onClick={() => setTab('cause')}
          >
            Probable Cause
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'next'}
            className={`cv-lineage-tab${tab === 'next' ? ' is-active' : ''}`}
            onClick={() => setTab('next')}
          >
            Next Step &amp; Review
          </button>
        </div>

        {tab === 'evidence' && (
          <div role="tabpanel">
            <div className="cv-lineage-diagram">
              <div className="cv-lineage-box">
                <span>LEDGER &amp; INVOICE REFERENCES</span>
                <strong>{selected.linkedLedgerEntries.join(' · ')}</strong>
              </div>
              <span className="cv-lineage-arrow" aria-hidden="true">
                ↔
              </span>
              <div className="cv-lineage-box">
                <span>REMITTANCE &amp; SOURCE PROOF</span>
                <strong>
                  {selected.invoiceReference} · {selected.bankRemittanceRef}
                </strong>
              </div>
            </div>
            <p className="cv-lineage-panel-text">{selected.evidenceSummary}</p>
          </div>
        )}

        {tab === 'cause' && (
          <div role="tabpanel">
            <div className="cv-lineage-diagram">
              <div className="cv-lineage-box">
                <span>AI-ASSISTED HYPOTHESIS (ADVISORY)</span>
                <strong>{selected.likelyCauseTitle}</strong>
              </div>
              <span className="cv-lineage-arrow" aria-hidden="true">
                →
              </span>
              <div className="cv-lineage-box">
                <span>TIMING VS. POSTING CHECK</span>
                <strong>{selected.distinctionNote}</strong>
              </div>
            </div>
            <p className="cv-lineage-panel-text">{selected.likelyCauseDetail}</p>
          </div>
        )}

        {tab === 'next' && (
          <div role="tabpanel">
            <div className="cv-lineage-diagram">
              <div className="cv-lineage-box">
                <span>RECOMMENDED FOLLOW-UP</span>
                <strong>{selected.recommendedNextStep}</strong>
              </div>
              <span className="cv-lineage-arrow" aria-hidden="true">
                →
              </span>
              <div className="cv-lineage-box">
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

        <div className="cv-lineage-actions">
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
              className="cv-btn cv-btn-primary"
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
      <div className="cv-close-summary-bar" aria-label="Close readiness metrics">
        <div className="cv-close-stat">
          <span>Close readiness</span>
          <strong>{readinessPct}%</strong>
        </div>
        <div className="cv-close-stat">
          <span>Accounts matched</span>
          <strong>
            {matchedCount} / {reconciliations.length}
          </strong>
        </div>
        <div className="cv-close-stat">
          <span>Open exceptions</span>
          <strong>{openCount}</strong>
        </div>
        <div className="cv-close-stat">
          <span>Quantified exposure</span>
          <strong>₹ {unresolvedExposure.toLocaleString('en-IN')}</strong>
        </div>
      </div>

      <div className="cv-close-split">
        <div>
          <h3 style={{ margin: '0 0 14px', fontSize: 16, color: 'var(--cv-navy)' }}>
            Close dependencies &amp; document completeness
          </h3>
          <div className="cv-dep-stream">
            {dependencies.map((dep) => (
              <div key={dep.id} className="cv-dep-row">
                <div>
                  <strong>{dep.stage}</strong>
                  <small>{dep.detail}</small>
                  <span className="cv-dep-meta">
                    {dep.owner} · {dep.evidenceStatus} · {dep.outstandingCount} open
                  </span>
                </div>
                <span className={depPill(dep.approvalState)}>{dep.approvalState}</span>
              </div>
            ))}
          </div>
        </div>

        <div>
          <div className="cv-signoff-strip">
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
          <ul className="cv-audit-stream">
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

      <div className="cv-governance-rule" role="note" aria-label="Financial governance control policy">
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
    <WorkbenchDemoProvider>
      {/* SECTION 01 — EDITORIAL LANDING + UNIFIED INTERACTIVE WORKBENCH */}
      <section className="cv-page-hero">
        <div className="page-width cv-cap-landing-grid">
          <div className="cv-cap-hero-top">
            <div>
              <h1>
                Financial intelligence <span>beyond reconciliation.</span>
              </h1>
              <p className="cv-page-hero-lede">
                ClientVault connects financial records across ledgers, bank feeds, invoices, and settlements—surfacing discrepancies, linking source evidence, and coordinating accountable close workflows.
              </p>
            </div>
            <div className="cv-cap-hero-actions">
              <Link className="cv-btn cv-btn-primary" href="/contact">
                Request a Pilot
              </Link>
              <Link className="cv-btn cv-btn-secondary" href="/firm-access?mode=demo">
                Open Full Portal Demo
              </Link>
            </div>
          </div>

          <FinancialWorkbench
            workspaceMode="unified"
            initialWorkspace="reconciliation"
            title="ClientVault Unified Operations Workbench"
            subtitle="Switch between Reconciliation, Exceptions, and Close readiness"
          />
        </div>
      </section>

      {/* SECTION 02 — INTELLIGENT RECONCILIATION (LEDGER STREAM + MATCH TRACE) */}
      <section id="reconciliation" className="cv-page-band-stone">
        <div className="page-width">
          <Reveal>
            <div className="cv-cap-editorial-head">
              <h2>Cross-system reconciliation without spreadsheet stitching.</h2>
              <p>
                Compare general ledgers, bank statements, AP sub-ledgers, vendor invoices, and gateway settlements in one view—isolating duplicates, timing differences, and unmatched lines with direct evidence references.
              </p>
            </div>

            <div className="cv-cap-scope-tags" aria-label="Reconciliation coverage">
              <span>General ledger</span>
              <span>Bank statements</span>
              <span>Accounts payable</span>
              <span>Vendor invoices</span>
              <span>Payment settlements</span>
              <span>Duplicate detection</span>
              <span>Timing vs. unmatched</span>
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
      <section id="exceptions" className="cv-cap-dark-band">
        <div className="page-width">
          <Reveal>
            <div className="cv-cap-editorial-head">
              <h2>Grouped exception intelligence and root-cause lineage.</h2>
              <p>
                Related discrepancies collapse into one structured exception linking ledger postings, original invoice references, bank remittance advice, supported exposure estimates, and advisory root-cause context.
              </p>
            </div>

            <ExceptionLineageCanvas />
          </Reveal>
        </div>
      </section>

      {/* SECTION 04 — CLOSE INTELLIGENCE & GOVERNANCE (DEPENDENCY TRACK + AUDIT STREAM) */}
      <section id="close-readiness" className="cv-page-band-ivory">
        <div className="page-width">
          <Reveal>
            <div className="cv-cap-editorial-head">
              <h2>Accountable close readiness, approval gates, and audit history.</h2>
              <p>
                Monitor outstanding reconciliations, unresolved material exceptions, pending client documents, and reviewer assignments while preserving every approval decision chronologically.
              </p>
            </div>

            <CloseGovernanceStream />
          </Reveal>
        </div>
      </section>
    </WorkbenchDemoProvider>
  );
}
