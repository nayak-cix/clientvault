'use client';

import { useState } from 'react';
import Link from 'next/link';
import Reveal from '@/components/Reveal';
import styles from './how-it-works.module.css';

const intakeSources = [
  {
    key: 'ledgers',
    label: 'General ledger records',
    title: 'Trial balance & journal extracts',
    status: 'Structured',
    summary:
      'Extracts account codes, posting dates, journal references, and net movements while preserving trace IDs back to the accounting system of record.',
    rawSample: '2026-12-07 | GL-2140 | JRN:4388 | DR 0.00 | CR 86250.00 | "VND INV 8821"',
    fields: ['Account: GL 2140', 'Journal: JE-4388', 'Amount: ₹ 86,250', 'Ref: INV-8821'],
    provenance: 'Ledger extract · Hash-verified intake (read-only)',
  },
  {
    key: 'bank',
    label: 'Bank statements',
    title: 'Statement feeds & cash activity',
    status: 'Structured',
    summary:
      'Normalises statement lines, counterparty narrations, UTR references, and value dates for comparison against cash control accounts.',
    rawSample: '07/12/26 | NEFT-UTR-449018 | DEBIT 86,250.00 | NORTHSTAR SUPPLIER SETTLEMENT',
    fields: ['Value Date: 07 Dec', 'UTR: 449018', 'Outflow: ₹ 86,250', 'Counterparty Indexed'],
    provenance: 'Statement line · Value-date indexed',
  },
  {
    key: 'invoices',
    label: 'Invoices & AP',
    title: 'Vendor bills, receipts & vouchers',
    status: 'Structured',
    summary:
      'Structures supplier invoice numbers, entity names, tax components, and attachment status to link bills to AP sub-ledgers and payouts.',
    rawSample: 'PDF OCR: Supplier Bill #INV-8821 | Tax GST 18% | Total INR 86,250.00',
    fields: ['Invoice: INV-8821', 'Tax: 18% Verified', 'Gross: ₹ 86,250', 'PDF Provenance'],
    provenance: 'Document PDF · Reference linked',
  },
  {
    key: 'settlements',
    label: 'Settlement reports',
    title: 'Gateway payouts & clearing batches',
    status: 'Structured',
    summary:
      'Aligns gateway settlement batches, fee deductions, and payroll summaries with corresponding clearing accounts and bank credits.',
    rawSample: 'BATCH_ID=B-309 | GROSS=126400.00 | SETTLEMENT=T+1 | CLEARING=GL-1180',
    fields: ['Batch: B-309', 'Gross: ₹ 1,26,400', 'Timing: T+1', 'Clearing: GL 1180'],
    provenance: 'Settlement CSV · Batch-key indexed',
  },
];

const compareItems = [
  {
    id: 'bank-match',
    account: 'Operating Bank · GL 1010',
    title: 'Operating bank vs. cash ledger',
    subtitle: 'Statement ref 1048 · Cleared entry',
    externalFigure: 'Statement cleared · ₹ 18,94,500',
    ledgerFigure: 'Cash ledger · ₹ 18,94,500',
    variance: '₹ 0',
    status: 'Matched',
    pillClass: 'cv-pill-ok',
    note: 'Amount, value date, and reference align across the bank statement and general ledger.',
  },
  {
    id: 'duplicate-inv',
    account: 'Vendor Clearing · GL 2140',
    title: 'Vendor clearing vs. AP ledger',
    subtitle: 'Invoice ref INV-8821 · Grouped into EX-2041',
    externalFigure: '1 vendor PDF (₹ 86,250)',
    ledgerFigure: '2 GL postings (₹ 1,72,500)',
    variance: '₹ 86,250',
    status: 'Exception grouped',
    pillClass: 'cv-pill-danger',
    note: 'Two postings reference the same invoice number; grouped under EX-2041 with PDF and remittance linked.',
  },
  {
    id: 'settlement-gap',
    account: 'Gateway Settlements · GL 1180',
    title: 'Payment settlement vs. recorded sales',
    subtitle: 'Batch B-309 · Timing difference',
    externalFigure: 'Batch B-309 payout (T+1)',
    ledgerFigure: 'In-period sales (₹ 1,26,400)',
    variance: '₹ 1,26,400',
    status: 'Timing gap',
    pillClass: 'cv-pill-warn',
    note: 'Settlement payout cleared after cut-off while corresponding sales entries were booked in-period.',
  },
];

const investigationViews = {
  evidence: {
    heading: 'Linked source records',
    body: 'Connects general ledger entries JE-4388 and JE-4394, original invoice INV-8821.pdf, and bank remittance UTR-449018 under one exception.',
    tags: ['JE-4388 & JE-4394', 'Invoice INV-8821.pdf', 'UTR-449018'],
  },
  cause: {
    heading: 'Grouped probable cause (advisory)',
    body: 'Likely duplicate posting across consecutive import batches rather than a timing difference, verified against single bank settlement.',
    tags: ['Duplicate pattern', 'Same period', 'Advisory context'],
  },
  next: {
    heading: 'Suggested review step',
    body: 'Verify against vendor statement and obtain partner sign-off before recording a reversing entry in the accounting system.',
    tags: ['Assigned to reviewer', 'Partner approval required'],
  },
} as const;

