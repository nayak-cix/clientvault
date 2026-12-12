import type { Metadata } from 'next';
import Link from 'next/link';

export const metadata: Metadata = {
  title: 'ClientVault | AI Financial Close Automation & Exception Management',
  description:
    'ClientVault is an AI-powered financial close automation and account reconciliation software platform for accounting and bookkeeping firms. Detect anomalies, investigate exceptions, and maintain clear audit trails.',
  keywords: [
    'financial close automation',
    'account reconciliation software',
    'AI accounting workflow',
    'exception management',
    'accounting firm software',
  ],
  openGraph: {
    title: 'ClientVault — Financial Close & Exception Intelligence for Accounting Firms',
    description:
      'AI-powered account reconciliation, transaction anomaly detection, exception management, and close visibility built for accounting and bookkeeping firms.',
    type: 'website',
  },
};

const featureCards = [
  {
    id: 'reconciliation',
    eyebrow: 'ACCOUNT RECONCILIATION',
    title: 'Cross-system reconciliation in one view',
    description:
      'Compare bank statements, general ledgers, invoices, payroll, and settlement reports together.',
    tone: 'gradient-blue',
    preview: (
      <div className="cv-card-widget cv-widget-light">
        <div className="cv-widget-header">
          <span className="cv-widget-dot" />
          <span>Ledger vs. Bank Match</span>
          <span className="cv-badge cv-badge-blue">Synced</span>
        </div>
        <div className="cv-widget-rows">
          <div className="cv-widget-row">
            <span>Operating bank feed</span>
            <span className="cv-status-ok">Matched</span>
          </div>
          <div className="cv-widget-row">
            <span>Gateway settlements</span>
            <span className="cv-status-ok">Matched</span>
          </div>
          <div className="cv-widget-row">
            <span>Vendor clearing ledger</span>
            <span className="cv-status-flag">1 variance</span>
          </div>
        </div>
      </div>
    ),
  },
  {
    id: 'ai-investigation',
    eyebrow: 'AI ACCOUNTING WORKFLOW',
    title: 'AI-assisted exception investigation',
    description:
      'Trace likely causes behind mismatches with direct links to supporting transactions and documents.',
    tone: 'ice-cyan',
    preview: (
      <div className="cv-card-widget cv-widget-chat">
        <div className="cv-chat-prompt">
          Why is the vendor clearing balance out of alignment this period?
        </div>
        <div className="cv-chat-reply">
          <span className="cv-ai-spark" aria-hidden="true">✦</span>
          <div>
            <strong>Trace ready:</strong> 2 settlement timing differences and 1 duplicate vendor reference linked.
          </div>
        </div>
        <div className="cv-chat-pill">Inspect source records →</div>
      </div>
    ),
  },
  {
    id: 'anomaly-detection',
    eyebrow: 'TRANSACTION ANOMALY DETECTION',
    title: 'Surface duplicate and unusual entries early',
    description:
      'Flag duplicate references, missing supporting records, and unexplained balance movements before review.',
    tone: 'dark-slate',
    preview: (
      <div className="cv-card-widget cv-widget-light">
        <div className="cv-widget-header">
          <span>Anomaly Scan</span>
          <span className="cv-badge cv-badge-amber">3 flagged</span>
        </div>
        <div className="cv-widget-rows">
          <div className="cv-widget-row">
            <span>Duplicate invoice ref</span>
            <span className="cv-status-flag">Review</span>
          </div>
          <div className="cv-widget-row">
            <span>Unmatched card payout</span>
            <span className="cv-status-flag">Review</span>
          </div>
          <div className="cv-widget-row">
            <span>Missing expense receipt</span>
            <span className="cv-status-muted">Requested</span>
          </div>
        </div>
      </div>
    ),
  },
  {
    id: 'exception-management',
    eyebrow: 'EXCEPTION MANAGEMENT',
    title: 'Group, prioritise, and assign open items',
    description:
      'Organise related discrepancies by materiality and owner so nothing gets lost between staff and clients.',
    tone: 'soft-sky',
    preview: (
      <div className="cv-card-widget cv-widget-light">
        <div className="cv-widget-header">
          <span>Exception Queue</span>
          <span className="cv-badge cv-badge-slate">Assigned</span>
        </div>
        <div className="cv-queue-chips">
          <span className="cv-chip cv-chip-high">High priority · Bank variance</span>
          <span className="cv-chip cv-chip-med">Medium · Duplicate bill ref</span>
          <span className="cv-chip cv-chip-low">Client follow-up · Receipt pending</span>
        </div>
      </div>
    ),
  },
  {
    id: 'approval-workflows',
    eyebrow: 'APPROVAL WORKFLOWS',
    title: 'Controlled resolution with human sign-off',
    description:
      'Coordinate document requests and escalations while keeping ledger adjustments under authorised approval.',
    tone: 'deep-navy',
    preview: (
      <div className="cv-card-widget cv-widget-light">
        <div className="cv-widget-header">
          <span>Resolution Control</span>
          <span className="cv-badge cv-badge-blue">Partner gate</span>
        </div>
        <div className="cv-approval-steps">
          <div className="cv-step done">
            <span aria-hidden="true">✓</span> Evidence attached by preparer
          </div>
          <div className="cv-step done">
            <span aria-hidden="true">✓</span> Exception explanation verified
          </div>
          <div className="cv-step pending">
            <span aria-hidden="true">•</span> Authorised partner sign-off
          </div>
        </div>
      </div>
    ),
  },
  {
    id: 'audit-close',
    eyebrow: 'AUDIT TRAILS & CLOSE VISIBILITY',
    title: 'Full audit trails and close readiness',
    description:
      'Monitor close progress across every client entity with timestamped review decisions and evidence links.',
    tone: 'gradient-indigo',
    preview: (
      <div className="cv-card-widget cv-widget-light">
        <div className="cv-widget-header">
          <span>Client Close Readiness</span>
          <span className="cv-badge cv-badge-blue">Audit trail</span>
        </div>
        <div className="cv-progress-list">
          <div>
            <div className="cv-progress-label">
              <span>Bank &amp; ledger checks</span>
              <span>Reviewed</span>
            </div>
            <div className="cv-progress-bar">
              <span style={{ width: '92%' }} />
            </div>
          </div>
          <div>
            <div className="cv-progress-label">
              <span>Open exceptions</span>
              <span>In review</span>
            </div>
            <div className="cv-progress-bar">
              <span className="is-accent" style={{ width: '68%' }} />
            </div>
          </div>
          <div>
            <div className="cv-progress-label">
              <span>Partner sign-off log</span>
              <span>Traceable</span>
            </div>
            <div className="cv-progress-bar">
              <span style={{ width: '80%' }} />
            </div>
          </div>
        </div>
      </div>
    ),
  },
];

