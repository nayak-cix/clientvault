import type { Metadata } from 'next';
import Link from 'next/link';
import WorkflowStages from './WorkflowStages';
import styles from './how-it-works.module.css';

export const metadata: Metadata = {
  title: 'How It Works — Four-Stage Financial Close Workflow',
  description:
    'See how ClientVault structures source intake, reconciles cross-system records, groups exceptions with linked evidence, and supports authorised close sign-off.',
};

const timelineStages = [
  {
    href: '#intake',
    step: '01',
    title: 'Source intake',
    detail: 'Normalise ledgers, statements, invoices & settlements with reference hashes.',
  },
  {
    href: '#reconciliation-investigation',
    step: '02',
    title: 'Cross-system comparison',
    detail: 'Match lines across systems and isolate duplicates or cut-off gaps.',
  },
  {
    href: '#reconciliation-investigation',
    step: '03',
    title: 'Exception grouping',
    detail: 'Link ledger postings, PDFs & probable cause under one record.',
  },
  {
    href: '#close-approval',
    step: '04',
    title: 'Authorised close',
    detail: 'Route reviewer notes and partner approval to an immutable audit log.',
  },
];

export default function HowItWorks() {
  return (
    <div className={styles.page}>
      {/* SECTION 01 — EDITORIAL PIPELINE HERO + CONTINUOUS HORIZONTAL TIMELINE */}
      <section className={styles.hero}>
        <div className={styles.heroAtmosphere} aria-hidden="true" />
        <div className={`page-width ${styles.heroInnerWrap}`}>
          <div className={styles.heroHeaderRow}>
            <div className={styles.heroInner}>
              <div className="cv-eyebrow">
                <span className="cv-eyebrow-dot" />
                <span>Operational Workflow</span>
              </div>
              <h1 className={styles.heroTitle}>
                From scattered records to an
                <span>auditable close.</span>
              </h1>
              <p className={styles.heroLead}>
                ClientVault connects source intake, cross-system reconciliation, exception investigation, and human-controlled approval into one sequential close pipeline.
              </p>
            </div>
            <div className={styles.heroActions}>
              <Link href="/capabilities" className="cv-btn cv-btn-secondary">
                Explore Capabilities
              </Link>
              <Link href="/contact" className="cv-btn cv-btn-primary">
                Request a Pilot
              </Link>
            </div>
          </div>

          <nav
            className={styles.timelineTrack}
            aria-label="Four-stage operational close workflow"
          >
            <div className={styles.timelineAxis} aria-hidden="true" />
            {timelineStages.map((stage) => (
              <a key={stage.step} href={stage.href} className={styles.timelineStep}>
                <span className={styles.timelineNode}>{stage.step}</span>
                <strong>{stage.title}</strong>
                <p>{stage.detail}</p>
              </a>
            ))}
          </nav>
        </div>
      </section>

      {/* SECTIONS 02, 03, 04 */}
      <WorkflowStages />
    </div>
  );
}