const oversightSpecs = [
  {
    title: 'Explicit reviewer ownership',
    text: 'Every open exception carries an assigned preparer or senior reviewer and documented next step.',
  },
  {
    title: 'Mandatory human approval',
    text: 'ClientVault never independently authorises journal entries, ledger adjustments, or statutory filings.',
  },
  {
    title: 'Verifiable audit trail',
    text: 'Source records, explanations, client requests, and sign-off decisions stay linked chronologically.',
  },
];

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
      {/* SECTION 02 — SOURCE RECORD INTAKE WITH BEFORE/AFTER NORMALISATION */}
      <section id="intake" className={`${styles.stageSection} ${styles.stageIvory}`}>
        <div className="page-width">
          <Reveal>
            <div className={styles.stageHeaderWide}>
              <div>
                <div className="cv-eyebrow">
                  <span className="cv-eyebrow-dot" />
                  <span>Stage 01</span>
                </div>
                <h2 className={styles.stageTitle}>
                  01. Source record intake with preserved provenance.
                </h2>
              </div>
              <p className={styles.stageDesc}>
                General ledgers, bank statements, vendor bills, and settlement reports normalise into one structured schema without altering original files.
              </p>
            </div>

            <div className={styles.intakeSplit}>
              <div className={styles.sourceList} role="tablist" aria-label="Financial source types">
                {intakeSources.map((src) => (
                  <button
                    key={src.key}
                    type="button"
                    role="tab"
                    aria-selected={activeSource === src.key}
                    className={`${styles.sourceRowBtn} ${
                      activeSource === src.key ? styles.sourceRowBtnActive : ''
                    }`}
                    onClick={() => setActiveSource(src.key)}
                  >
                    <strong>{src.label}</strong>
                    <span>{src.title}</span>
                  </button>
                ))}
              </div>

              <div className={styles.intakePanel} role="tabpanel">
                <div className={styles.intakeHeader}>
                  <strong>{currentSource.title}</strong>
                  <span className="cv-pill cv-pill-review">{currentSource.status}</span>
                </div>
                <p className={styles.intakeSub}>{currentSource.summary}</p>

                <div className={styles.transformPair}>
                  <div className={styles.transformBoxRaw}>
                    <span className={styles.transformLabel}>Before · Raw Source Line</span>
                    <pre className={styles.rawSnippet}>{currentSource.rawSample}</pre>
                  </div>

                  <div className={styles.transformArrow} aria-hidden="true">
                    →
                  </div>

                  <div className={styles.transformBoxNorm}>
                    <span className={styles.transformLabel}>After · Normalised Schema</span>
                    <div className={styles.fieldRow}>
                      {currentSource.fields.map((field) => (
                        <span key={field} className={styles.fieldChip}>
                          {field}
                        </span>
                      ))}
                    </div>
                  </div>
                </div>

                <span className={styles.provenanceFoot}>{currentSource.provenance}</span>
              </div>
            </div>
          </Reveal>
        </div>
      </section>

      {/* SECTION 03 — RECONCILIATION & EXCEPTION INVESTIGATION (DARK STAGE) */}
      <section
        id="reconciliation-investigation"
        className={`${styles.stageSection} ${styles.stageDark}`}
      >
        <div className={styles.stageDarkGlow} aria-hidden="true" />
        <div className="page-width" style={{ position: 'relative', zIndex: 1 }}>
          <Reveal>
            <div className={styles.stageHeaderWide}>
              <div>
                <div className="cv-eyebrow cv-eyebrow-light">
                  <span className="cv-eyebrow-dot" />
                  <span>Stages 02–03</span>
                </div>
                <h2 className={styles.stageTitle}>
                  02–03. Compare across systems and group exceptions.
                </h2>
              </div>
              <p className={styles.stageDesc}>
                Matched balances clear automatically; related variances collapse into structured exceptions with supporting documents and probable-cause context.
              </p>
            </div>

            <div className={styles.dualWorkspaceGrid}>
              <div className={styles.streamColDark}>
                <div className={styles.colHeadDark}>
                  <strong>Cross-system comparison</strong>
                  <span>Select row · Illustrative</span>
                </div>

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
                      <div className={styles.compareRowMeta}>
                        <div>
                          <span className={styles.compareAccount}>{item.account}</span>
                          <span className={styles.compareTitle}>{item.title}</span>
                          <span className={styles.compareSub}>{item.subtitle}</span>
                        </div>
                        <span className={styles.compareVariance}>{item.variance}</span>
                      </div>
                      <span className={`cv-pill ${item.pillClass}`}>{item.status}</span>
                    </button>
                  ))}
                </div>

                <div className={styles.compareInspectorDark}>
                  <div className={styles.compareInspectorTop}>
                    <strong>{currentCompare.title}</strong>
                    <span className={styles.comparePair}>
                      {currentCompare.externalFigure} · {currentCompare.ledgerFigure}
                    </span>
                  </div>
                  <span>{currentCompare.note}</span>
                </div>
              </div>

              <div className={styles.streamColDark}>
                <div className={styles.colHeadDark}>
                  <strong>Grouped exception trace · EX-2041</strong>
                  <span className="cv-pill cv-pill-review">In review</span>
                </div>

                <div
                  className={styles.segmentedControlDark}
                  role="tablist"
                  aria-label="Investigation context"
                >
                  <button
                    type="button"
                    role="tab"
                    aria-selected={investigationTab === 'evidence'}
                    className={`${styles.segmentBtnDark} ${
                      investigationTab === 'evidence' ? styles.segmentBtnDarkActive : ''
                    }`}
                    onClick={() => setInvestigationTab('evidence')}
                  >
                    Evidence
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={investigationTab === 'cause'}
                    className={`${styles.segmentBtnDark} ${
                      investigationTab === 'cause' ? styles.segmentBtnDarkActive : ''
                    }`}
                    onClick={() => setInvestigationTab('cause')}
                  >
                    Likely cause
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={investigationTab === 'next'}
                    className={`${styles.segmentBtnDark} ${
                      investigationTab === 'next' ? styles.segmentBtnDarkActive : ''
                    }`}
                    onClick={() => setInvestigationTab('next')}
                  >
                    Next step
                  </button>
                </div>

                <div
                  className={`${styles.aiContextBoxDark} ${
                    investigationTab === 'cause' ? styles.aiContextBoxDarkViolet : ''
                  }`}
                  role="tabpanel"
                >
                  <div className={styles.aiContextHead}>
                    <span>{currentInvestigation.heading}</span>
                  </div>
                  <p className={styles.aiContextText}>{currentInvestigation.body}</p>
                  <div className={styles.evidenceTags}>
                    {currentInvestigation.tags.map((tag) => (
                      <span key={tag} className={styles.evidenceTagDark}>
                        {tag}
                      </span>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          </Reveal>
        </div>
      </section>

      {/* SECTION 04 — REVIEW, APPROVAL AND AUDITABLE CLOSE */}
      <section id="close-approval" className={`${styles.stageSection} ${styles.stageWhite}`}>
        <div className="page-width">
          <Reveal>
            <div className={styles.stageHeaderWide}>
              <div>
                <div className="cv-eyebrow">
                  <span className="cv-eyebrow-dot" />
                  <span>Stage 04</span>
                </div>
                <h2 className={styles.stageTitle}>
                  04. Review, approve, and preserve the audit record.
                </h2>
              </div>
              <p className={styles.stageDesc}>
                Reviewers resolve dependencies with linked evidence while authorised firm partners retain final close sign-off.
              </p>
            </div>

            <div className={styles.closeSplit}>
              <div className={styles.surfacePanel}>
                <div className={styles.checklist}>
                  <div className={styles.checkItem}>
                    <span>Source records &amp; bank feeds verified</span>
                    <span className="cv-pill cv-pill-ok">Complete</span>
                  </div>
                  <div className={styles.checkItem}>
                    <span>Material exceptions investigated &amp; linked</span>
                    <span className="cv-pill cv-pill-review">Evidence linked</span>
                  </div>
                  <div className={styles.checkItem}>
                    <span>Authorised partner sign-off</span>
                    <span
                      className={`cv-pill ${
                        approvedPreview ? 'cv-pill-ok' : 'cv-pill-warn'
                      }`}
                    >
                      {approvedPreview ? 'Signed off · Logged' : 'Awaiting approval'}
                    </span>
                  </div>
                </div>

                <div className={styles.approvalStrip}>
                  <div>
                    <strong>
                      {approvedPreview
                        ? 'Approval recorded in chronological audit log'
                        : 'Human financial approval gate'}
                    </strong>
                    <p>
                      {approvedPreview
                        ? 'Linked to supporting evidence and reviewer identity in this preview.'
                        : 'Authorised firm staff retain final close sign-off before completion.'}
                    </p>
                  </div>
                  <button
                    type="button"
                    className={`cv-btn ${approvedPreview ? 'cv-btn-secondary' : 'cv-btn-primary'}`}
                    onClick={() => setApprovedPreview((prev) => !prev)}
                  >
                    {approvedPreview ? 'Reset preview' : 'Record approval (Demo)'}
                  </button>
                </div>
              </div>

              <div className={styles.oversightList}>
                {oversightSpecs.map((spec) => (
                  <div key={spec.title} className={styles.oversightRow}>
                    <h3>{spec.title}</h3>
                    <p>{spec.text}</p>
                  </div>
                ))}
              </div>
            </div>

            <div className={styles.stageCtaRow}>
              <p>Evaluate this four-stage workflow on a scoped client portfolio.</p>
              <div className={styles.heroActions}>
                <Link href="/contact" className="cv-btn cv-btn-primary">
                  Request a Pilot
                </Link>
                <Link href="/pricing" className="cv-btn cv-btn-secondary">
                  View Pricing &amp; Scope
                </Link>
              </div>
            </div>
          </Reveal>
        </div>
      </section>
    </>
  );
}
