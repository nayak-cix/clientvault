import type { Metadata } from 'next';
import Link from 'next/link';
import Reveal from '@/components/Reveal';
import styles from './pricing.module.css';

export const metadata: Metadata = {
  title: 'Pricing',
  description: 'Explore ClientVault evaluation, firm-wide rollout, and deployment options.',
};

const plans = [
  {
    id: '01',
    title: 'Pilot Evaluation',
    subtitle: 'Evaluate ClientVault within your firm',
    price: 'Scope-based',
    priceNote: 'Defined individually after technical assessment',
    action: 'Request a pilot',
    href: '/contact',
    features: [
      'Locally runnable application in your environment',
      'Defined evaluation period',
      'Agreed client portfolio scope',
      'Selected reconciliation sources',
      'Tenant isolation, RBAC, and audit logging',
    ],
  },
  {
    id: '02',
    title: 'Firm-wide Rollout',
    subtitle: 'Coordinate financial close across teams',
    price: 'Custom quote',
    priceNote: 'Based on firm size and workflow requirements',
    action: 'Discuss firm rollout',
    href: '/contact',
    featured: true,
    features: [
      'Portfolio-wide close visibility',
      'Preparer, reviewer, and partner workflows',
      'Configurable approval gates',
      'Reviewer ownership and routing',
      'Onboarding and technical support',
      'Agreed release cadence',
    ],
  },
  {
    id: '03',
    title: 'Deployment Assessment',
    subtitle: 'Define the technical and operational scope',
    price: 'Based on requirements',
    priceNote: 'Commercial terms confirmed individually',
    action: 'Discuss requirements',
    href: '/contact',
    features: [
      'Deployment environment assessment',
      'Integration and reconciliation requirements',
      'Security and governance considerations',
      'Data volume and workflow coverage',
      'Support and maintenance expectations',
    ],
  },
];

const comparisonRows = [
  {
    dimension: 'Deployment model',
    pilot: 'Locally runnable in firm environment',
    rollout: 'Firm-designated deployment environment',
    assessment: 'Environment & infrastructure scoped',
  },
  {
    dimension: 'Portfolio coverage',
    pilot: 'Agreed evaluation client subset',
    rollout: 'Portfolio-wide multi-entity visibility',
    assessment: 'Data volume & entity sizing reviewed',
  },
  {
    dimension: 'Approval & RBAC',
    pilot: 'Tenant isolation, RBAC & audit log',
    rollout: 'Configurable preparer, reviewer & partner gates',
    assessment: 'Security & governance policy alignment',
  },
  {
    dimension: 'Reconciliation sources',
    pilot: 'Selected source feeds in scope',
    rollout: 'Full cross-system close coverage',
    assessment: 'Source formats & integration mapped',
  },
  {
    dimension: 'Commercial terms',
    pilot: 'Agreed prior to pilot start',
    rollout: 'Custom quote by firm size & coverage',
    assessment: 'Confirmed after technical review',
  },
];

const scopeDrivers = [
  {
    index: '01',
    title: 'Firm profile',
    detail: 'Number of reviewers, client entities, and operational teams.',
  },
  {
    index: '02',
    title: 'Workflow coverage',
    detail: 'Reconciliation sources, document types, and exception workflows in scope.',
  },
  {
    index: '03',
    title: 'Deployment requirements',
    detail: 'Local environment, security controls, and system integration needs.',
  },
  {
    index: '04',
    title: 'Ongoing support',
    detail: 'Onboarding, team training, maintenance, and release cadence.',
  },
];

const pricingFaqs = [
  {
    question: 'Is the pilot cloud-hosted?',
    answer:
      'The initial evaluation can be delivered as a locally runnable application installed within your firm’s designated environment, subject to technical and security requirements.',
  },
  {
    question: 'Is the evaluation free?',
    answer:
      'Evaluation terms are agreed individually before a pilot begins. Contact us to confirm scope, duration, and responsibilities.',
  },
  {
    question: 'Does ClientVault replace accounting software?',
    answer:
      'No. It works alongside existing general ledger and accounting systems to support close coordination and exception investigation.',
  },
  {
    question: 'Can it post financial adjustments automatically?',
    answer:
      'No. Financial adjustments and ledger postings remain subject to review and approval by authorised firm personnel.',
  },
];

