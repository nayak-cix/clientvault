'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';

const navLinks = [
  { href: '/#features', label: 'Features' },
  { href: '/how-it-works', label: 'How it works' },
  { href: '/pricing', label: 'Pricing' },
  { href: '/contact', label: 'Contact' },
];

export default function Header() {
  const pathname = usePathname();
  const [hidden, setHidden] = useState(false);
  const [scrolled, setScrolled] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const lastScrollY = useRef(0);
  const ticking = useRef(false);
  const mobileOpenRef = useRef(false);

  const isInternalRoute =
    pathname?.startsWith('/dashboard') || pathname?.startsWith('/firm-access');

  useEffect(() => {
    mobileOpenRef.current = mobileOpen;
    if (mobileOpen) {
      setHidden(false);
    }
  }, [mobileOpen]);

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (isInternalRoute) return;

    lastScrollY.current = Math.max(0, window.scrollY);
    setScrolled(lastScrollY.current > 12);

    const updateOnScroll = () => {
      const currentY = Math.max(0, window.scrollY);
      const delta = currentY - lastScrollY.current;

      setScrolled(currentY > 12);

      if (mobileOpenRef.current || currentY <= 48) {
        setHidden(false);
      } else if (currentY > 96 && delta > 8) {
        setHidden(true);
      } else if (delta < -6) {
        setHidden(false);
      }

      lastScrollY.current = currentY;
      ticking.current = false;
    };

    const onScroll = () => {
      if (!ticking.current) {
        ticking.current = true;
        window.requestAnimationFrame(updateOnScroll);
      }
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMobileOpen(false);
      }
    };

    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('keydown', onKeyDown);

    return () => {
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [isInternalRoute]);

  if (isInternalRoute) {
    return null;
  }

  return (
    <header
      className={`site-header${hidden ? ' is-hidden' : ''}${scrolled ? ' is-scrolled' : ''}`}
      onFocusCapture={() => setHidden(false)}
    >
      <div className="page-width header-inner">
        <div className="header-left">
          <Link className="wordmark" href="/" aria-label="ClientVault home">
            <span className="wordmark-mark" aria-hidden="true">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
                <rect x="2.5" y="2.5" width="19" height="19" rx="5.5" stroke="currentColor" strokeWidth="2" />
                <path d="M8.5 12.2 11 14.7 15.8 9.6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
            <span className="wordmark-text">ClientVault</span>
          </Link>

          <nav className="main-nav" aria-label="Main navigation">
            {navLinks.map((link) => {
              const active = pathname === link.href;

              return (
                <Link
                  key={link.href}
                  href={link.href}
                  className={active ? 'nav-link active' : 'nav-link'}
                >
                  {link.label}
                </Link>
              );
            })}
          </nav>
        </div>

        <div className="header-actions">
          <Link className="firm-access-link" href="/firm-access">
            Firm access
          </Link>
          <Link className="nav-cta" href="/contact">
            Request pilot
          </Link>
          <button
            type="button"
            className="mobile-menu-toggle"
            aria-expanded={mobileOpen}
            aria-controls="mobile-navigation"
            aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
            onClick={() => setMobileOpen((prev) => !prev)}
          >
            <span className={`hamburger-bars${mobileOpen ? ' is-open' : ''}`} aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
          </button>
        </div>
      </div>

      <div
        id="mobile-navigation"
        className={`mobile-drawer${mobileOpen ? ' is-open' : ''}`}
        hidden={!mobileOpen}
      >
        <nav className="page-width mobile-nav-list" aria-label="Mobile navigation">
          {navLinks.map((link) => {
            const active = pathname === link.href;

            return (
              <Link
                key={link.href}
                href={link.href}
                className={active ? 'mobile-nav-link active' : 'mobile-nav-link'}
                onClick={() => setMobileOpen(false)}
              >
                {link.label}
              </Link>
            );
          })}
          <div className="mobile-drawer-actions">
            <Link
              className="firm-access-link"
              href="/firm-access"
              onClick={() => setMobileOpen(false)}
            >
              Firm access
            </Link>
            <Link
              className="nav-cta"
              href="/contact"
              onClick={() => setMobileOpen(false)}
            >
              Request pilot
            </Link>
          </div>
        </nav>
      </div>
    </header>
  );
}
