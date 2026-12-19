'use client';

import { useState } from 'react';
import Link from 'next/link';
import styles from '@/app/home.module.css';

type PillarKey = 'reconciliation' | 'exceptions' | 'governance';

interface SubFeature {
  id: string;
  title: string;
  description: string;
  href: string;
  winTitle: string;
  winTag: string;
  rows: { label: string; sub: string; pill: string; pillClass: string }[];
  consoleTitle: string;
  consoleBadge: string;
  consoleLines: { key: string; val: string }[];
}

interface PillarSpec {
  key: PillarKey;
  label: string;
  features: SubFeature[];
}

const pillars: PillarSpec[] = [
  {
    key: 'reconciliation',
    label: 'Reconciliation',
    features: [
      {
        id: 'multi-source',
        title: 'Cross-System Matching',
        description:
          'Compare general ledgers, bank statement feeds, AP sub-ledgers, and gateway settlements in one structured stream—eliminating manual VLOOKUP stitching.',
        href: '/capabilities#reconciliation',
        winTitle: 'Reconciliation Stream · Dec 2026',
        winTag: '5 / 7 MATCHED',
        rows: [
          {
            label: 'Operating Bank · GL 1010',
            sub: 'Statement #1048 vs. cash ledger · ₹ 18,94,500',
            pill: 'Matched · ₹ 0',
            pillClass: 'cv-pill-ok',
          },
          {
            label: 'Vendor Clearing · GL 2140',
            sub: 'INV-8821 · 2 GL postings vs. 1 invoice PDF',
            pill: 'Duplicate · ₹ 86,250',
            pillClass: 'cv-pill-danger',
          },
          {
            label: 'Gateway Settlements · GL 1180',
            sub: 'Batch B-309 · T+1 bank clearing date',
            pill: 'Timing · ₹ 1,26,400',
            pillClass: 'cv-pill-warn',
          },
        ],
        consoleTitle: 'trace_provenance.log',
        consoleBadge: 'SHA-256 VERIFIED',
        consoleLines: [
          { key: 'source_pair:', val: '"BS-DEC-1048 <-> GL_1010_CASH"' },
          { key: 'matched_lines:', val: '142 / 142 (residual: ₹ 0.00)' },
          { key: 'evidence_hash:', val: '"9f4c...e28a (statement_pdf)"' },
        ],
      },
      {
        id: 'cutoff-isolation',
        title: 'Timing vs. Error Isolation',
        description:
          'Automatically separate genuine period cut-off differences (such as T+1 payment gateway settlements) from true duplicate postings or unrecorded cash outflows.',
        href: '/capabilities#reconciliation',
        winTitle: 'Variance Classification Matrix',
        winTag: 'CUT-OFF CHECK',
        rows: [
          {
            label: 'Gateway Batch B-309 · Fieldstone Foods',
            sub: 'Gross sales booked in-period; payout clears T+1',
            pill: 'Timing Difference',
            pillClass: 'cv-pill-warn',
          },
          {
            label: 'Outgoing Payout PAY-7731 · Aster Digital',
            sub: 'Bank debit settled with zero matching AP invoice',
            pill: 'Unmatched Payout',
            pillClass: 'cv-pill-danger',
          },
        ],
        consoleTitle: 'cutoff_classifier.json',
        consoleBadge: 'DETERMINISTIC + ADVISORY',
        consoleLines: [
          { key: 'batch_id:', val: '"BATCH-B309"' },
          { key: 'classification:', val: '"TIMING_DIFFERENCE (T+1)"' },
          { key: 'ledger_action:', val: '"NONE_REQUIRED (carry_forward)"' },
        ],
      },
      {
        id: 'evidence-provenance',
        title: 'Preserved Source Provenance',
        description:
          'Every matched line and discrepancy preserves cryptographic links back to original PDFs, CSV extracts, and statement references without mutating your system of record.',
        href: '/how-it-works#intake',
        winTitle: 'Intake Provenance Registry',
        winTag: 'READ-ONLY SYNC',
        rows: [
          {
            label: 'HDFC Statement #1048 · 08 Dec 2026',
            sub: 'Value-date indexed · 142 statement lines',
            pill: 'Hash Linked',
            pillClass: 'cv-pill-ok',
          },
          {
            label: 'Supplier Bill INV-8821.pdf',
            sub: 'Vendor verified · Attached to EX-2041',
            pill: 'Source Verified',
            pillClass: 'cv-pill-review',
          },
        ],
        consoleTitle: 'intake_manifest.log',
        consoleBadge: 'IMMUTABLE SOURCE',
        consoleLines: [
          { key: 'system_of_record:', val: '"UNMODIFIED (read_only)"' },
          { key: 'document_ref:', val: '"INV-8821.pdf"' },
          { key: 'storage_integrity:', val: '"VERIFIED"' },
        ],
      },
    ],
  },
  {
    key: 'exceptions',
    label: 'Exception Intelligence',
    features: [
      {
        id: 'grouped-lineage',
        title: 'Grouped Exception Lineage',
        description:
          'Related ledger postings, invoice PDFs, and bank remittance records collapse into one structured exception record instead of flooding reviewers with disconnected row alerts.',
        href: '/capabilities#exceptions',
        winTitle: 'Exception Record · EX-2041',
        winTag: 'HIGH SEVERITY',
        rows: [
          {
            label: 'Linked Ledger Entries · JE-4388 & JE-4394',
            sub: 'Duplicate GL 2140 vendor clearing postings (14h apart)',
            pill: '2 Postings',
            pillClass: 'cv-pill-review',
          },
          {
            label: 'Source Invoice & Remittance',
            sub: 'Single supplier PDF INV-8821 + bank UTR-449018',
            pill: '1 Settlement',
            pillClass: 'cv-pill-ok',
          },
        ],
        consoleTitle: 'exception_lineage_EX2041.json',
        consoleBadge: 'ADVISORY ROOT CAUSE',
        consoleLines: [
          { key: 'exception_id:', val: '"EX-2041 (Duplicate Reference)"' },
          { key: 'quantified_exposure:', val: '"₹ 86,250 (100% evidence-backed)"' },
          { key: 'probable_cause:', val: '"Consecutive import batch duplicate"' },
        ],
      },
      {
        id: 'advisory-rca',
        title: 'Advisory Root-Cause Context',
        description:
          'AI-assisted investigation explains why an item was flagged, summarizes supporting evidence, and recommends a human review step—never silently modifying ledger balances.',
        href: '/capabilities#exceptions',
        winTitle: 'Investigation Context · EX-2045',
        winTag: 'EVIDENCE REQUESTED',
        rows: [
          {
            label: 'Unmatched Payout PAY-7731 · ₹ 2,14,000',
            sub: 'Bank UTR 60891124 cleared with no AP vendor bill',
            pill: 'Critical',
            pillClass: 'cv-pill-danger',
          },
          {
            label: 'Recommended Next Step',
            sub: 'Request supplier tax invoice from client finance contact',
            pill: 'Preparer Assigned',
            pillClass: 'cv-pill-warn',
          },
        ],
        consoleTitle: 'advisory_policy_guard.log',
        consoleBadge: 'HUMAN CONTROL INVARIANT',
        consoleLines: [
          { key: 'auto_journal_post:', val: 'false (PROHIBITED)' },
          { key: 'suggested_action:', val: '"Request INV & route to reviewer"' },
          { key: 'assigned_owner:', val: '"Meera Krishnan (Preparer)"' },
        ],
      },
      {
        id: 'exposure-quant',
        title: 'Quantified Material Exposure',
        description:
          'Measure unresolved exposure across client entities using verifiable ledger and statement amounts so senior reviewers prioritize material close risks first.',
        href: '/capabilities#exceptions',
        winTitle: 'Portfolio Exposure Summary',
        winTag: '₹ 9,42,050 OPEN',
        rows: [
          {
            label: 'EX-2048 · Operating cash divergence',
            sub: 'Northstar Components · BS-DEC-1048 vs GL 1010',
            pill: '₹ 4,82,600',
            pillClass: 'cv-pill-danger',
          },
          {
            label: 'EX-2045 · Unmatched outgoing payout',
            sub: 'Aster Digital Services · PAY-7731',
            pill: '₹ 2,14,000',
            pillClass: 'cv-pill-danger',
          },
        ],
        consoleTitle: 'exposure_rollup.sql',
        consoleBadge: 'ENTITY ISOLATED',
        consoleLines: [
          { key: 'total_open_items:', val: '5' },
          { key: 'material_high_crit:', val: '3 (₹ 7,82,850)' },
          { key: 'tenant_context:', val: '"RLS_STRICT_ENFORCED"' },
        ],
      },
    ],
  },
  {
    key: 'governance',
    label: 'Close Governance',
    features: [
      {
        id: 'readiness-deps',
        title: 'Dependency & Document Tracking',
        description:
          'Monitor open reconciliations, pending client tax receipts, and reviewer bottlenecks across every client entity from a single close readiness view.',
        href: '/capabilities#close-readiness',
        winTitle: 'Close Readiness · Dec 2026',
        winTag: '82% READY',
        rows: [
          {
            label: 'Payroll & statutory clearing control',
            sub: 'All vouchers linked · Verified by Rohan Shah',
            pill: 'Verified',
            pillClass: 'cv-pill-ok',
          },
          {
            label: 'Pending client documents & receipts',
            sub: 'PAY-7731 invoice & EXP-1194 tax receipt pending',
            pill: 'Blocked (2)',
            pillClass: 'cv-pill-danger',
          },
        ],
        consoleTitle: 'close_dependencies.log',
        consoleBadge: 'PERIOD GATE ACTIVE',
        consoleLines: [
          { key: 'period_id:', val: '"DEC-2026"' },
          { key: 'blocking_items:', val: '2 (client_evidence_pending)' },
          { key: 'ready_for_partner:', val: 'false (awaiting_EX-2045)' },
        ],
      },
      {
        id: 'dual-actor',
        title: 'Dual-Actor Separation of Duties',
        description:
          'Enforce role-based separation between preparers, senior reviewers, and approving partners so no individual silently approves their own exceptions.',
        href: '/capabilities#close-readiness',
        winTitle: 'Partner Approval Gate',
        winTag: 'RBAC ENFORCED',
        rows: [
          {
            label: 'Preparer Evidence Verification',
            sub: 'Meera Krishnan · Source PDFs & statements attached',
            pill: 'Complete',
            pillClass: 'cv-pill-ok',
          },
          {
            label: 'Authorised Partner Sign-off',
            sub: 'Arjun Nair · Required for period lock',
            pill: 'Awaiting Sign-off',
            pillClass: 'cv-pill-teal',
          },
        ],
        consoleTitle: 'rbac_approval_gate.log',
        consoleBadge: 'TOTP MFA VERIFIED',
        consoleLines: [
          { key: 'preparer_actor:', val: '"m.krishnan (Preparer)"' },
          { key: 'reviewer_actor:', val: '"r.shah (Senior Reviewer)"' },
          { key: 'partner_approver:', val: '"a.nair (Separate Actor Required)"' },
        ],
      },
      {
        id: 'audit-chain',
        title: 'Immutable Audit Trail',
        description:
          'Every assignment, document request, classification update, and partner sign-off writes to an append-only chronological log ready for statutory inspection.',
        href: '/#trust',
        winTitle: 'Chronological Audit Stream',
        winTag: 'APPEND-ONLY',
        rows: [
          {
            label: 'EV-302 · Marked reviewed · EX-2041',
            sub: 'Rohan Shah · Verified duplicate posting on INV-8821',
            pill: '07 Dec 17:10',
            pillClass: 'cv-pill-review',
          },
          {
            label: 'EV-301 · Reconciliation verified · REC-106',
            sub: 'Arjun Nair · Cedar Healthcare bank feed signed off',
            pill: '06 Dec 15:05',
            pillClass: 'cv-pill-ok',
          },
        ],
        consoleTitle: 'audit_chain_append.log',
        consoleBadge: 'TAMPER-EVIDENT',
        consoleLines: [
          { key: 'event_id:', val: '"EV-302"' },
          { key: 'chain_sequence:', val: 'monotonically_unique' },
          { key: 'retention_policy:', val: '"IMMUTABLE_AUDIT_ARCHIVE"' },
        ],
      },
    ],
  },
];

