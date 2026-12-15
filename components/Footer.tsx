'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { ClientVaultSignature } from './ClientVaultLogo';

export default function Footer() {
  const pathname = usePathname();

  if (pathname?.startsWith('/dashboard') || pathname?.startsWith('/firm-access')) {
    return null;
  }

  return (
    <footer className="site-footer">
      {/* Subtle oversized architectural contour lines in background */}
      <svg
        className="footer-contour-art"
        viewBox="0 0 1440 620"
        fill="none"
        preserveAspectRatio="xMidYMid slice"
        aria-hidden="true"
      >
        <path
          d="M-120 420 C 220 140, 560 540, 960 220 C 1220 10, 1420 160, 1580 80"
          stroke="currentColor"
          strokeWidth="1.2"
        />
        <path
          d="M-80 510 C 310 210, 650 580, 1080 280 C 1310 120, 1450 220, 1580 170"
          stroke="currentColor"
          strokeWidth="1"
        />
        <circle cx="1140" cy="240" r="340" stroke="currentColor" strokeWidth="1" />
        <circle cx="1140" cy="240" r="460" stroke="currentColor" strokeWidth="0.85" />
      </svg>

      {/* Soft restrained bottom gradient illumination (peach, muted rose, lavender) */}
      <div className="footer-glow" aria-hidden="true" />

      <div className="page-width footer-inner">
        <div className="footer-columns">
          <div className="footer-col">
            <h3>Explore</h3>
            <Link href="/">About</Link>
            <Link href="/capabilities">Capabilities</Link>
            <Link href="/how-it-works">How It Works</Link>
            <Link href="/pricing">Pricing</Link>
          </div>

          <div className="footer-col">
            <h3>Connect</h3>
            <Link href="/contact">Request a pilot</Link>
            <Link href="/firm-access">Firm access</Link>
            <a href="mailto:hello@clientvault.example">Email ClientVault</a>
          </div>

          <div className="footer-col">
            <h3>Contact</h3>
            <Link href="/contact">Reach out</Link>
            <a href="mailto:hello@clientvault.example">hello@clientvault.example</a>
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
