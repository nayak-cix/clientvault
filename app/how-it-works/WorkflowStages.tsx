'use client';

import { useState } from 'react';
import styles from './how-it-works.module.css';

const intakeSources = [
  {
    key: 'ledgers',
    label: 'Ledgers',
    title: 'General ledger trial balance',
    status: 'Structured',
    summary:
      'Extracts account codes, posting dates, journal references, and period balances for cross-system comparison.',
    fields: ['Account code', 'Posting date', 'Journal ref', 'Net movement'],
  },
  {
    key: 'bank',
    label: 'Bank statements',
    title: 'Bank & cash activity',
    status: 'Structured',
    summary:
      'Normalises statement lines, counterparty descriptions, and value dates against recorded cash entries.',
    fields: ['Value date', 'Bank reference', 'Counterparty', 'Cleared amount'],
  },
  {
    key: 'invoices',
    label: 'Invoices & AP',
    title: 'Vendor bills & receipts',
    status: 'Structured',
    summary:
      'Links invoice numbers, vendor names, and tax components to payment runs and expense records.',
    fields: ['Invoice number', 'Vendor entity', 'Due date', 'Supporting file'],
  },
  {
    key: 'settlements',
    label: 'Settlements',
    title: 'Payroll & settlement reports',
    status: 'Structured',
    summary:
      'Aligns gateway payouts, fee deductions, and payroll summaries with corresponding ledger clearing accounts.',
    fields: ['Batch ID', 'Gross payout', 'Fee line', 'Settlement date'],
  },
];

const compareItems = [
  {
    id: 'bank-match',
    title: 'Operating bank vs. cash ledger',
    subtitle: 'Statement ref 1048 · Cleared entry',
    status: 'Matched',
    isFlagged: false,
    note: 'Transaction amount, date, and reference align across the bank statement and general ledger.',
  },
  {
    id: 'duplicate-inv',
    title: 'Vendor clearing vs. AP ledger',
    subtitle: 'Invoice ref INV-8821 · Possible duplicate',
    status: 'Discrepancy',
    isFlagged: true,
    note: 'Two ledger postings reference the same vendor invoice number within the same close period.',
  },
  {
    id: 'settlement-gap',
    title: 'Payment settlement vs. recorded sales',
    subtitle: 'Settlement batch B-309 · Timing difference',
    status: 'Discrepancy',
    isFlagged: true,
    note: 'Settlement payout cleared after period cut-off while corresponding sales entries were booked in-period.',
  },
];

const investigationViews = {
  evidence: {
    heading: 'Linked source records',
    body: 'Connected the general ledger entry, original vendor invoice PDF, and bank remittance advice under one exception record.',
    tags: ['GL Entry #4419', 'Invoice INV-8821', 'Bank Advice #902'],
  },
  cause: {
    heading: 'AI-assisted context',
    body: 'Likely duplicate posting: identical vendor reference and amount recorded under two consecutive batch runs.',
    tags: ['Duplicate pattern', 'Same period', 'Supporting file attached'],
  },
  next: {
    heading: 'Suggested review step',
    body: 'Verify with vendor statement and confirm whether a reversing entry is required before partner sign-off.',
    tags: ['Assigned to reviewer', 'Adjustment requires approval'],
  },
} as const;

