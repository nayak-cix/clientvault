import type { Metadata } from 'next';
import Link from 'next/link';
import WorkflowStages from './WorkflowStages';
import styles from './how-it-works.module.css';

export const metadata: Metadata = {
  title: 'How It Works — Financial Close & Exception Workflow',
  description:
    'See how ClientVault connects financial records, reconciles cross-system transactions, investigates exceptions with AI-assisted context, and maintains an auditable close.',
};

const stageLinks = [
  { href: '#connect', label: '01 Connect' },
  { href: '#reconciliation', label: '02 Reconcile' },
  { href: '#exceptions', label: '03 Investigate' },
  { href: '#close-readiness', label: '04 Close & Audit' },
];

export default function HowItWorks() {
  return (
    <div className={styles.page}>
      <section className={styles.hero}>
        <div className="page-width">
          <div className={styles.heroInner}>
            <p className={styles.eyebrow}>Platform workflow</p>
            <h1 className={styles.heroTitle}>
              From scattered records
              <br />
              to an auditable close.
            </h1>
            <p className={styles.heroLead}>
              ClientVault brings intake, cross-system reconciliation, AI-assisted exception investigation, and partner sign-off into one structured close process.
            </p>
          </div>

          <div className={styles.processRailWrap}>
            <nav className={styles.processRail} aria-label="Workflow stages">
              {stageLinks.map((stage) => (
                <a key={stage.href} href={stage.href} className={styles.railItem}>
                  <span className={styles.railDot} aria-hidden="true" />
                  <span>{stage.label}</span>
                </a>
              ))}
            </nav>
          </div>
        </div>
      </section>

      <WorkflowStages />

      <section id="workflows" className={styles.oversightSection}>
        <div className="page-width">
          <div className={styles.oversightHeader}>
            <p className={styles.eyebrow}>Oversight &amp; Governance</p>
            <h2 className={styles.oversightTitle}>
              Human judgement stays in control.
            </h2>
            <p className={styles.oversightLead}>
              Automation handles comparison, grouping, and follow-up tracking. Authorised firm personnel retain responsibility for every financial decision.
            </p>
          </div>

          <div className={styles.oversightColumns}>
            <article className={styles.oversightCol}>
              <span className={styles.oversightIndex} aria-hidden="true" />
              <h3>Explicit ownership</h3>
              <p>
                Every open exception carries an assigned reviewer, clear priority, and documented next step across the firm’s client portfolio.
              </p>
            </article>

            <article className={styles.oversightCol}>
              <span className={styles.oversightIndex} aria-hidden="true" />
              <h3>Mandatory human approval</h3>
              <p>
                ClientVault does not independently authorise journal entries, ledger adjustments, statutory filings, or regulated accounting actions.
              </p>
            </article>

            <article className={styles.oversightCol}>
              <span className={styles.oversightIndex} aria-hidden="true" />
              <h3>Verifiable audit trail</h3>
              <p>
                Source records, exception explanations, client information requests, and sign-off decisions remain linked for partner and audit review.
              </p>
            </article>
          </div>
        </div>
      </section>

      <section className={styles.ctaSection}>
        <div className="page-width">
          <div className={styles.ctaInner}>
            <h2 className={styles.ctaTitle}>
              See ClientVault on your own close workflow.
            </h2>
            <p className={styles.ctaLead}>
              Walk through the reconciliation and exception process with your firm’s records and evaluation scope.
            </p>
            <div className={styles.ctaActions}>
              <Link href="/contact" className={styles.ctaPrimary}>
                Request a Demo
              </Link>
              <Link href="/pricing" className={styles.ctaSecondary}>
                View pricing approach
              </Link>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
