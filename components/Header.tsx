'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import ClientVaultLogo from './ClientVaultLogo';

type MenuCategoryId = 'platform' | 'workflow' | 'company';

interface MenuItem {
  label: string;
  description: string;
  href: string;
}

interface MenuCategory {
  id: MenuCategoryId;
  label: string;
  summary: string;
  items: MenuItem[];
}

const menuCategories: MenuCategory[] = [
  {
    id: 'platform',
    label: 'Platform',
    summary: 'Connected workspaces for cross-system reconciliation and close control.',
    items: [
      {
        label: 'Cross-System Reconciliation',
        description: 'Match general ledgers, bank statements, AP bills & settlements.',
        href: '/capabilities#reconciliation',
      },
      {
        label: 'Exception Intelligence',
        description: 'Grouped discrepancies with linked invoices, remittances & root cause.',
        href: '/capabilities#exceptions',
      },
      {
        label: 'Close Readiness Governance',
        description: 'Dependency checks, reviewer routing & partner sign-off gates.',
        href: '/capabilities#close-readiness',
      },
      {
        label: 'Interactive Workbench',
        description: 'Explore the firm portal demonstration with illustrative records.',
        href: '/firm-access?mode=demo',
      },
    ],
  },
  {
    id: 'workflow',
    label: 'Workflow',
    summary: 'How source records move through intake, verification, and sign-off.',
    items: [
      {
        label: 'Four-Stage Close Workflow',
        description: 'Walk through intake, matching, exception grouping & partner sign-off.',
        href: '/how-it-works',
      },
      {
        label: 'All Capabilities',
        description: 'Inspect the complete interactive reconciliation & audit environment.',
        href: '/capabilities',
      },
      {
        label: 'Security & Control Layers',
        description: 'Source provenance, dual-actor duties, RLS isolation & immutable logs.',
        href: '/#trust',
      },
      {
        label: 'Request a Walkthrough',
        description: 'Arrange a technical session around your close calendar.',
        href: '/contact',
      },
    ],
  },
  {
    id: 'company',
    label: 'Company',
    summary: 'Commercial scope, pilot evaluation, and authorised firm access.',
    items: [
      {
        label: 'Platform Overview',
        description: 'ClientVault architecture, advisory AI boundaries, and firm control.',
        href: '/',
      },
      {
        label: 'Pricing & Scope',
        description: 'Pilot evaluation, firm-wide rollout, and deployment assessment.',
        href: '/pricing',
      },
      {
        label: 'Firm Access',
        description: 'Sign in to an authorised accounting firm close workspace.',
        href: '/firm-access',
      },
      {
        label: 'Contact & FAQs',
        description: 'Speak with the ClientVault team or review operational FAQs.',
        href: '/contact',
      },
    ],
  },
];

function CategoryIcon({ id }: { id: MenuCategoryId }) {
  if (id === 'platform') {
    return (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <rect x="3" y="3" width="8" height="8" rx="1.5" stroke="currentColor" strokeWidth="1.75" />
        <rect x="13" y="3" width="8" height="8" rx="1.5" stroke="currentColor" strokeWidth="1.75" />
        <rect x="3" y="13" width="8" height="8" rx="1.5" stroke="currentColor" strokeWidth="1.75" />
        <rect x="13" y="13" width="8" height="8" rx="1.5" stroke="currentColor" strokeWidth="1.75" />
      </svg>
    );
  }
  if (id === 'workflow') {
    return (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M4 6h16M4 12h10M4 18h14" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
      </svg>
    );
  }
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="8" r="4" stroke="currentColor" strokeWidth="1.75" />
      <path d="M5 20a7 7 0 0 1 14 0" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
    </svg>
  );
}

