'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { ClientVaultMark, ClientVaultSignature } from './ClientVaultLogo';

export default function Footer() {
  const pathname = usePathname();

  if (pathname?.startsWith('/dashboard') || pathname?.startsWith('/firm-access')) {
    return null;
  }

  return (
    <footer className="site-footer">
      <div className="footer-horizon-glow" aria-hidden="true" />

      <svg
        className="footer-contour-art"
        viewBox="0 0 1440 540"
        fill="none"
        preserveAspectRatio="xMidYMid slice"
        aria-hidden="true"
      >
        <path
          d="M-120 320 C 260 60, 620 420, 1020 140 C 1260 -20, 1440 120, 1580 50"
          stroke="currentColor"
          strokeWidth="1.2"
        />
        <circle cx="1160" cy="180" r="320" stroke="currentColor" strokeWidth="1" />
        <circle cx="1160" cy="180" r="440" stroke="currentColor" strokeWidth="0.85" />
      </svg>

      <div className="footer-card-shell">
        <div className="footer-top-grid">
          <div className="footer-brand-col">
            <Link href="/" aria-label="ClientVault home">
              <ClientVaultMark tone="light" size={34} />
            </Link>
            <p className="footer-brand-note">
              Financial close, cross-system reconciliation, and exception intelligence for accounting firms.
            </p>
          </div>

          <div className="footer-columns">
            <div className="footer-col">
              <h3>Platform</h3>
              <Link href="/capabilities#reconciliation">Reconciliation</Link>
              <Link href="/capabilities#exceptions">Exception Intelligence</Link>
              <Link href="/capabilities#close-readiness">Close Governance</Link>
              <Link href="/firm-access?mode=demo">Interactive Demo</Link>
            </div>

            <div className="footer-col">
              <h3>Workflow</h3>
              <Link href="/how-it-works">How It Works</Link>
              <Link href="/how-it-works#intake">Source Intake</Link>
              <Link href="/how-it-works#reconciliation-investigation">Comparison &amp; Lineage</Link>
              <Link href="/how-it-works#close-approval">Authorised Sign-off</Link>
            </div>

            <div className="footer-col">
              <h3>Resources</h3>
              <Link href="/">Overview</Link>
              <Link href="/capabilities">Capabilities</Link>
              <Link href="/pricing">Pricing &amp; Scope</Link>
              <Link href="/contact#contact-faqs-heading">FAQs</Link>
            </div>

            <div className="footer-col">
              <h3>Connect</h3>
              <Link href="/contact">Request a Pilot</Link>
              <Link href="/firm-access">Firm Access</Link>
              <Link href="/#trust">Security Architecture</Link>
              <a href="mailto:hello@clientvault.example">hello@clientvault.example</a>
            </div>
          </div>
        </div>

        <div className="footer-wordmark-stage">
          <Link href="/" className="footer-wordmark-link" aria-label="ClientVault home">
            <ClientVaultSignature />
          </Link>
        </div>

        <div className="footer-legal-strip">
          <nav className="footer-legal-links" aria-label="Legal and governance links">
            <Link href="/contact">Privacy &amp; Legal Enquiries</Link>
            <Link href="/#trust">Security &amp; Governance</Link>
            <Link href="/pricing">Evaluation Scope</Link>
          </nav>

          <p className="footer-copyright">
            &copy; {new Date().getFullYear()} ClientVault. All rights reserved.
          </p>
        </div>
      </div>
    </footer>
  );
}