const securityPillars = [
  {
    tag: '01 / DEPLOYMENT',
    title: 'Firm-controlled environment',
    text: 'For initial evaluations, ClientVault can be supplied as a locally runnable application within your firm’s designated environment without requiring immediate cloud migration.',
  },
  {
    tag: '02 / AUTHORITY',
    title: 'Human approval stays mandatory',
    text: 'Automation assists with matching, anomaly detection, and follow-up coordination. Financial adjustments, journal entries, and statutory decisions remain with authorised personnel.',
  },
  {
    tag: '03 / TRACEABILITY',
    title: 'Evidence-linked audit trails',
    text: 'Every flagged discrepancy, assigned task, client request, and resolution decision stays connected to its underlying records for straightforward partner and audit review.',
  },
];

export default function Home() {
  return (
    <div className="cv-home">
      {/* Hero section — modeled on 4th reference composition */}
      <section className="cv-hero">
        <div className="page-width cv-hero-grid">
          <div className="cv-hero-copy">
            <p className="cv-eyebrow">AI ACCOUNTING WORKFLOW · FOR ACCOUNTING FIRMS</p>
            <h1 className="cv-hero-title">
              Close books faster.
              <br />
              Control every{' '}
              <span className="cv-hero-highlight">exception.</span>
            </h1>
            <p className="cv-hero-lede">
              ClientVault is AI-powered financial close automation and account reconciliation software for accounting and bookkeeping firms. Detect transaction anomalies, trace supporting evidence, and keep partner approvals in command.
            </p>
            <div className="cv-hero-actions">
              <Link className="cv-btn cv-btn-primary" href="/contact">
                Request a product discussion
              </Link>
              <Link className="cv-btn cv-btn-outline" href="/how-it-works">
                See how it works
              </Link>
            </div>
            <div className="cv-hero-sublinks">
              <Link href="/pricing" className="cv-inline-link">
                Explore pilot &amp; pricing approach <span aria-hidden="true">→</span>
              </Link>
              <span className="cv-sublink-sep" aria-hidden="true">·</span>
              <Link href="/#features" className="cv-inline-link">
                Review platform capabilities <span aria-hidden="true">→</span>
              </Link>
            </div>
          </div>

          <div
            className="cv-hero-visual"
            role="img"
            aria-label="ClientVault month-end close and exception management workspace preview showing matched bank reconciliations, flagged vendor exceptions, and linked source evidence."
          >
            <div className="cv-visual-blob" aria-hidden="true" />
            <div className="cv-visual-ring" aria-hidden="true" />

            <div className="cv-workspace-card">
              <div className="cv-workspace-top">
                <div>
                  <span className="cv-workspace-kicker">CLOSE WORKSPACE</span>
                  <strong className="cv-workspace-title">Monthly Close Queue</strong>
                </div>
                <span className="cv-workspace-tag">Illustrative view</span>
              </div>

              <div className="cv-workspace-list">
                <div className="cv-workspace-row">
                  <div>
                    <strong>Bank-to-ledger reconciliation</strong>
                    <small>Operating &amp; settlement accounts</small>
                  </div>
                  <span className="cv-pill cv-pill-ok">Matched</span>
                </div>
                <div className="cv-workspace-row">
                  <div>
                    <strong>Vendor clearing variance</strong>
                    <small>Duplicate invoice reference flagged</small>
                  </div>
                  <span className="cv-pill cv-pill-alert">Exception</span>
                </div>
                <div className="cv-workspace-row">
                  <div>
                    <strong>Payroll &amp; expense accruals</strong>
                    <small>Supporting schedule attached</small>
                  </div>
                  <span className="cv-pill cv-pill-review">In review</span>
                </div>
              </div>

              <div className="cv-workspace-foot">
                <span>Audit trail active</span>
                <span>Partner sign-off required</span>
              </div>
            </div>

            <div className="cv-float-card cv-float-top">
              <div className="cv-float-label">Reconciliation check</div>
              <div className="cv-float-main">
                <strong>Source evidence linked</strong>
                <span className="cv-verified-pill">
                  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <path d="M3.5 8.5 6.5 11.5 12.5 4.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  Verified
                </span>
              </div>
            </div>

            <div className="cv-float-card cv-float-bottom">
              <span className="cv-float-dot" aria-hidden="true" />
              <div>
                <strong>AI Investigation Trace</strong>
                <small>2 timing items · 1 duplicate ref isolated</small>
              </div>
            </div>

            <svg
              className="cv-accent-spark"
              width="36"
              height="36"
              viewBox="0 0 36 36"
              fill="none"
              aria-hidden="true"
            >
              <path
                d="M18 2L21.6 14.4L34 18L21.6 21.6L18 34L14.4 21.6L2 18L14.4 14.4L18 2Z"
                fill="#174fbd"
                fillOpacity="0.16"
              />
            </svg>
          </div>
        </div>
      </section>

      {/* Bento control & operating model band — inspired by 1st reference */}
      <section className="cv-bento-band">
        <div className="page-width cv-bento-grid">
          <article className="cv-bento-primary">
            <p className="cv-bento-eyebrow">ACCOUNTING FIRM SOFTWARE</p>
            <h2>
              Every close item traced to source records, with professional judgement in command.
            </h2>
            <p className="cv-bento-copy">
              Month-end work spans bank feeds, ledgers, invoices, client replies, and review notes. ClientVault brings those moving parts into one structured workflow.
            </p>
            <div className="cv-pipeline-strip" aria-label="Close workflow stages">
              <span>01. Source records</span>
              <span aria-hidden="true">→</span>
              <span>02. Reconciliation</span>
              <span aria-hidden="true">→</span>
              <span>03. AI trace</span>
              <span aria-hidden="true">→</span>
              <span>04. Partner sign-off</span>
            </div>
            <Link href="/how-it-works" className="cv-bento-link">
              Understand the platform <span aria-hidden="true">→</span>
            </Link>
          </article>

          <div className="cv-bento-stack">
            <article className="cv-bento-tile cv-tile-cyan">
              <span className="cv-tile-tag">EVIDENCE FIRST</span>
              <h3>Traceable findings across systems</h3>
              <p>
                Group related mismatches across banking, billing, and payroll so reviewers evaluate causes rather than isolated symptoms.
              </p>
            </article>

            <article className="cv-bento-tile cv-tile-cobalt">
              <span className="cv-tile-tag">CONTROLLED GOVERNANCE</span>
              <h3>Authorised human approval</h3>
              <p>
                Automated workflows prepare evidence and route requests, while qualified staff retain final ledger and posting sign-off.
              </p>
            </article>
          </div>
        </div>
      </section>

      {/* Feature-card grid — modeled on 5th reference */}
      <section id="features" className="cv-features-section">
        <div className="page-width">
          <div className="cv-section-header">
            <div>
              <p className="cv-eyebrow">PLATFORM CAPABILITIES</p>
              <h2>
                Built for account reconciliation, exception management, and close visibility.
              </h2>
            </div>
            <p className="cv-section-desc">
              A connected AI accounting workflow covering reconciliation, anomaly detection, investigation, approvals, and audit trails across your client portfolio.
            </p>
          </div>

          <div className="cv-feature-grid">
            {featureCards.map((card) => (
              <article key={card.id} className={`cv-feature-card cv-card-${card.tone}`}>
                <div className="cv-feature-head">
                  <span className="cv-feature-eyebrow">{card.eyebrow}</span>
                  <h3>{card.title}</h3>
                  <p>{card.description}</p>
                </div>
                <div className="cv-feature-visual">{card.preview}</div>
              </article>
            ))}
          </div>

          <div className="cv-section-footer">
            <Link href="/how-it-works" className="cv-inline-link">
              Explore the complete 5-step close workflow <span aria-hidden="true">→</span>
            </Link>
          </div>
        </div>
      </section>

      {/* Deep indigo AI close visibility band — inspired by 3rd reference */}
      <section className="cv-showcase-band">
        <div className="page-width cv-showcase-grid">
          <div className="cv-showcase-copy">
            <p className="cv-showcase-eyebrow">FINANCIAL CLOSE AUTOMATION</p>
            <h2>See every client close clearly before deadlines hit.</h2>
            <p className="cv-showcase-text">
              Move away from scattered spreadsheets and status chasing. ClientVault surfaces open exceptions, pending client documents, and unresolved dependencies across your portfolio so teams prioritise high-impact review work early.
            </p>
            <div className="cv-showcase-actions">
              <Link className="cv-btn cv-btn-mint" href="/pricing">
                View pricing &amp; pilot scope
              </Link>
              <Link className="cv-link-light" href="/contact">
                Discuss your workflow <span aria-hidden="true">→</span>
              </Link>
            </div>
          </div>

          <div className="cv-showcase-visual">
            <div className="cv-showcase-card cv-showcase-card-top">
              <div>
                <span className="cv-mini-label">Portfolio Readiness</span>
                <strong>Dependencies tracked by entity</strong>
              </div>
              <span className="cv-pill cv-pill-ok">Active</span>
            </div>

            <div className="cv-showcase-card cv-showcase-chart-card">
              <div className="cv-chart-head">
                <div>
                  <span className="cv-mini-label">Close Visibility</span>
                  <strong>Structured period progression</strong>
                </div>
                <span className="cv-mini-muted">Illustrative trend</span>
              </div>
              <svg
                viewBox="0 0 360 110"
                className="cv-trend-svg"
                role="img"
                aria-label="Illustrative financial close completion curve rising steadily through the month-end cycle"
              >
                <defs>
                  <linearGradient id="cvCloseGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#174fbd" stopOpacity="0.22" />
                    <stop offset="100%" stopColor="#174fbd" stopOpacity="0.01" />
                  </linearGradient>
                </defs>
                <path
                  d="M10 92 C60 88, 95 72, 140 70 C190 68, 225 46, 275 40 C310 36, 330 22, 350 16 L350 104 L10 104 Z"
                  fill="url(#cvCloseGrad)"
                />
                <path
                  d="M10 92 C60 88, 95 72, 140 70 C190 68, 225 46, 275 40 C310 36, 330 22, 350 16"
                  fill="none"
                  stroke="#174fbd"
                  strokeWidth="3"
                  strokeLinecap="round"
                />
                <circle cx="350" cy="16" r="5" fill="#174fbd" />
              </svg>
              <div className="cv-chart-axis">
                <span>Day 1</span>
                <span>Day 5</span>
                <span>Day 10</span>
                <span>Close Review</span>
              </div>
            </div>

            <div className="cv-showcase-card cv-showcase-card-bottom">
              <span className="cv-ai-spark" aria-hidden="true">✦</span>
              <span>Audit trail &amp; exception history preserved for every client period</span>
            </div>
          </div>
        </div>
      </section>

      {/* Compact Security & Governance section */}
      <section id="security" className="cv-security-section">
        <div className="page-width">
          <div className="cv-security-head">
            <p className="cv-eyebrow">SECURITY, DEPLOYMENT &amp; CONTROL</p>
            <h2>Designed for firm-managed evaluation and review control.</h2>
          </div>

          <div className="cv-security-grid">
            {securityPillars.map((item) => (
              <article key={item.tag} className="cv-security-card">
                <span className="cv-security-tag">{item.tag}</span>
                <h3>{item.title}</h3>
                <p>{item.text}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      {/* Closing Conversion CTA */}
      <section className="cv-cta-section">
        <div className="page-width">
          <div className="cv-cta-banner">
            <div className="cv-cta-copy">
              <p className="cv-eyebrow">NEXT STEP</p>
              <h2>Make every financial close more transparent and accountable.</h2>
              <p>
                Speak with us about your firm’s current reconciliation sources, exception review process, and pilot scope.
              </p>
            </div>
            <div className="cv-cta-actions">
              <Link className="cv-btn cv-btn-primary" href="/contact">
                Request a product discussion
              </Link>
              <Link className="cv-btn cv-btn-outline" href="/pricing">
                View pricing approach
              </Link>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