export default function WorkflowStages() {
  const [activeSource, setActiveSource] = useState(intakeSources[0].key);
  const [selectedCompare, setSelectedCompare] = useState('duplicate-inv');
  const [investigationTab, setInvestigationTab] = useState<'evidence' | 'cause' | 'next'>('evidence');
  const [approvedPreview, setApprovedPreview] = useState(false);

  const currentSource =
    intakeSources.find((item) => item.key === activeSource) ?? intakeSources[0];
  const currentCompare =
    compareItems.find((item) => item.id === selectedCompare) ?? compareItems[1];
  const currentInvestigation = investigationViews[investigationTab];

  return (
    <>
      {/* Stage 01: Connect */}
      <section id="connect" className={styles.stageSection}>
        <div className={`page-width ${styles.stageGrid}`}>
          <div className={styles.stageCopy}>
            <div className={styles.stageMeta}>
              <span className={styles.stageStepBar} aria-hidden="true" />
              <span className={styles.stageStepPill}>Stage 01 · Connect</span>
            </div>
            <h2 className={styles.stageTitle}>
              Connect financial data and documents.
            </h2>
            <p className={styles.stageDesc}>
              Bring ledgers, bank statements, invoices, payroll records, and payment settlement reports into a single intake. Records are uploaded or connected according to your firm’s deployment setup.
            </p>
            <ul className={styles.stagePoints}>
              <li>
                <span className={styles.pointIndicator} aria-hidden="true" />
                Standardises records across disparate client formats
              </li>
              <li>
                <span className={styles.pointIndicator} aria-hidden="true" />
                Preserves direct links back to each source document
              </li>
            </ul>
          </div>

          <div className={styles.stageVisual}>
            <div className={styles.mockupStage}>
              <div className={styles.mockupWindow}>
                <div className={styles.windowBar}>
                  <span className={styles.windowTitle}>Source Record Intake</span>
                  <span className={styles.windowTag}>Interactive preview</span>
                </div>
                <div className={styles.windowBody}>
                  <div className={styles.tabRow} role="tablist" aria-label="Financial source types">
                    {intakeSources.map((src) => (
                      <button
                        key={src.key}
                        type="button"
                        role="tab"
                        aria-selected={activeSource === src.key}
                        className={`${styles.tabBtn} ${
                          activeSource === src.key ? styles.tabBtnActive : ''
                        }`}
                        onClick={() => setActiveSource(src.key)}
                      >
                        {src.label}
                      </button>
                    ))}
                  </div>
                  <div className={styles.intakeCard} role="tabpanel">
                    <div className={styles.intakeHeader}>
                      <strong>{currentSource.title}</strong>
                      <span className={styles.statusDiagramBadge}>
                        {currentSource.status}
                      </span>
                    </div>
                    <p className={styles.intakeSub}>{currentSource.summary}</p>
                    <div className={styles.fieldChips}>
                      {currentSource.fields.map((field) => (
                        <span key={field} className={styles.fieldChip}>
                          {field}
                        </span>
                      ))}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Stage 02: Reconcile */}
      <section
        id="reconciliation"
        className={`${styles.stageSection} ${styles.stageTinted}`}
      >
        <div className={`page-width ${styles.stageGrid} ${styles.stageReverse}`}>
          <div className={styles.stageCopy}>
            <div className={styles.stageMeta}>
              <span className={styles.stageStepBar} aria-hidden="true" />
              <span className={styles.stageStepPill}>Stage 02 · Reconcile</span>
            </div>
            <h2 className={styles.stageTitle}>
              Reconcile transactions and identify discrepancies.
            </h2>
            <p className={styles.stageDesc}>
              ClientVault compares corresponding entries across banking, accounting, billing, and settlement records together. Mismatches, timing gaps, and missing documents surface automatically for review.
            </p>
            <ul className={styles.stagePoints}>
              <li>
                <span className={styles.pointIndicator} aria-hidden="true" />
                Cross-references bank activity against ledger postings
              </li>
              <li>
                <span className={styles.pointIndicator} aria-hidden="true" />
                Highlights duplicate references and unmatched payouts
              </li>
            </ul>
          </div>

          <div className={styles.stageVisual}>
            <div className={styles.mockupStage}>
              <div className={styles.mockupWindow}>
                <div className={styles.windowBar}>
                  <span className={styles.windowTitle}>Cross-System Comparison</span>
                  <span className={styles.windowTag}>Select row to inspect</span>
                </div>
                <div className={styles.windowBody}>
                  <div className={styles.compareList}>
                    {compareItems.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        className={`${styles.compareRow} ${
                          selectedCompare === item.id ? styles.compareRowSelected : ''
                        }`}
                        onClick={() => setSelectedCompare(item.id)}
                      >
                        <div>
                          <span className={styles.compareTitle}>{item.title}</span>
                          <span className={styles.compareSub}>{item.subtitle}</span>
                        </div>
                        <span
                          className={
                            item.isFlagged ? styles.statePillFlag : styles.statePillOk
                          }
                        >
                          {item.status}
                        </span>
                      </button>
                    ))}
                  </div>
                  <div className={styles.compareInspector}>
                    <strong>{currentCompare.title}</strong>
                    <span>{currentCompare.note}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Stage 03: Investigate */}
      <section id="exceptions" className={styles.stageSection}>
        <div className={`page-width ${styles.stageGrid}`}>
          <div className={styles.stageCopy}>
            <div className={styles.stageMeta}>
              <span className={styles.stageStepBar} aria-hidden="true" />
              <span className={styles.stageStepPill}>Stage 03 · Investigate</span>
            </div>
            <h2 className={styles.stageTitle}>
              Investigate exceptions with AI-assisted context.
            </h2>
            <p className={styles.stageDesc}>
              Related discrepancies are grouped into structured exceptions rather than isolated alerts. Reviewers see the supporting documents, probable cause, and recommended follow-up in one place.
            </p>
            <ul className={styles.stagePoints}>
              <li>
                <span className={styles.pointIndicator} aria-hidden="true" />
                Separates timing differences from recurring errors
              </li>
              <li>
                <span className={styles.pointIndicator} aria-hidden="true" />
                Estimates financial exposure where source data supports it
              </li>
            </ul>
          </div>

          <div className={styles.stageVisual}>
            <div className={styles.mockupStage}>
              <div className={styles.mockupWindow}>
                <div className={styles.windowBar}>
                  <span className={styles.windowTitle}>Exception Investigation</span>
                  <span className={styles.windowTag}>EX-2041</span>
                </div>
                <div className={styles.windowBody}>
                  <div className={styles.exceptionBanner}>
                    <div>
                      <strong>Vendor clearing discrepancy</strong>
                      <small>Grouped from 2 ledger entries · Supporting PDF linked</small>
                    </div>
                    <span className={styles.statusDiagramBadge}>In review</span>
                  </div>

                  <div className={styles.segmentedControl} role="tablist" aria-label="Investigation context">
                    <button
                      type="button"
                      role="tab"
                      aria-selected={investigationTab === 'evidence'}
                      className={`${styles.segmentBtn} ${
                        investigationTab === 'evidence' ? styles.segmentBtnActive : ''
                      }`}
                      onClick={() => setInvestigationTab('evidence')}
                    >
                      Evidence
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={investigationTab === 'cause'}
                      className={`${styles.segmentBtn} ${
                        investigationTab === 'cause' ? styles.segmentBtnActive : ''
                      }`}
                      onClick={() => setInvestigationTab('cause')}
                    >
                      Likely cause
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={investigationTab === 'next'}
                      className={`${styles.segmentBtn} ${
                        investigationTab === 'next' ? styles.segmentBtnActive : ''
                      }`}
                      onClick={() => setInvestigationTab('next')}
                    >
                      Next step
                    </button>
                  </div>

                  <div className={styles.aiContextBox} role="tabpanel">
                    <div className={styles.aiContextHead}>
                      <span className={styles.aiIndicator} aria-hidden="true" />
                      <span>{currentInvestigation.heading}</span>
                    </div>
                    <p className={styles.aiContextText}>{currentInvestigation.body}</p>
                    <div className={styles.evidenceTags}>
                      {currentInvestigation.tags.map((tag) => (
                        <span key={tag} className={styles.evidenceTag}>
                          {tag}
                        </span>
                      ))}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Stage 04: Close & Audit */}
      <section
        id="close-readiness"
        className={`${styles.stageSection} ${styles.stageTinted}`}
      >
        <div className={`page-width ${styles.stageGrid} ${styles.stageReverse}`}>
          <div className={styles.stageCopy}>
            <div className={styles.stageMeta}>
              <span className={styles.stageStepBar} aria-hidden="true" />
              <span className={styles.stageStepPill}>Stage 04 · Close &amp; Audit</span>
            </div>
            <h2 className={styles.stageTitle}>
              Review, approve and maintain an auditable close.
            </h2>
            <p className={styles.stageDesc}>
              Monitor close readiness across client entities, assign unresolved items, and require authorised human approval before completion. Every review decision stays preserved in a traceable audit log.
            </p>
            <ul className={styles.stagePoints}>
              <li>
                <span className={styles.pointIndicator} aria-hidden="true" />
                Tracks pending client documents and close dependencies
              </li>
              <li>
                <span className={styles.pointIndicator} aria-hidden="true" />
                Maintains timestamped reviewer and partner sign-off history
              </li>
            </ul>
          </div>

          <div className={styles.stageVisual}>
            <div className={styles.mockupStage}>
              <div className={styles.mockupWindow}>
                <div className={styles.windowBar}>
                  <span className={styles.windowTitle}>Close Readiness &amp; Sign-off</span>
                  <span className={styles.windowTag}>Audit trail active</span>
                </div>
                <div className={styles.windowBody}>
                  <div className={styles.checklist}>
                    <div className={styles.checkItem}>
                      <span>Source records &amp; bank feeds verified</span>
                      <span className={`${styles.checkState} ${styles.checkStateDone}`}>
                        Complete
                      </span>
                    </div>
                    <div className={styles.checkItem}>
                      <span>Material exceptions investigated</span>
                      <span className={`${styles.checkState} ${styles.checkStateDone}`}>
                        Evidence linked
                      </span>
                    </div>
                    <div className={styles.checkItem}>
                      <span>Authorised partner sign-off</span>
                      <span
                        className={`${styles.checkState} ${
                          approvedPreview ? styles.checkStateDone : ''
                        }`}
                      >
                        {approvedPreview ? 'Signed off · Logged' : 'Awaiting approval'}
                      </span>
                    </div>
                  </div>

                  <div className={styles.approvalBox}>
                    <div>
                      <strong>
                        {approvedPreview
                          ? 'Review decision recorded in audit trail'
                          : 'Financial approval gate'}
                      </strong>
                      <small>
                        {approvedPreview
                          ? 'Linked to supporting evidence and reviewer identity.'
                          : 'Authorised staff retain final close sign-off.'}
                      </small>
                    </div>
                    <button
                      type="button"
                      className={`${styles.approveToggle} ${
                        approvedPreview ? styles.approveToggleDone : ''
                      }`}
                      onClick={() => setApprovedPreview((prev) => !prev)}
                    >
                      {approvedPreview ? 'Reset state' : 'Record approval'}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>
    </>
  );
}