export default function Pricing() {
  return (
    <div className={styles.pricingPage}>
      {/* SECTION 01 — EDITORIAL PRICING MATRIX */}
      <section className={styles.heroBand}>
        <div className={styles.heroGlow} aria-hidden="true" />
        <div className={`page-width ${styles.heroInner}`}>
          <div className={styles.heroHeader}>
            <div>
              <div className="cv-eyebrow">
                <span className="cv-eyebrow-dot" />
                <span>Commercial Scope</span>
              </div>
              <h1>
                Clear scope.
                <span>Practical adoption.</span>
              </h1>
            </div>
            <p>
              No publicly fixed pricing. Commercial terms reflect your firm’s workflow coverage, client portfolio size, and deployment model.
            </p>
          </div>

          <div className={styles.cadenceBar} aria-label="Adoption sequence">
            <div className={styles.cadenceStep}>
              <span>01</span>
              <strong>Technical &amp; workflow assessment</strong>
            </div>
            <div className={styles.cadenceStep}>
              <span>02</span>
              <strong>Scoped local pilot evaluation</strong>
            </div>
            <div className={styles.cadenceStep}>
              <span>03</span>
              <strong>Firm-wide close coordination</strong>
            </div>
          </div>

          <div className={styles.tierMatrix}>
            {plans.map((plan) => (
              <article
                key={plan.id}
                className={`${styles.tierCol} ${plan.featured ? styles.tierColFeatured : ''}`}
              >
                <div className={styles.tierTop}>
                  <div className={styles.tierMeta}>
                    <span>{plan.id}</span>
                    {plan.featured && (
                      <span className="cv-pill cv-pill-teal">Firm-wide adoption</span>
                    )}
                  </div>
                  <h2>{plan.title}</h2>
                  <p className={styles.subtitle}>{plan.subtitle}</p>

                  <div className={styles.priceBlock}>
                    <div className={styles.price}>{plan.price}</div>
                    <p className={styles.priceNote}>{plan.priceNote}</p>
                  </div>

                  <Link
                    href={plan.href}
                    className={`cv-btn ${plan.featured ? 'cv-btn-primary' : 'cv-btn-secondary'} ${styles.tierBtn}`}
                  >
                    {plan.action}
                  </Link>
                  <span className={styles.actionNote}>No publicly fixed pricing</span>
                </div>

                <ul className={styles.tierFeatures}>
                  {plan.features.map((feature) => (
                    <li key={feature}>{feature}</li>
                  ))}
                </ul>
              </article>
            ))}
          </div>
        </div>
      </section>

      {/* SECTION 02 — STRUCTURED COMPARISON MATRIX */}
      <section className={styles.compareBand}>
        <div className="page-width">
          <Reveal>
            <div className={styles.compareHead}>
              <div className="cv-eyebrow">
                <span className="cv-eyebrow-dot" />
                <span>Scope Comparison</span>
              </div>
              <h2>Engagement model comparison</h2>
              <p>
                Every engagement preserves firm-controlled governance, tenant isolation, and unmodified external accounting ledgers.
              </p>
            </div>

            <div className={styles.tableScroll}>
              <table className={styles.compareTable}>
                <thead>
                  <tr>
                    <th scope="col">Dimension</th>
                    <th scope="col">Pilot Evaluation</th>
                    <th scope="col">Firm-wide Rollout</th>
                    <th scope="col">Deployment Assessment</th>
                  </tr>
                </thead>
                <tbody>
                  {comparisonRows.map((row) => (
                    <tr key={row.dimension}>
                      <td>{row.dimension}</td>
                      <td>{row.pilot}</td>
                      <td>{row.rollout}</td>
                      <td>{row.assessment}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Reveal>
        </div>
      </section>

      {/* SECTION 03 — SCOPE DRIVERS & COMMERCIAL FAQ */}
      <section id="scope-faq" className={styles.scopeBand}>
        <div className="page-width">
          <Reveal>
            <div className={styles.scopeSplit}>
              <div>
                <h2 className={styles.subHeading}>What shapes commercial scope</h2>
                <div className={styles.driverList}>
                  {scopeDrivers.map((driver) => (
                    <div key={driver.index} className={styles.driverRow}>
                      <span>{driver.index}</span>
                      <div>
                        <strong>{driver.title}</strong>
                        <p>{driver.detail}</p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              <div>
                <h2 className={styles.subHeading}>Commercial &amp; pilot questions</h2>
                <div className={styles.faqList}>
                  {pricingFaqs.map((faq) => (
                    <div key={faq.question} className={styles.faqItem}>
                      <h3>{faq.question}</h3>
                      <p>{faq.answer}</p>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </Reveal>
        </div>
      </section>
    </div>
  );
}
