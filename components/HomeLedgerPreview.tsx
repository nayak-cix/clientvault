'use client';

import { useState } from 'react';
import styles from './HomeLedgerPreview.module.css';

type PreviewTabKey = 'reconciliation' | 'exceptions' | 'close';

interface PreviewRow {
  title: string;
  subtitle: string;
  amount: string;
  pillText: string;
  pillClass: string;
}

interface PreviewMetric {
  label: string;
  value: string;
}

const previewTabs: {
  key: PreviewTabKey;
  label: string;
  heading: string;
  subheading: string;
  metrics: PreviewMetric[];
  rows: PreviewRow[];
  traceTitle: string;
  traceBody: string;
  isAi?: boolean;
}[] = [
  {
    key: 'reconciliation',
    label: 'Reconciliation',
    heading: 'Close Workbench · Reconciliation',
    subheading: 'Bank statements, general ledger, AP & settlements',
    metrics: [
      { label: 'Accounts matched', value: '5 / 7' },
      { label: 'Open variance', value: '₹ 6,95,250' },
      { label: 'Sources linked', value: '100%' },
    ],
    rows: [
      {
        title: 'Operating bank vs. cash ledger (GL 1010)',
        subtitle: 'BS-DEC-1048 · Statement feed matched against cash postings',
        amount: '₹ 0 variance',
        pillText: 'Matched',
        pillClass: 'cv-pill-ok',
      },
      {
        title: 'Vendor clearing vs. AP ledger (GL 2140)',
        subtitle: 'INV-8821 · Duplicate invoice reference isolated',
        amount: '₹ 86,250',
        pillText: 'Exception',
        pillClass: 'cv-pill-danger',
      },
      {
        title: 'Gateway settlements vs. sales (GL 1180)',
        subtitle: 'Batch B-309 · T+1 bank cut-off timing difference',
        amount: '₹ 1,26,400',
        pillText: 'Timing',
        pillClass: 'cv-pill-warn',
      },
    ],
    traceTitle: 'Works alongside your existing accounting systems',
    traceBody:
      'Every comparison retains direct cross-system references back to statement lines, ledger postings, and supporting PDFs.',
  },
  {
    key: 'exceptions',
    label: 'Exceptions',
    heading: 'Exception Intelligence · EX-2041',
    subheading: 'Grouped discrepancy & root-cause investigation',
    metrics: [
      { label: 'Active exceptions', value: '5 items' },
      { label: 'Exposure', value: '₹ 9,42,050' },
      { label: 'Evidence linked', value: '3 docs' },
    ],
    rows: [
      {
        title: 'Original invoice PDF · INV-8821',
        subtitle: 'Single supplier invoice verified against AP sub-ledger',
        amount: '₹ 86,250',
        pillText: 'Source verified',
        pillClass: 'cv-pill-ok',
      },
      {
        title: 'Duplicate GL postings · JE-4388 & JE-4394',
        subtitle: 'Two identical postings detected across consecutive batches',
        amount: '₹ 1,72,500',
        pillText: 'Confirmed error',
        pillClass: 'cv-pill-danger',
      },
      {
        title: 'Reversal recommendation queued',
        subtitle: 'Assigned to Senior Reviewer · Requires partner approval',
        amount: 'Partner gate',
        pillText: 'In review',
        pillClass: 'cv-pill-review',
      },
    ],
    traceTitle: 'AI-assisted root-cause intelligence (advisory only)',
    traceBody:
      'Distinguishes probable posting errors from timing differences. ClientVault never auto-posts journal entries.',
    isAi: true,
  },
  {
    key: 'close',
    label: 'Close readiness',
    heading: 'Close Readiness & Governance',
    subheading: 'Dependencies, reviewer ownership & audit trail',
    metrics: [
      { label: 'Readiness', value: '82%' },
      { label: 'Pending docs', value: '2 files' },
      { label: 'Partner gate', value: 'Pending' },
    ],
    rows: [
      {
        title: 'Bank & payroll clearing accounts',
        subtitle: 'Statements, payroll registers & vouchers verified',
        amount: 'Complete',
        pillText: 'Verified',
        pillClass: 'cv-pill-ok',
      },
      {
        title: 'Material exceptions under review',
        subtitle: 'Reviewer rationale & supporting evidence attached',
        amount: '2 open',
        pillText: 'In review',
        pillClass: 'cv-pill-review',
      },
      {
        title: 'Authorised partner sign-off',
        subtitle: 'Final decision logged with identity and period timestamp',
        amount: 'Controlled',
        pillText: 'Awaiting sign-off',
        pillClass: 'cv-pill-teal',
      },
    ],
    traceTitle: 'Immutable chronological audit trail',
    traceBody:
      'All reviewer assignments, evidence requests, notes, and partner approvals stay preserved for audit inspection.',
  },
];

export default function HomeLedgerPreview() {
  const [activeKey, setActiveKey] = useState<PreviewTabKey>('reconciliation');
  const current = previewTabs.find((t) => t.key === activeKey) ?? previewTabs[0];

  return (
    <div
      className={styles.frame}
      role="region"
      aria-label="Illustrative ClientVault financial operations workbench preview"
    >
      <div className={styles.window}>
        <div className={styles.header}>
          <div>
            <strong className={styles.title}>{current.heading}</strong>
            <span className={styles.sub}>{current.subheading}</span>
          </div>
          <span className="cv-demo-badge">Illustrative view</span>
        </div>

        <div className={styles.tabs} role="tablist" aria-label="Workbench preview workspaces">
          {previewTabs.map((tab) => (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={activeKey === tab.key}
              className={`${styles.tab}${activeKey === tab.key ? ` ${styles.tabActive}` : ''}`}
              onClick={() => setActiveKey(tab.key)}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className={styles.metrics}>
          {current.metrics.map((m) => (
            <div key={m.label} className={styles.metric}>
              <span>{m.label}</span>
              <strong>{m.value}</strong>
            </div>
          ))}
        </div>

        <div className={styles.rows} role="tabpanel">
          {current.rows.map((row) => (
            <div key={row.title} className={styles.row}>
              <div>
                <strong>{row.title}</strong>
                <small>{row.subtitle}</small>
              </div>
              <div className={styles.rowRight}>
                <span className={styles.amount}>{row.amount}</span>
                <span className={`cv-pill ${row.pillClass}`}>{row.pillText}</span>
              </div>
            </div>
          ))}
        </div>

        <div className={`${styles.trace}${current.isAi ? ` ${styles.traceAi}` : ''}`}>
          <strong>{current.traceTitle}</strong>
          <span>{current.traceBody}</span>
        </div>

        <div className={styles.foot}>
          <span>Chronological audit log active</span>
          <span>Authorised human sign-off required</span>
        </div>
      </div>
    </div>
  );
}
