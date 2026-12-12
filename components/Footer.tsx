'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';

export default function Footer() {
  const pathname = usePathname();

  if (pathname?.startsWith('/dashboard') || pathname?.startsWith('/firm-access')) {
    return null;
  }

  return (
    <footer className="site-footer">
      <div className="page-width">
        <div className="footer-columns">
          <div className="footer-col">
            <h3>Platform</h3>
            <Link href="/">Overview</Link>
            <Link href="/#features">Features</Link>
            <Link href="/how-it-works">How it works</Link>
            <Link href="/pricing">Pricing &amp; pilot</Link>
          </div>

          <div className="footer-col">
            <h3>Capabilities</h3>
            <Link href="/how-it-works#reconciliation">Account reconciliation</Link>
            <Link href="/how-it-works#exceptions">Exception intelligence</Link>
            <Link href="/how-it-works#close-readiness">Close readiness</Link>
            <Link href="/how-it-works#workflows">Approval workflows</Link>
          </div>

          <div className="footer-col">
            <h3>Governance</h3>
            <Link href="/#security">Security &amp; control</Link>
            <Link href="/#security">Deployment model</Link>
            <Link href="/firm-access">Firm access</Link>
          </div>

          <div className="footer-col">
            <h3>Company</h3>
            <Link href="/contact">Contact us</Link>
            <Link href="/contact">Request a discussion</Link>
            <a href="mailto:hello@clientvault.example">hello@clientvault.example</a>
            <span className="footer-location">India</span>
          </div>
        </div>

        <div className="footer-divider" />

        <div className="footer-bottom-grid">
          <div className="footer-brand-block">
            <Link className="wordmark footer-wordmark" href="/" aria-label="ClientVault home">
              <span className="wordmark-mark" aria-hidden="true">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
                  <rect x="2.5" y="2.5" width="19" height="19" rx="5.5" stroke="currentColor" strokeWidth="2" />
                  <path d="M8.5 12.2 11 14.7 15.8 9.6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </span>
              <span className="wordmark-text">ClientVault</span>
            </Link>
            <p className="footer-tagline">
              AI-powered financial close automation and exception intelligence for accounting and bookkeeping firms.
            </p>
          </div>

          <div className="footer-legal-copy">
            <p className="footer-copyright">
              &copy; {new Date().getFullYear()} ClientVault. All rights reserved.
            </p>
            <p className="footer-disclaimer">
              ClientVault supports financial close workflows and exception investigation. Financial adjustments, journal entries, and statutory approvals remain subject to authorised human review.
            </p>
          </div>

          <nav className="footer-legal-links" aria-label="Governance and legal navigation">
            <Link href="/#security">Security &amp; Governance</Link>
            <Link href="/pricing">Evaluation Scope</Link>
            <Link href="/contact">Privacy &amp; Legal Enquiries</Link>
          </nav>
        </div>
      </div>
    </footer>
  );
}
