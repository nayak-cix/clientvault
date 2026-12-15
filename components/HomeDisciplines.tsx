'use client';

import { useState } from 'react';
import Link from 'next/link';

interface DisciplineNode {
  title: string;
  subtitle: string;
  pill: string;
  pillClass: string;
}

interface DisciplineSpec {
  id: 'reconciliation' | 'investigation' | 'governance';
  index: string;
  title: string;
  summary: string;
  stageTitle: string;
  badge: string;
  badgeClass: string;
  connectorLabel: string;
  nodes: [DisciplineNode, DisciplineNode, DisciplineNode];
  footnote: string;
  href: string;
  hrefLabel: string;
}

const disciplines: DisciplineSpec[] = [
  {
    id: 'reconciliation',
    index: '01',
    title: 'Cross-system financial reconciliation',
    summary:
      'Compare bank statements, general ledgers, vendor invoices, and gateway settlements in one continuous stream.',
    stageTitle: 'Source-to-Ledger Matching Flow',
    badge: 'Reconciliation',
    badgeClass: 'cv-pill-review',
    connectorLabel: 'Reference & amount cross-check',
    nodes: [
      {
        title: 'Operating Bank · GL 1010',
        subtitle: 'Statement feed #1048 vs. cash ledger',
        pill: 'Matched · ₹ 0',
        pillClass: 'cv-pill-ok',
      },
      {
        title: 'Vendor Clearing · GL 2140',
        subtitle: 'INV-8821 · 2 postings vs. 1 invoice PDF',
        pill: 'Duplicate · ₹ 86,250',
        pillClass: 'cv-pill-danger',
      },
      {
        title: 'Gateway Settlements · GL 1180',
        subtitle: 'Batch B-309 · T+1 bank clearing date',
        pill: 'Timing · ₹ 1,26,400',
        pillClass: 'cv-pill-warn',
      },
    ],
    footnote: 'Every row retains direct provenance to statement lines and source PDFs.',
    href: '/capabilities#reconciliation',
    hrefLabel: 'Explore reconciliation',
  },
  {
    id: 'investigation',
    index: '02',
    title: 'Exception investigation & root-cause intelligence',
    summary:
      'Group related discrepancies under one exception record and separate period timing differences from probable errors.',
    stageTitle: 'Grouped Exception Lineage · EX-2041',
    badge: 'Advisory AI',
    badgeClass: 'cv-pill-ai',
    connectorLabel: 'Grouped under EX-2041 with advisory rationale',
    nodes: [
      {
        title: 'Linked Ledger Entries',
        subtitle: 'JE-4388 & JE-4394 · Identical vendor & amount',
        pill: '2 postings',
        pillClass: 'cv-pill-review',
      },
      {
        title: 'Source Document & Remittance',
        subtitle: 'Single PDF INV-8821 + bank UTR-449018',
        pill: '1 settlement',
        pillClass: 'cv-pill-ok',
      },
      {
        title: 'Probable Cause Assessment',
        subtitle: 'Consecutive batch duplicate — not a timing gap',
        pill: 'Partner review',
        pillClass: 'cv-pill-ai',
      },
    ],
    footnote: 'Advisory findings never auto-post journal entries or adjustments.',
    href: '/capabilities#exceptions',
    hrefLabel: 'Explore investigation',
  },
  {
    id: 'governance',
    index: '03',
    title: 'Close readiness & approval governance',
    summary:
      'Track pending client documents, reviewer ownership, and mandatory partner sign-off across every close period.',
    stageTitle: 'Sequential Approval Gate',
    badge: 'Close Control',
    badgeClass: 'cv-pill-ok',
    connectorLabel: 'Dual-actor separation of duties',
    nodes: [
      {
        title: 'Preparer Evidence Verification',
        subtitle: 'Bank statements, invoices & schedules linked',
        pill: 'Complete',
        pillClass: 'cv-pill-ok',
      },
      {
        title: 'Senior Reviewer Sign-off',
        subtitle: 'Material exceptions documented with notes',
        pill: 'Reviewed',
        pillClass: 'cv-pill-review',
      },
      {
        title: 'Authorised Partner Approval',
        subtitle: 'Final close locked to chronological audit log',
        pill: 'Awaiting sign-off',
        pillClass: 'cv-pill-teal',
      },
    ],
    footnote: 'Authorised firm personnel retain control over every financial decision.',
    href: '/capabilities#close-readiness',
    hrefLabel: 'Explore governance',
  },
];

export default function HomeDisciplines() {
  const [activeId, setActiveId] = useState<DisciplineSpec['id']>('reconciliation');
  const current = disciplines.find((d) => d.id === activeId) ?? disciplines[0];

  return (
    <div className="cv-discipline-split">
      <div className="cv-discipline-list" role="tablist" aria-label="Core close disciplines">
        {disciplines.map((item) => {
          const isActive = item.id === activeId;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              className={`cv-discipline-item${isActive ? ' is-active' : ''}`}
              onClick={() => setActiveId(item.id)}
              onMouseEnter={() => setActiveId(item.id)}
            >
              <div className="cv-discipline-row-top">
                <span className="cv-discipline-num">{item.index}</span>
                <span className={`cv-pill ${item.badgeClass}`}>{item.badge}</span>
              </div>
              <h3>{item.title}</h3>
              <p>{item.summary}</p>
            </button>
          );
        })}
      </div>

      <div className="cv-discipline-stage" role="tabpanel" aria-live="polite">
        <div className="cv-stage-meta">
          <strong>{current.stageTitle}</strong>
          <span className={`cv-pill ${current.badgeClass}`}>{current.badge}</span>
        </div>

        <div className="cv-stage-flow">
          <div className="cv-stage-node">
            <div>
              <strong>{current.nodes[0].title}</strong>
              <small>{current.nodes[0].subtitle}</small>
            </div>
            <span className={`cv-pill ${current.nodes[0].pillClass}`}>
              {current.nodes[0].pill}
            </span>
          </div>

          <div className="cv-stage-connector">
            <span>{current.connectorLabel}</span>
          </div>

          <div className="cv-stage-node">
            <div>
              <strong>{current.nodes[1].title}</strong>
              <small>{current.nodes[1].subtitle}</small>
            </div>
            <span className={`cv-pill ${current.nodes[1].pillClass}`}>
              {current.nodes[1].pill}
            </span>
          </div>

          <div className="cv-stage-node">
            <div>
              <strong>{current.nodes[2].title}</strong>
              <small>{current.nodes[2].subtitle}</small>
            </div>
            <span className={`cv-pill ${current.nodes[2].pillClass}`}>
              {current.nodes[2].pill}
            </span>
          </div>
        </div>

        <div className="cv-stage-foot">
          <span>{current.footnote}</span>
          <Link href={current.href} className="cv-inline-link">
            {current.hrefLabel} <span aria-hidden="true">→</span>
          </Link>
        </div>
      </div>
    </div>
  );
}