export default function Header() {
  const pathname = usePathname();
  const [hidden, setHidden] = useState(false);
  const [scrolled, setScrolled] = useState(false);
  const [activeMenu, setActiveMenu] = useState<MenuCategoryId | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [expandedGroups, setExpandedGroups] = useState<MenuCategoryId[]>(['platform']);

  const shellRef = useRef<HTMLDivElement | null>(null);
  const closeTimerRef = useRef<number | null>(null);
  const lastScrollY = useRef(0);
  const ticking = useRef(false);
  const overlayOpenRef = useRef(false);

  const isInternalRoute =
    pathname?.startsWith('/dashboard') || pathname?.startsWith('/firm-access');

  useEffect(() => {
    overlayOpenRef.current = mobileOpen || activeMenu !== null;
    if (mobileOpen || activeMenu !== null) {
      setHidden(false);
    }
  }, [mobileOpen, activeMenu]);

  useEffect(() => {
    setActiveMenu(null);
    setMobileOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!mobileOpen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [mobileOpen]);

  useEffect(() => {
    if (isInternalRoute) return;

    lastScrollY.current = Math.max(0, window.scrollY);
    setScrolled(lastScrollY.current > 12);

    const updateOnScroll = () => {
      const currentY = Math.max(0, window.scrollY);
      const delta = currentY - lastScrollY.current;

      setScrolled(currentY > 12);

      if (overlayOpenRef.current || currentY <= 48) {
        setHidden(false);
      } else if (currentY > 110 && delta > 8) {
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
        setActiveMenu(null);
        setMobileOpen(false);
      }
    };

    const onPointerDown = (event: MouseEvent) => {
      if (shellRef.current && !shellRef.current.contains(event.target as Node)) {
        setActiveMenu(null);
      }
    };

    const onResize = () => {
      if (window.innerWidth >= 1024) {
        setMobileOpen(false);
      } else {
        setActiveMenu(null);
      }
    };

    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('keydown', onKeyDown);
    document.addEventListener('mousedown', onPointerDown);
    window.addEventListener('resize', onResize);

    return () => {
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('resize', onResize);
    };
  }, [isInternalRoute]);

  useEffect(() => {
    return () => {
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current);
      }
    };
  }, []);

  if (isInternalRoute) {
    return null;
  }

  function clearCloseTimer() {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  }

  function scheduleClose() {
    clearCloseTimer();
    closeTimerRef.current = window.setTimeout(() => {
      setActiveMenu(null);
    }, 180);
  }

  function handleTriggerClick(id: MenuCategoryId) {
    clearCloseTimer();
    setActiveMenu((prev) => (prev === id ? null : id));
  }

  function handleTriggerEnter(id: MenuCategoryId) {
    if (typeof window !== 'undefined' && window.innerWidth < 1024) return;
    clearCloseTimer();
    setActiveMenu(id);
  }

  function toggleMobileGroup(id: MenuCategoryId) {
    setExpandedGroups((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  }

  const currentCategory =
    menuCategories.find((c) => c.id === activeMenu) ?? menuCategories[0];

  const isCategoryRouteActive = (id: MenuCategoryId) => {
    if (id === 'platform') return pathname === '/capabilities';
    if (id === 'workflow') return pathname === '/how-it-works';
    return pathname === '/contact';
  };

  return (
    <>
      <header
        className={`site-header${hidden ? ' is-hidden' : ''}${scrolled ? ' is-scrolled' : ''}`}
        onFocusCapture={() => setHidden(false)}
      >
        <div
          ref={shellRef}
          className="nav-shell"
          onMouseLeave={scheduleClose}
          onMouseEnter={clearCloseTimer}
        >
          <div className="nav-bar-group">
            <div className="nav-capsule-main">
              <Link
                className="wordmark"
                href="/"
                aria-label="ClientVault home"
                onClick={() => setActiveMenu(null)}
              >
                <ClientVaultLogo tone="light" size={28} />
              </Link>

              <nav className="main-nav" aria-label="Main navigation">
                {menuCategories.slice(0, 2).map((cat) => {
                  const isOpen = activeMenu === cat.id;
                  const isRouteActive = isCategoryRouteActive(cat.id);

                  return (
                    <button
                      key={cat.id}
                      type="button"
                      className={`nav-trigger${isOpen ? ' is-open' : ''}${
                        isRouteActive ? ' active' : ''
                      }`}
                      aria-expanded={isOpen}
                      aria-controls="desktop-mega-menu"
                      onClick={() => handleTriggerClick(cat.id)}
                      onMouseEnter={() => handleTriggerEnter(cat.id)}
                    >
                      <span>{cat.label}</span>
                      <svg
                        className={`nav-chevron${isOpen ? ' is-open' : ''}`}
                        width="13"
                        height="13"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="m6 9 6 6 6-6" />
                      </svg>
                    </button>
                  );
                })}

                <Link
                  href="/capabilities"
                  className={pathname === '/capabilities' ? 'nav-link active' : 'nav-link'}
                  onMouseEnter={clearCloseTimer}
                  onClick={() => setActiveMenu(null)}
                >
                  Capabilities
                </Link>

                <Link
                  href="/how-it-works"
                  className={pathname === '/how-it-works' ? 'nav-link active' : 'nav-link'}
                  onMouseEnter={clearCloseTimer}
                  onClick={() => setActiveMenu(null)}
                >
                  How It Works
                </Link>

                <Link
                  href="/pricing"
                  className={pathname === '/pricing' ? 'nav-link active' : 'nav-link'}
                  onMouseEnter={clearCloseTimer}
                  onClick={() => setActiveMenu(null)}
                >
                  Pricing
                </Link>

                <button
                  type="button"
                  className={`nav-trigger${activeMenu === 'company' ? ' is-open' : ''}${
                    isCategoryRouteActive('company') ? ' active' : ''
                  }`}
                  aria-expanded={activeMenu === 'company'}
                  aria-controls="desktop-mega-menu"
                  onClick={() => handleTriggerClick('company')}
                  onMouseEnter={() => handleTriggerEnter('company')}
                >
                  <span>Company</span>
                  <svg
                    className={`nav-chevron${activeMenu === 'company' ? ' is-open' : ''}`}
                    width="13"
                    height="13"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="m6 9 6 6 6-6" />
                  </svg>
                </button>
              </nav>

              <button
                type="button"
                className="mobile-menu-toggle"
                aria-expanded={mobileOpen}
                aria-controls="mobile-navigation-overlay"
                aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
                onClick={() => {
                  setActiveMenu(null);
                  setMobileOpen((prev) => !prev);
                }}
              >
                <span
                  className={`hamburger-bars${mobileOpen ? ' is-open' : ''}`}
                  aria-hidden="true"
                >
                  <span />
                  <span />
                  <span />
                </span>
              </button>
            </div>

            <div className="nav-capsule-bridge" aria-hidden="true" />

            <div className="nav-capsule-actions">
              <Link
                className="firm-access-link"
                href="/firm-access"
                onClick={() => setActiveMenu(null)}
              >
                Firm access
              </Link>
              <Link
                className="nav-cta"
                href="/contact"
                onClick={() => setActiveMenu(null)}
              >
                Request pilot
              </Link>
            </div>
          </div>

          {/* Desktop Floating Mega Menu */}
          {activeMenu !== null && (
            <div
              id="desktop-mega-menu"
              className="mega-menu"
              role="region"
              aria-label={`${currentCategory.label} navigation`}
            >
              <div className="mega-rail" role="tablist" aria-label="Menu sections">
                {menuCategories.map((cat) => {
                  const selected = cat.id === currentCategory.id;
                  return (
                    <button
                      key={cat.id}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      className={`mega-rail-btn${selected ? ' is-active' : ''}`}
                      onClick={() => setActiveMenu(cat.id)}
                      onMouseEnter={() => setActiveMenu(cat.id)}
                    >
                      <span className="mega-rail-icon">
                        <CategoryIcon id={cat.id} />
                      </span>
                      <span>{cat.label}</span>
                    </button>
                  );
                })}
              </div>

              <div className="mega-content" role="tabpanel">
                <div className="mega-content-head">
                  <strong>{currentCategory.label}</strong>
                  <span>{currentCategory.summary}</span>
                </div>

                <div className="mega-links-grid">
                  {currentCategory.items.map((item) => (
                    <Link
                      key={`${currentCategory.id}-${item.label}`}
                      href={item.href}
                      className="mega-item-link"
                      onClick={() => setActiveMenu(null)}
                    >
                      <strong>{item.label}</strong>
                      <span>{item.description}</span>
                    </Link>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </header>

      {/* Mobile & Tablet Full-Screen Rounded Navigation Overlay */}
      {mobileOpen && (
        <div
          id="mobile-navigation-overlay"
          className="mobile-overlay"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation"
        >
          <div className="mobile-sheet">
            <div className="mobile-sheet-header">
              <Link
                href="/"
                className="wordmark"
                aria-label="ClientVault home"
                onClick={() => setMobileOpen(false)}
              >
                <ClientVaultLogo tone="light" size={28} />
              </Link>

              <div className="mobile-sheet-controls">
                <Link
                  href="/contact"
                  className="nav-cta"
                  onClick={() => setMobileOpen(false)}
                >
                  Request pilot
                </Link>
                <button
                  type="button"
                  className="mobile-close-btn"
                  aria-label="Close navigation menu"
                  onClick={() => setMobileOpen(false)}
                >
                  <svg
                    width="18"
                    height="18"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    aria-hidden="true"
                  >
                    <path d="M18 6 6 18M6 6l12 12" />
                  </svg>
                </button>
              </div>
            </div>

            <nav className="mobile-sheet-body" aria-label="Mobile accordion navigation">
              {menuCategories.map((cat) => {
                const isExpanded = expandedGroups.includes(cat.id);
                const panelId = `mobile-acc-${cat.id}`;
                return (
                  <div key={cat.id} className="mobile-acc-group">
                    <button
                      type="button"
                      className="mobile-acc-trigger"
                      aria-expanded={isExpanded}
                      aria-controls={panelId}
                      onClick={() => toggleMobileGroup(cat.id)}
                    >
                      <span>{cat.label}</span>
                      <svg
                        className={`mobile-acc-chevron${isExpanded ? ' is-open' : ''}`}
                        width="18"
                        height="18"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.9"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="m6 9 6 6 6-6" />
                      </svg>
                    </button>

                    <div
                      id={panelId}
                      className="mobile-acc-panel"
                      hidden={!isExpanded}
                    >
                      {cat.items.map((item) => (
                        <Link
                          key={`${cat.id}-m-${item.label}`}
                          href={item.href}
                          className="mobile-acc-link"
                          onClick={() => setMobileOpen(false)}
                        >
                          <strong>{item.label}</strong>
                          <span>{item.description}</span>
                        </Link>
                      ))}
                    </div>
                  </div>
                );
              })}

              <div className="mobile-standalone-links">
                <Link
                  href="/pricing"
                  className="mobile-standalone-link"
                  onClick={() => setMobileOpen(false)}
                >
                  Pricing
                </Link>
                <Link
                  href="/contact"
                  className="mobile-standalone-link"
                  onClick={() => setMobileOpen(false)}
                >
                  Contact
                </Link>
                <Link
                  href="/firm-access"
                  className="mobile-standalone-link"
                  onClick={() => setMobileOpen(false)}
                >
                  Firm access
                </Link>
              </div>
            </nav>
          </div>
        </div>
      )}
    </>
  );
}