function FeatureIcon({ idx }: { idx: number }) {
  if (idx === 0) {
    return (
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
        <path d="M4 7h15l-3-3M20 17H5l3 3" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    );
  }
  if (idx === 1) {
    return (
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
        <circle cx="11" cy="11" r="7" />
        <path d="m20 20-3.5-3.5" strokeLinecap="round" />
      </svg>
    );
  }
  return (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <rect x="4" y="4" width="16" height="16" rx="3" />
      <path d="m9 12 2 2 4-4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export default function HomePlatformShowcase() {
  const [activePillar, setActivePillar] = useState<PillarKey>('reconciliation');
  const [activeFeatureIdx, setActiveFeatureIdx] = useState(0);

  const currentPillar = pillars.find((p) => p.key === activePillar) ?? pillars[0];
  const currentFeature =
    currentPillar.features[activeFeatureIdx] ?? currentPillar.features[0];

  function handleSelectPillar(key: PillarKey) {
    setActivePillar(key);
    setActiveFeatureIdx(0);
  }

  return (
    <div>
      <div className={styles.platformTabBar} role="tablist" aria-label="ClientVault platform pillars">
        {pillars.map((pillar) => {
          const isActive = pillar.key === activePillar;
          return (
            <button
              key={pillar.key}
              type="button"
              role="tab"
              aria-selected={isActive}
              className={`${styles.platformTab}${isActive ? ` ${styles.platformTabActive}` : ''}`}
              onClick={() => handleSelectPillar(pillar.key)}
            >
              {pillar.label}
            </button>
          );
        })}
      </div>

      <div className={styles.platformStage} role="tabpanel">
        <div className={styles.featureAccordion}>
          {currentPillar.features.map((feat, idx) => {
            const isOpen = idx === activeFeatureIdx;
            return (
              <div
                key={feat.id}
                className={`${styles.featureAccItem}${
                  isOpen ? ` ${styles.featureAccItemActive}` : ''
                }`}
              >
                <button
                  type="button"
                  className={styles.featureAccBtn}
                  aria-expanded={isOpen}
                  onClick={() => setActiveFeatureIdx(idx)}
                >
                  <span className={styles.featureAccIcon}>
                    <FeatureIcon idx={idx} />
                  </span>
                  <span className={styles.featureAccTitle}>{feat.title}</span>
                </button>

                {isOpen && (
                  <div className={styles.featureAccBody}>
                    <p>{feat.description}</p>
                    <Link
                      href={feat.href}
                      className={`cv-btn cv-btn-primary ${styles.featureLearnBtn}`}
                    >
                      Learn more <span aria-hidden="true">→</span>
                    </Link>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        <div className={styles.showcaseCanvas}>
          <div className={styles.showcaseLightWindow}>
            <div className={styles.showcaseWinBar}>
              <strong>{currentFeature.winTitle}</strong>
              <span>{currentFeature.winTag}</span>
            </div>
            <div className={styles.showcaseRows}>
              {currentFeature.rows.map((row) => (
                <div key={row.label} className={styles.showcaseRow}>
                  <div>
                    <strong>{row.label}</strong>
                    <small>{row.sub}</small>
                  </div>
                  <span className={`cv-pill ${row.pillClass}`}>{row.pill}</span>
                </div>
              ))}
            </div>
          </div>

          <div className={styles.showcaseDarkConsole}>
            <div className={styles.consoleHeader}>
              <span>{currentFeature.consoleTitle}</span>
              <span className={styles.consoleBadge}>{currentFeature.consoleBadge}</span>
            </div>
            <div className={styles.consoleBody}>
              {currentFeature.consoleLines.map((line, i) => (
                <div key={line.key} className={styles.consoleLine}>
                  <span className={styles.consoleNum}>{String(i + 1).padStart(2, '0')}</span>
                  <span>
                    <span className={styles.consoleKey}>{line.key}</span>{' '}
                    <span className={styles.consoleVal}>{line.val}</span>
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
