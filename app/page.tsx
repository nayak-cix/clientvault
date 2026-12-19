import type { Metadata } from 'next';
import Link from 'next/link';
import HomeCloseConvergence from '@/components/HomeCloseConvergence';
import HomeHeroVisual from '@/components/HomeHeroVisual';
import HomePlatformShowcase from '@/components/HomePlatformShowcase';
import Reveal from '@/components/Reveal';
import styles from './home.module.css';

export const metadata: Metadata = {
  title: 'ClientVault | Financial Close, Reconciliation & Exception Intelligence',
  description:
    'ClientVault is a financial close, reconciliation, and exception intelligence platform for accounting and bookkeeping firms. Works alongside existing accounting systems with human-controlled approvals.',
  keywords: [
    'financial close automation',
    'account reconciliation software',
    'exception intelligence',
    'accounting firm software',
    'audit trail',
  ],
  openGraph: {
    title: 'ClientVault — Financial Close & Exception Intelligence for Accounting Firms',
    description:
      'Cross-system reconciliation, exception investigation, and close readiness governance built for accounting and bookkeeping firms.',
    type: 'website',
  },
};

const compatSystems = [
  'General Ledger Extracts',
  'Bank Statement Feeds',
  'AP Sub-Ledgers',
  'Vendor Invoice PDFs',
  'Gateway Settlements',
  'Payroll Clearing',
];

const controlLayers = [
  {
    tag: 'PROVENANCE',
    title: 'Source-document traceability',
    detail:
      'Ledger postings, bank feeds, and vendor PDFs retain verifiable reference links and payload hashes.',
  },
  {
    tag: 'SEPARATION OF DUTIES',
    title: 'Human-controlled approvals',
    detail:
      'Dual-actor constraints separate preparers from partner approvers. Automation never auto-posts entries.',
  },
  {
    tag: 'RLS + RBAC',
    title: 'Firm-level tenant isolation',
    detail:
      'Row-Level Security fails closed without active firm context, backed by TOTP MFA and local deployment options.',
  },
  {
    tag: 'AUDIT TRAIL',
    title: 'Immutable chronological log',
    detail:
      'Every assignment, evidence request, classification change, and sign-off decision remains append-only.',
  },
];

