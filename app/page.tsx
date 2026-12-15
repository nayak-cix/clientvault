import type { Metadata } from 'next';
import Link from 'next/link';
import HomeDisciplines from '@/components/HomeDisciplines';
import HomeLedgerPreview from '@/components/HomeLedgerPreview';
import Reveal from '@/components/Reveal';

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
    <div className="cv-home">
      {/* SECTION 01 — EDITORIAL HERO & INTERACTIVE WORKBENCH PREVIEW */}
      <section className="cv-hero">
        <div className="page-width cv-hero-grid">
          <div>
            <h1 className="cv-hero-title">
              Close books with clarity.
              <br />
              Control every <span>exception.</span>
            </h1>
            <p className="cv-hero-lede">
              Financial close, reconciliation, and exception intelligence for accounting and bookkeeping firms. Surface discrepancies with linked evidence and keep authorised partner sign-off in command.
            </p>
            <div className="cv-hero-actions">
              <Link className="cv-btn cv-btn-primary" href="/contact">
                Request a Pilot
              </Link>
              <Link className="cv-btn cv-btn-secondary" href="/capabilities">
                Explore Capabilities
              </Link>
            </div>
            <p className="cv-hero-compat">
              <strong>Works alongside your existing accounting systems</strong> — reconciles ledgers, bank statements, invoices, and settlements without replacing your system of record.
            </p>
          </div>

          <HomeLedgerPreview />
        </div>
      </section>

      {/* SECTION 02 — INTERACTIVE DISCIPLINE EXPLORER */}
      <section className="cv-value-section">
        <div className="page-width">
          <Reveal>
            <div className="cv-discipline-head">
              <h2>Three close disciplines united in one accountable workflow.</h2>
              <p>
                Built for firms managing recurring reconciliations, open client queries, and multi-entity month-end deadlines.
              </p>
            </div>

            <HomeDisciplines />
          </Reveal>
        </div>
      </section>

      {/* SECTION 03 — LAYERED CONTROL & PROVENANCE ARCHITECTURE */}
      <section id="trust" className="cv-trust-section">
        <div className="page-width">
          <Reveal>
            <div className="cv-trust-top">
              <h2>Built for verifiable auditability and firm-managed control.</h2>
              <p>
                Automation prepares comparisons and advisory investigation context. Authorised human personnel retain control over every financial decision.
              </p>
            </div>

            <div className="cv-arch-strip" aria-label="Control and security layers">
              {controlLayers.map((layer) => (
                <div key={layer.tag} className="cv-arch-col">
                  <span className="cv-arch-tag-inline">{layer.tag}</span>
                  <h3>{layer.title}</h3>
                  <p>{layer.detail}</p>
                </div>
              ))}
            </div>

            <div className="cv-trust-strip-foot">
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

      {/* SECTION 04 — MINIMAL EDITORIAL PILOT CONVERSION */}
      <section className="cv-cta-section">
        <div className="page-width">
          <Reveal>
            <div className="cv-pilot-split">
              <div className="cv-pilot-copy">
                <h2>Evaluate ClientVault on a defined scope of your close workflow.</h2>
                <p>
                  Validate reconciliation accuracy and exception governance on selected client entities before committing to a multi-team rollout.
                </p>
                <div className="cv-pilot-actions">
                  <Link className="cv-btn cv-btn-primary" href="/contact">
                    Request a Pilot
                  </Link>
                  <Link className="cv-btn cv-btn-secondary" href="/pricing">
                    View Pricing &amp; Scope
                  </Link>
                </div>
              </div>

              <div className="cv-pilot-lines" aria-label="Pilot evaluation parameters">
                <div className="cv-pilot-line">
                  <strong>Local deployment</strong>
                  <span>
                    Supplied as a locally runnable application in your firm’s designated environment.
                  </span>
                </div>
                <div className="cv-pilot-line">
                  <strong>Defined scope</strong>
                  <span>
                    Agreed client portfolio, selected reconciliation sources, and evaluation period set upfront.
                  </span>
                </div>
                <div className="cv-pilot-line">
                  <strong>Tailored terms</strong>
                  <span>
                    Commercial terms confirmed around your firm’s workflow coverage and deployment requirements.
                  </span>
                </div>
              </div>
            </div>
          </Reveal>
        </div>
      </section>
    </div>
  );
}