export default function Home() {
  return (
    <div className={`cv-editorial ${styles.homePage}`}>
      {/* BAND 01 — ATMOSPHERIC EDITORIAL HERO */}
      <section className={styles.heroSection}>
        <div className={styles.heroAtmosphere} aria-hidden="true" />
        <div className={`page-width ${styles.heroInner}`}>
          <div className={styles.heroGrid}>
            <div>
              <h1 className={styles.heroTitle}>
                Close books with clarity.
                <span className={styles.heroTitleSecondary}>Control every exception.</span>
              </h1>

              <p className={styles.heroLede}>
                Cross-system reconciliation, exception investigation, and close governance alongside your existing accounting systems.
              </p>

              <div className={styles.heroActions}>
                <Link className={`cv-btn cv-btn-primary ${styles.heroPrimaryBtn}`} href="/contact">
                  Request a Pilot
                </Link>
                <Link
                  className={`cv-btn cv-btn-secondary ${styles.heroSecondaryBtn}`}
                  href="/capabilities"
                >
                  Explore Capabilities
                </Link>
              </div>

              <p className={styles.heroCompat}>
                <strong>Read-only alongside systems of record.</strong> Authorised partner sign-off governs every posting.
              </p>
            </div>

            <HomeHeroVisual />
          </div>

          <div className={styles.compatStrip} aria-label="Supported financial data sources">
            <span className={styles.compatLabel}>Built to reconcile across</span>
            <div className={styles.compatItems}>
              {compatSystems.map((item) => (
                <span key={item} className={styles.compatItem}>
                  <span className={styles.compatIcon} aria-hidden="true">
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
                      <path d="m5 12 5 5L20 7" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </span>
                  {item}
                </span>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* BAND 02 — THE CLIENTVAULT PLATFORM (INTERACTIVE 3-TAB SHOWCASE) */}
      <section className={styles.platformSection}>
        <div className="page-width">
          <Reveal>
            <div className={styles.sectionCenterHead}>
              <h2>The ClientVault Platform</h2>
              <p>
                Reconciliation, exception investigation, and partner close governance in one workspace.
              </p>
            </div>

            <HomePlatformShowcase />
          </Reveal>
        </div>
      </section>

      {/* BAND 03 — FINANCIAL CLOSE PROBLEM & CONVERGENCE VISUALIZATION */}
      <section className={styles.convergenceSection}>
        <div className="page-width">
          <Reveal>
            <div className={styles.convergenceGrid}>
              <div className={styles.convergenceCopy}>
                <h2>Traceable close convergence.</h2>
                <p>
                  Separate real posting errors from period cut-off timing so reviewers focus on material exposure.
                </p>

                <div className={styles.convergenceFacts}>
                  <div className={styles.convergenceFact}>
                    <span>Intake</span>
                    <p>Hash-verified extracts preserve source trace IDs.</p>
                  </div>
                  <div className={styles.convergenceFact}>
                    <span>Lineage</span>
                    <p>Duplicates and unmatched payouts group into single exceptions.</p>
                  </div>
                  <div className={styles.convergenceFact}>
                    <span>Governance</span>
                    <p>Reviewer notes and sign-offs append to an immutable log.</p>
                  </div>
                </div>
              </div>

              <HomeCloseConvergence />
            </div>
          </Reveal>
        </div>
      </section>

      {/* BAND 04 — LAYERED CONTROL & PROVENANCE ARCHITECTURE (DARK MIDNIGHT NAVY) */}
      <section id="trust" className={styles.trustSection}>
        <div className={styles.trustAtmosphere} aria-hidden="true" />
        <div className={`page-width ${styles.trustInner}`}>
          <Reveal>
            <div className={styles.trustTop}>
              <div>
                <h2>Auditability under firm control.</h2>
              </div>
              <p>
                Automation prepares evidence and comparisons. Authorised personnel retain every financial approval.
              </p>
            </div>

            <div className={styles.archStrip} aria-label="Control and security layers">
              {controlLayers.map((layer) => (
                <div key={layer.tag} className={styles.archCol}>
                  <span className={styles.archTag}>{layer.tag}</span>
                  <h3>{layer.title}</h3>
                  <p>{layer.detail}</p>
                </div>
              ))}
            </div>

            <div className={styles.trustFoot}>
              <span>
                Supports firm-hosted local deployment without immediate cloud migration.
              </span>
              <Link href="/how-it-works" className="cv-inline-link-light">
                See the four-stage close workflow <span aria-hidden="true">→</span>
              </Link>
            </div>
          </Reveal>
        </div>
      </section>

      {/* BAND 05 — FIRM PRACTICE PROFILES (ASYMMETRIC EDITORIAL LAYOUT) */}
      <section className={styles.practicesSection}>
        <div className="page-width">
          <Reveal>
            <div className={styles.sectionCenterHead}>
              <h2>Built for firm close teams.</h2>
              <p>
                Illustrative operating profiles for recurring close control.
              </p>
            </div>

            <div className={styles.practiceGrid}>
              <article className={`${styles.practicePanel} ${styles.practicePanelTeal}`}>
                <div>
                  <span className={styles.practiceType}>Illustrative Profile · Advisory Firm</span>
                  <div className={styles.practiceMetric}>100%</div>
                  <h3>Source-to-ledger trace retained</h3>
                  <p>
                    Senior reviewers inspect linked bank statements and vendor PDFs directly beside each flagged variance.
                  </p>
                </div>
                <div className={styles.practiceTags}>
                  <span className={styles.practiceTagLight}>Reconciliation</span>
                  <span className={styles.practiceTagLight}>Provenance</span>
                </div>
              </article>

              <article className={`${styles.practicePanel} ${styles.practicePanelEditorial}`}>
                <div>
                  <span className={styles.practiceType}>Illustrative Profile · Multi-Entity Practice</span>
                  <h3>Isolating duplicates before partner review</h3>
                  <p>
                    Preparers clear duplicate postings, missing receipts, and T+1 cut-off differences in one queue before partner review.
                  </p>
                </div>
                <div style={{ marginTop: 24 }}>
                  <Link href="/capabilities#exceptions" className="cv-inline-link">
                    Inspect exception grouping <span aria-hidden="true">→</span>
                  </Link>
                  <div className={styles.practiceTags}>
                    <span className={styles.practiceTagDark}>Exception Lineage</span>
                    <span className={styles.practiceTagDark}>Advisory AI</span>
                    <span className={styles.practiceTagDark}>Client Queries</span>
                  </div>
                </div>
              </article>

              <article className={`${styles.practicePanel} ${styles.practicePanelDark}`}>
                <div>
                  <span className={styles.practiceType}>Illustrative Profile · Partner Governance</span>
                  <div className={styles.practiceMetric}>Dual-Actor</div>
                  <h3>Separation of duties enforced</h3>
                  <p>
                    Preparers document evidence while authorised partners retain final approval gates and period close lock.
                  </p>
                </div>
                <div className={styles.practiceTags}>
                  <span className={styles.practiceTagLight}>Partner Gate</span>
                  <span className={styles.practiceTagLight}>Audit Log</span>
                </div>
              </article>
            </div>
          </Reveal>
        </div>
      </section>

      {/* BAND 06 — INSIDE CLIENTVAULT ARCHITECTURE (1 + 3 EDITORIAL GRID) */}
      <section className={styles.insightsSection}>
        <div className="page-width">
          <Reveal>
            <div className={styles.insightsHeader}>
              <h2>Architecture</h2>
              <Link href="/capabilities" className={styles.insightsAllBtn}>
                All capabilities →
              </Link>
            </div>

            <div className={styles.insightsGrid}>
              <Link href="/capabilities#exceptions" className={styles.insightFeatured}>
                <div className={styles.insightVisualBanner}>
                  <svg viewBox="0 0 480 180" fill="none" style={{ width: '100%', height: 'auto', display: 'block' }} aria-hidden="true">
                    <rect x="20" y="16" width="440" height="148" rx="0" fill="#FFFFFF" stroke="#141414" strokeOpacity="0.14" />
                    <path d="M56 132 C 110 132, 130 62, 190 62 C 250 62, 270 132, 330 132" stroke="#7C8591" strokeWidth="2" fill="rgba(124,133,145,0.08)" />
                    <path d="M160 132 C 220 132, 245 42, 310 42 C 375 42, 395 132, 430 132" stroke="#075E59" strokeWidth="2.5" fill="rgba(7,94,89,0.12)" />
                    <path d="M210 58 H275" stroke="#C65B54" strokeWidth="1.75" strokeDasharray="4 3" />
                    <circle cx="275" cy="58" r="4" fill="#075E59" />
                    <text x="56" y="40" fill="#101D2C" fontSize="11" fontWeight="600" fontFamily="ui-monospace, monospace">
                      VARIANCE SEPARATION · TIMING VS. POSTING ERROR
                    </text>
                  </svg>
                </div>
                <div className={styles.insightFeaturedBody}>
                  <span className={styles.insightMeta}>Architecture</span>
                  <h3>Timing gaps versus true posting errors</h3>
                  <p>
                    Deterministic matching separates period cut-off differences from adjustments requiring action.
                  </p>
                </div>
              </Link>

              <div className={styles.insightStack}>
                <Link href="/how-it-works#intake" className={styles.insightItem}>
                  <div className={`${styles.insightThumb} ${styles.insightThumbTeal}`} aria-hidden="true">
                    <svg viewBox="0 0 110 64" fill="none" style={{ width: '100%', height: 'auto' }}>
                      <rect x="8" y="10" width="34" height="44" rx="0" fill="#FFFFFF" stroke="#1e4240" strokeOpacity="0.5" />
                      <rect x="68" y="10" width="34" height="44" rx="0" fill="#141414" />
                      <path d="M42 32 H68" stroke="#1e4240" strokeWidth="2" strokeDasharray="3 3" />
                    </svg>
                  </div>
                  <div className={styles.insightItemBody}>
                    <span className={styles.insightMeta}>Reconciliation</span>
                    <h3>Hash-verified source intake</h3>
                    <p>Read-only extracts across bank feeds and general ledgers.</p>
                  </div>
                </Link>

                <Link href="/capabilities#close-readiness" className={styles.insightItem}>
                  <div className={`${styles.insightThumb} ${styles.insightThumbViolet}`} aria-hidden="true">
                    <svg viewBox="0 0 110 64" fill="none" style={{ width: '100%', height: 'auto' }}>
                      <circle cx="34" cy="32" r="14" fill="#FFFFFF" stroke="#7662A8" strokeWidth="1.8" />
                      <circle cx="74" cy="32" r="14" fill="#7662A8" fillOpacity="0.2" stroke="#7662A8" strokeWidth="1.8" />
                      <path d="M48 32 H60" stroke="#101D2C" strokeWidth="1.8" />
                    </svg>
                  </div>
                  <div className={styles.insightItemBody}>
                    <span className={styles.insightMeta}>Governance</span>
                    <h3>Dual-actor partner sign-off</h3>
                    <p>Advisory intelligence prepares context; authorised staff approve close.</p>
                  </div>
                </Link>

                <Link href="/pricing" className={styles.insightItem}>
                  <div className={`${styles.insightThumb} ${styles.insightThumbNavy}`} aria-hidden="true">
                    <svg viewBox="0 0 110 64" fill="none" style={{ width: '100%', height: 'auto' }}>
                      <rect x="16" y="14" width="78" height="36" rx="0" fill="rgba(255,255,255,0.08)" stroke="rgba(255,255,255,0.28)" />
                      <circle cx="32" cy="32" r="5" fill="#c7dedc" />
                      <rect x="44" y="28" width="38" height="8" rx="0" fill="rgba(255,255,255,0.25)" />
                    </svg>
                  </div>
                  <div className={styles.insightItemBody}>
                    <span className={styles.insightMeta}>Deployment</span>
                    <h3>Local firm-hosted evaluation</h3>
                    <p>Assess reconciliation accuracy in your environment under pilot terms.</p>
                  </div>
                </Link>
              </div>
            </div>
          </Reveal>
        </div>
      </section>

      {/* BAND 07 — FINAL CONVERSION STAGE */}
      <section className={styles.ctaSection}>
        <div className="page-width">
          <Reveal>
            <div className={styles.ctaCenter}>
              <h2>Evaluate on a defined close scope.</h2>
              <p>
                Validate reconciliation accuracy on selected entities before a firm-wide rollout.
              </p>
              <div className={styles.ctaActions}>
                <Link className={`cv-btn cv-btn-primary ${styles.heroPrimaryBtn}`} href="/contact">
                  Request a Pilot
                </Link>
                <Link className={`cv-btn cv-btn-secondary ${styles.heroSecondaryBtn}`} href="/pricing">
                  View Pricing &amp; Scope
                </Link>
              </div>
            </div>

            <div className={styles.pilotScopeBar} aria-label="Pilot evaluation parameters">
              <div className={styles.pilotScopeCell}>
                <strong>Local deployment</strong>
                <span>Runs locally in your firm’s environment.</span>
              </div>
              <div className={styles.pilotScopeCell}>
                <strong>Defined scope</strong>
                <span>Agreed entities, sources, and evaluation period.</span>
              </div>
              <div className={styles.pilotScopeCell}>
                <strong>Tailored terms</strong>
                <span>Scoped to workflow coverage and deployment needs.</span>
              </div>
            </div>
          </Reveal>
        </div>
      </section>
    </div>
  );
}
