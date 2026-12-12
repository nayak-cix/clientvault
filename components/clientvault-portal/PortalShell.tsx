'use client';

import { useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import styles from './portal.module.css';
import InvestigationPanel from './InvestigationPanel';
import {
  AuditEvent,
  ExceptionClassification,
  ExceptionItem,
  INITIAL_AUDIT_LOG,
  INITIAL_CLIENTS,
  INITIAL_EXCEPTIONS,
  INITIAL_RECONCILIATIONS,
  TEAM_MEMBERS,
  UserRole,
  WorkbenchView,
} from './WorkbenchData';

type IconName =
  | 'overview'
  | 'clients'
  | 'exceptions'
  | 'reconciliation'
  | 'close'
  | 'reports'
  | 'search'
  | 'chevron'
  | 'arrow'
  | 'clock'
  | 'check'
  | 'logout'
  | 'menu'
  | 'refresh';

function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  const common = {
    width: size,
    height: size,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.7,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    'aria-hidden': true as const,
  };
  const paths: Record<IconName, React.ReactNode> = {
    overview: (
      <>
        <rect x="3" y="3" width="8" height="8" rx="1" />
        <rect x="13" y="3" width="8" height="5" rx="1" />
        <rect x="13" y="10" width="8" height="11" rx="1" />
        <rect x="3" y="13" width="8" height="8" rx="1" />
      </>
    ),
    clients: (
      <>
        <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
        <circle cx="9" cy="7" r="4" />
        <path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75" />
      </>
    ),
    exceptions: (
      <>
        <path d="m12 3 10 18H2L12 3Z" />
        <path d="M12 9v5m0 3h.01" />
      </>
    ),
    reconciliation: (
      <>
        <path d="M4 7h15l-3-3m4 13H5l3 3" />
        <path d="M19 7v4M5 17v-4" />
      </>
    ),
    close: (
      <>
        <rect x="3" y="4" width="18" height="17" rx="2" />
        <path d="M16 2v4M8 2v4M3 10h18M8 15l2 2 5-5" />
      </>
    ),
    reports: (
      <>
        <path d="M4 19V5m0 14h17" />
        <path d="m7 15 4-4 3 2 6-7" />
      </>
    ),
    search: (
      <>
        <circle cx="10.8" cy="10.8" r="6.8" />
        <path d="m16 16 5 5" />
      </>
    ),
    chevron: <path d="m7 10 5 5 5-5" />,
    arrow: <path d="M5 12h14m-6-6 6 6-6 6" />,
    clock: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    check: <path d="m5 12 4 4L19 6" />,
    logout: (
      <>
        <path d="M10 17l5-5-5-5m5 5H3" />
        <path d="M12 3h7a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-7" />
      </>
    ),
    menu: <path d="M4 6h16M4 12h16M4 18h16" />,
    refresh: (
      <>
        <path d="M21 12a9 9 0 1 1-2.64-6.36" />
        <path d="M21 3v6h-6" />
      </>
    ),
  };
  return <svg {...common}>{paths[name]}</svg>;
}

interface NavItem {
  id: WorkbenchView;
  name: string;
  icon: IconName;
  href: string;
  count?: number;
}

export function FirmLogin() {
  const router = useRouter();
  const [showPassword, setShowPassword] = useState(false);
  const [remember, setRemember] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError('');
    setBusy(true);
    const data = new FormData(e.currentTarget);
    if (!data.get('firmId') || !data.get('email') || !data.get('password')) {
      setError('Complete all three fields to continue.');
      setBusy(false);
      return;
    }
    // Demo navigation only. Replace this block with your authenticated API session flow.
    window.setTimeout(() => router.push('/dashboard'), 250);
  }
  return (
    <main className={styles.loginPage}>
      <section className={styles.loginPanel} aria-labelledby="login-title">
        <a className={styles.wordmark} href="/" aria-label="ClientVault home">
          <span className={styles.brandMark}>
            <span />
            <span />
            <span />
          </span>
          <span>CLIENTVAULT</span>
        </a>
        <div className={styles.loginIntro}>
          <h1 id="login-title">Firm access</h1>
          <p>Sign in to your financial operations workspace.</p>
        </div>
        <form className={styles.loginForm} onSubmit={submit}>
          <label className={styles.fieldLabel} htmlFor="firmId">
            Firm identifier
          </label>
          <input
            className={styles.field}
            id="firmId"
            name="firmId"
            placeholder="Enter your firm ID"
            autoComplete="organization"
            required
          />
          <label className={styles.fieldLabel} htmlFor="email">
            Work email
          </label>
          <input
            className={styles.field}
            id="email"
            name="email"
            type="email"
            placeholder="name@firm.com"
            autoComplete="username"
            required
          />
          <label className={styles.fieldLabel} htmlFor="password">
            Password
          </label>
          <div className={styles.passwordWrap}>
            <input
              className={styles.field}
              id="password"
              name="password"
              type={showPassword ? 'text' : 'password'}
              placeholder="Enter your password"
              autoComplete="current-password"
              required
            />
            <button
              type="button"
              className={styles.showPassword}
              onClick={() => setShowPassword(!showPassword)}
            >
              {showPassword ? 'Hide' : 'Show'}
            </button>
          </div>
          <div className={styles.formMeta}>
            <label className={styles.remember}>
              <input
                type="checkbox"
                checked={remember}
                onChange={(e) => setRemember(e.target.checked)}
              />{' '}
              <span>Keep me signed in</span>
            </label>
            <a href="mailto:support@clientvault.example?subject=Password%20reset">
              Forgot password?
            </a>
          </div>
          {error && (
            <p className={styles.formError} role="alert">
              {error}
            </p>
          )}
          <button className={styles.primaryButton} type="submit" disabled={busy}>
            {busy ? 'Verifying access…' : 'Continue'}{' '}
            <Icon name="arrow" size={16} />
          </button>
        </form>
        <div className={styles.loginFoot}>
          <span>Protected firm workspace</span>
          <span className={styles.secureDot} /> <span>Secure access</span>
        </div>
        <p className={styles.legal}>
          Access is restricted to authorised firm personnel. By continuing, you
          agree to the applicable terms and privacy policy.
        </p>
      </section>
    </main>
  );
}

function mapViewParam(raw: string | null): WorkbenchView {
  switch (raw) {
    case 'clients':
      return 'clients';
    case 'exceptions':
      return 'exceptions';
    case 'reconciliation':
      return 'reconciliation';
    case 'close':
      return 'close';
    case 'reports':
    case 'audit':
      return 'audit';
    default:
      return 'overview';
  }
}

function formatInr(value: number): string {
  return `₹ ${value.toLocaleString('en-IN')}`;
}

export function Dashboard() {
  const router = useRouter();
  const [view, setView] = useState<WorkbenchView>('overview');
  const [mobileNav, setMobileNav] = useState(false);
  const [query, setQuery] = useState('');
  const [role, setRole] = useState<UserRole>('partner');
  const [isLoading, setIsLoading] = useState(false);
  const [bannerMessage, setBannerMessage] = useState<string | null>(null);

  const [exceptions, setExceptions] = useState<ExceptionItem[]>(INITIAL_EXCEPTIONS);
  const [auditLog, setAuditLog] = useState<AuditEvent[]>(INITIAL_AUDIT_LOG);
  const [selectedId, setSelectedId] = useState<string | null>('EX-2048');
  const [selectedBulkIds, setSelectedBulkIds] = useState<string[]>([]);

  // Workbench filters
  const [entityFilter, setEntityFilter] = useState('All');
  const [accountFilter, setAccountFilter] = useState('All');
  const [periodFilter, setPeriodFilter] = useState('All');
  const [materialityFilter, setMaterialityFilter] = useState('All');
  const [statusFilter, setStatusFilter] = useState('All');
  const [assigneeFilter, setAssigneeFilter] = useState('All');

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setView(mapViewParam(params.get('view')));
  }, []);

  function switchView(nextView: WorkbenchView, href: string) {
    setView(nextView);
    setMobileNav(false);
    setBannerMessage(null);
    router.push(href);
  }

  function refreshWorkbench() {
    setIsLoading(true);
    window.setTimeout(() => {
      setIsLoading(false);
      setBannerMessage('Workbench synced · Demo dataset (08 Dec 2026)');
    }, 280);
  }

  const uniqueAccounts = useMemo(
    () => Array.from(new Set(exceptions.map((e) => e.sourceAccount))),
    [exceptions]
  );
  const uniquePeriods = useMemo(
    () => Array.from(new Set(exceptions.map((e) => e.period))),
    [exceptions]
  );

  const filteredExceptions = useMemo(() => {
    const q = query.trim().toLowerCase();
    return exceptions.filter((item) => {
      if (entityFilter !== 'All' && item.client !== entityFilter) return false;
      if (accountFilter !== 'All' && item.sourceAccount !== accountFilter) return false;
      if (periodFilter !== 'All' && item.period !== periodFilter) return false;
      if (materialityFilter !== 'All' && item.materiality !== materialityFilter) return false;
      if (statusFilter !== 'All' && item.status !== statusFilter) return false;
      if (assigneeFilter !== 'All' && item.assignee !== assigneeFilter) return false;
      if (!q) return true;
      return `${item.id} ${item.client} ${item.issue} ${item.sourceAccount} ${item.transactionRef} ${item.assignee}`
        .toLowerCase()
        .includes(q);
    });
  }, [
    exceptions,
    entityFilter,
    accountFilter,
    periodFilter,
    materialityFilter,
    statusFilter,
    assigneeFilter,
    query,
  ]);

  const filteredClients = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return INITIAL_CLIENTS;
    return INITIAL_CLIENTS.filter((c) =>
      `${c.name} ${c.sector} ${c.status} ${c.closeBlocker}`
        .toLowerCase()
        .includes(q)
    );
  }, [query]);

  const filteredReconciliations = useMemo(() => {
    const q = query.trim().toLowerCase();
    return INITIAL_RECONCILIATIONS.filter((r) => {
      if (entityFilter !== 'All' && r.client !== entityFilter) return false;
      if (!q) return true;
      return `${r.client} ${r.account} ${r.sourcePair} ${r.matchStatus} ${r.evidenceRef}`
        .toLowerCase()
        .includes(q);
    });
  }, [entityFilter, query]);

  const filteredAudit = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return auditLog;
    return auditLog.filter((ev) =>
      `${ev.referenceId} ${ev.entity} ${ev.actor} ${ev.action} ${ev.detail}`
        .toLowerCase()
        .includes(q)
    );
  }, [auditLog, query]);

  const selectedException = useMemo(
    () => exceptions.find((item) => item.id === selectedId) ?? null,
    [exceptions, selectedId]
  );

  const unresolvedItems = exceptions.filter((e) => e.status !== 'Approved');
  const pendingApprovalItems = exceptions.filter((e) => e.status === 'Reviewed');
  const unresolvedExposure = unresolvedItems.reduce((sum, e) => sum + e.amountValue, 0);
  const blockerEntities = INITIAL_CLIENTS.filter(
    (c) => c.tone === 'danger' || c.tone === 'warning'
  );

  const navGroups: { label: string; items: NavItem[] }[] = [
    {
      label: 'Close Control',
      items: [
        { id: 'overview', name: 'Close Control', icon: 'overview', href: '/dashboard' },
        {
          id: 'exceptions',
          name: 'Exception Workbench',
          icon: 'exceptions',
          href: '/dashboard?view=exceptions',
          count: unresolvedItems.length,
        },
        {
          id: 'reconciliation',
          name: 'Reconciliation Control',
          icon: 'reconciliation',
          href: '/dashboard?view=reconciliation',
        },
      ],
    },
    {
      label: 'Governance & Entities',
      items: [
        {
          id: 'close',
          name: 'Review & Approval',
          icon: 'close',
          href: '/dashboard?view=close',
          count: pendingApprovalItems.length,
        },
        {
          id: 'audit',
          name: 'Audit & Control',
          icon: 'reports',
          href: '/dashboard?view=reports',
        },
        {
          id: 'clients',
          name: 'Client Entities',
          icon: 'clients',
          href: '/dashboard?view=clients',
        },
      ],
    },
  ];

  function appendAudit(entity: string, referenceId: string, action: string, detail: string) {
    const actor = role === 'partner' ? 'Arjun Nair' : 'Meera Krishnan';
    const roleLabel = role === 'partner' ? 'Partner / Approver' : 'Staff Preparer';
    const nextEvent: AuditEvent = {
      id: `AUD-${105 + auditLog.length}`,
      timestamp: '08 Dec 2026 · Just now',
      actor,
      role: roleLabel,
      entity,
      referenceId,
      action,
      detail,
    };
    setAuditLog((prev) => [nextEvent, ...prev]);
  }

  function handleAssign(id: string, assignee: string) {
    const target = exceptions.find((e) => e.id === id);
    if (!target) return;
    setExceptions((prev) =>
      prev.map((e) => (e.id === id ? { ...e, assignee } : e))
    );
    appendAudit(
      target.client,
      target.id,
      'Owner updated',
      `Assigned ${target.id} to ${assignee}.`
    );
  }

  function handleClassify(id: string, classification: ExceptionClassification) {
    const target = exceptions.find((e) => e.id === id);
    if (!target) return;
    setExceptions((prev) =>
      prev.map((e) => (e.id === id ? { ...e, classification } : e))
    );
    appendAudit(
      target.client,
      target.id,
      'Classification updated',
      `Classified as ${
        classification === 'confirmed_error'
          ? 'Confirmed accounting error'
          : 'System-detected anomaly'
      }.`
    );
  }

  function handleExceptionAction(
    id: string,
    actionType: 'request_evidence' | 'mark_reviewed' | 'approve' | 'escalate',
    note: string
  ): string | null {
    const target = exceptions.find((e) => e.id === id);
    if (!target) return 'Exception record not found.';

    if (actionType === 'approve') {
      if (role !== 'partner') {
        return 'Approval denied: Partner / Approver permissions are required to approve items.';
      }
      if (target.status !== 'Reviewed' && target.status !== 'Escalated') {
        return 'Control check: Mark the item as Reviewed before final Partner approval.';
      }
      if (!note) {
        return 'Audit control: Enter an approval note before signing off.';
      }
    }

    if (actionType === 'escalate' && !note) {
      return 'Enter an escalation reason before escalating this item.';
    }

    const statusMap = {
      request_evidence: 'Evidence Requested',
      mark_reviewed: 'Reviewed',
      approve: 'Approved',
      escalate: 'Escalated',
    } as const;

    const actionLabelMap = {
      request_evidence: 'Evidence requested',
      mark_reviewed: 'Marked reviewed',
      approve: 'Approved',
      escalate: 'Escalated',
    } as const;

    const actorName = role === 'partner' ? 'Arjun Nair' : 'Meera Krishnan';
    const nextStatus = statusMap[actionType];
    const summaryNote =
      note || `${actionLabelMap[actionType]} by ${actorName}.`;

    setExceptions((prev) =>
      prev.map((e) =>
        e.id === id
          ? {
              ...e,
              status: nextStatus,
              lastReviewer: actorName,
              lastComment: summaryNote,
            }
          : e
      )
    );
    setSelectedBulkIds((prev) => prev.filter((item) => item !== id));
    appendAudit(target.client, target.id, actionLabelMap[actionType], summaryNote);
    return null;
  }

  function toggleBulkId(id: string) {
    setSelectedBulkIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  }

  function handleBulkMarkReviewed() {
    if (selectedBulkIds.length === 0) return;
    const eligible = exceptions.filter(
      (e) =>
        selectedBulkIds.includes(e.id) &&
        (e.status === 'Open' || e.status === 'Evidence Requested')
    );
    if (eligible.length === 0) {
      setBannerMessage(
        'Control check: Only Open or Evidence Requested items can be bulk-marked as Reviewed.'
      );
      return;
    }
    const actorName = role === 'partner' ? 'Arjun Nair' : 'Meera Krishnan';
    const eligibleIds = eligible.map((e) => e.id);
    setExceptions((prev) =>
      prev.map((e) =>
        eligibleIds.includes(e.id)
          ? {
              ...e,
              status: 'Reviewed',
              lastReviewer: actorName,
              lastComment: 'Bulk-marked reviewed after evidence check.',
            }
          : e
      )
    );
    eligible.forEach((item) =>
      appendAudit(
        item.client,
        item.id,
        'Bulk marked reviewed',
        `Transitioned ${item.id} to Reviewed; awaiting individual partner sign-off.`
      )
    );
    setSelectedBulkIds([]);
    setBannerMessage(
      `${eligible.length} item(s) marked Reviewed. Partner approval remains individual.`
    );
  }

  function resetFilters() {
    setEntityFilter('All');
    setAccountFilter('All');
    setPeriodFilter('All');
    setMaterialityFilter('All');
    setStatusFilter('All');
    setAssigneeFilter('All');
    setQuery('');
  }

  const currentViewTitle: Record<WorkbenchView, string> = {
    overview: 'Financial Close Control',
    exceptions: 'Exception Workbench',
    reconciliation: 'Reconciliation Control',
    close: 'Review & Approval',
    audit: 'Audit & Control',
    clients: 'Client Entities',
  };

  return (
    <div className={styles.appShell}>
      <aside className={`${styles.sidebar} ${mobileNav ? styles.sidebarOpen : ''}`}>
        <a className={styles.sideBrand} href="/">
          <span className={styles.brandMark}>
            <span />
            <span />
            <span />
          </span>
          <span>CLIENTVAULT</span>
        </a>

        <div className={styles.firmSwitcher}>
          <div className={styles.firmAvatar}>A</div>
          <div>
            <strong>Arbor &amp; Co.</strong>
            <small>Dec 2026 close · INR</small>
          </div>
          <Icon name="chevron" size={14} />
        </div>

        <nav className={styles.sideNav} aria-label="Workbench navigation">
          {navGroups.map((group) => (
            <div className={styles.navGroup} key={group.label}>
              <p>{group.label}</p>
              {group.items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`${styles.navItem} ${
                    view === item.id ? styles.navActive : ''
                  }`}
                  onClick={() => switchView(item.id, item.href)}
                >
                  <Icon name={item.icon} />
                  <span>{item.name}</span>
                  {typeof item.count === 'number' && <b>{item.count}</b>}
                </button>
              ))}
            </div>
          ))}
        </nav>

        <div className={styles.sidebarBottom}>
          <div className={styles.roleBox}>
            <span>ACTIVE ROLE (DEMO)</span>
            <select
              value={role}
              onChange={(e) => setRole(e.target.value as UserRole)}
              aria-label="Active permission role"
            >
              <option value="partner">Partner / Approver</option>
              <option value="preparer">Staff Preparer (Restricted)</option>
            </select>
          </div>
          <div className={styles.userProfile}>
            <div className={styles.userAvatar}>
              {role === 'partner' ? 'AN' : 'MK'}
            </div>
            <div>
              <strong>{role === 'partner' ? 'Arjun Nair' : 'Meera Krishnan'}</strong>
              <small>
                {role === 'partner' ? 'Partner · Approver' : 'Preparer · No sign-off'}
              </small>
            </div>
            <button
              type="button"
              aria-label="Sign out"
              onClick={() => router.push('/firm-access')}
            >
              <Icon name="logout" size={16} />
            </button>
          </div>
        </div>
      </aside>

      {mobileNav && (
        <button
          type="button"
          className={styles.scrim}
          aria-label="Close navigation"
          onClick={() => setMobileNav(false)}
        />
      )}

      <main className={styles.mainArea}>
        <header className={styles.topbar}>
          <button
            type="button"
            className={styles.mobileMenu}
            onClick={() => setMobileNav(!mobileNav)}
            aria-label="Toggle navigation"
          >
            <Icon name="menu" />
          </button>

          <div className={styles.breadcrumb}>
            Arbor &amp; Co. <span>/</span> <strong>{currentViewTitle[view]}</strong>
          </div>

          <div className={styles.topActions}>
            <label className={styles.globalSearch}>
              <Icon name="search" size={14} />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Filter by ref, client, GL…"
                aria-label="Search exceptions, clients, or references"
              />
            </label>
            <button
              type="button"
              className={styles.refreshButton}
              onClick={refreshWorkbench}
              aria-label="Refresh workbench data"
            >
              <Icon name="refresh" size={14} />
              <span>Sync</span>
            </button>
          </div>
        </header>

        <div className={styles.demoStrip}>
          <div>
            <strong>DEMO WORKBENCH</strong>
            <span>
              Illustrative accounting dataset · Period: Dec 2026 (as of 08 Dec 2026) · Currency: INR (₹) · Source: Arbor &amp; Co. sample ledgers
            </span>
          </div>
          {bannerMessage && (
            <span className={styles.statusToast} role="status">
              {bannerMessage}
            </span>
          )}
        </div>

        <div className={styles.workbenchWrap}>
          <div className={styles.workbenchMain}>
            {/* Compact Financial Close Control Strip */}
            <section
              className={styles.controlSummaryStrip}
              aria-label="Financial close control status"
            >
              <div className={styles.summaryCell}>
                <span>CLOSE PERIOD</span>
                <strong>Dec 2026</strong>
                <small>As of 08 Dec 2026 · Day 8</small>
              </div>
              <div className={styles.summaryCell}>
                <span>PORTFOLIO COMPLETION</span>
                <strong className={styles.tabular}>78%</strong>
                <small>Demo portfolio · 5 active entities</small>
              </div>
              <div className={styles.summaryCell}>
                <span>UNRESOLVED EXCEPTIONS</span>
                <strong className={styles.tabular}>{unresolvedItems.length}</strong>
                <small className={styles.tabular}>
                  {formatInr(unresolvedExposure)} total exposure
                </small>
              </div>
              <div className={styles.summaryCell}>
                <span>PENDING APPROVALS</span>
                <strong className={styles.tabular}>{pendingApprovalItems.length}</strong>
                <small>Reviewed · awaiting partner sign-off</small>
              </div>
              <div className={styles.summaryCell}>
                <span>CLOSE BLOCKERS</span>
                <strong className={styles.tabular}>{blockerEntities.length} entities</strong>
                <small>Northstar &amp; Aster require action</small>
              </div>
            </section>

            {isLoading ? (
              <div className={styles.loadingState} role="status">
                Refreshing reconciliation and exception queue…
              </div>
            ) : (
              <>
                {/* Exception Workbench (Overview + Exceptions view) */}
                {(view === 'overview' || view === 'exceptions') && (
                  <section className={styles.panelTable}>
                    <div className={styles.panelHeader}>
                      <div>
                        <h1>Exception Workbench</h1>
                        <p>
                          Prioritised discrepancies across client ledgers and bank feeds. Click any item to open the investigation workspace.
                        </p>
                      </div>
                      <div className={styles.headerControls}>
                        {selectedBulkIds.length > 0 && (
                          <button
                            type="button"
                            className={styles.bulkButton}
                            onClick={handleBulkMarkReviewed}
                          >
                            Mark {selectedBulkIds.length} Reviewed
                          </button>
                        )}
                        <span className={styles.controlHint}>
                          Bulk approve disabled by control policy
                        </span>
                      </div>
                    </div>

                    {/* Accounting Filters */}
                    <div className={styles.filterBar} aria-label="Workbench filters">
                      <select
                        value={entityFilter}
                        onChange={(e) => setEntityFilter(e.target.value)}
                        aria-label="Filter by entity"
                      >
                        <option value="All">All entities</option>
                        {INITIAL_CLIENTS.map((c) => (
                          <option key={c.id} value={c.name}>
                            {c.name}
                          </option>
                        ))}
                      </select>

                      <select
                        value={accountFilter}
                        onChange={(e) => setAccountFilter(e.target.value)}
                        aria-label="Filter by source account"
                      >
                        <option value="All">All accounts</option>
                        {uniqueAccounts.map((acc) => (
                          <option key={acc} value={acc}>
                            {acc}
                          </option>
                        ))}
                      </select>

                      <select
                        value={periodFilter}
                        onChange={(e) => setPeriodFilter(e.target.value)}
                        aria-label="Filter by period"
                      >
                        <option value="All">All periods</option>
                        {uniquePeriods.map((p) => (
                          <option key={p} value={p}>
                            {p}
                          </option>
                        ))}
                      </select>

                      <select
                        value={materialityFilter}
                        onChange={(e) => setMaterialityFilter(e.target.value)}
                        aria-label="Filter by materiality"
                      >
                        <option value="All">All materiality</option>
                        <option value="Material">Material</option>
                        <option value="Standard">Standard</option>
                      </select>

                      <select
                        value={statusFilter}
                        onChange={(e) => setStatusFilter(e.target.value)}
                        aria-label="Filter by status"
                      >
                        <option value="All">All statuses</option>
                        <option value="Open">Open</option>
                        <option value="Evidence Requested">Evidence Requested</option>
                        <option value="Reviewed">Reviewed</option>
                        <option value="Approved">Approved</option>
                        <option value="Escalated">Escalated</option>
                      </select>

                      <select
                        value={assigneeFilter}
                        onChange={(e) => setAssigneeFilter(e.target.value)}
                        aria-label="Filter by assignee"
                      >
                        <option value="All">All assignees</option>
                        {TEAM_MEMBERS.map((m) => (
                          <option key={m} value={m}>
                            {m}
                          </option>
                        ))}
                      </select>

                      <button
                        type="button"
                        className={styles.resetFilterBtn}
                        onClick={resetFilters}
                      >
                        Reset
                      </button>
                    </div>

                    <div className={styles.tableScroll}>
                      <table>
                        <thead>
                          <tr>
                            <th className={styles.checkCol}>
                              <span className={styles.srOnly}>Select</span>
                            </th>
                            <th>REF / TYPE</th>
                            <th>DISCREPANCY &amp; SOURCE ACCOUNT</th>
                            <th>IMPACT (INR)</th>
                            <th>AGE</th>
                            <th>OWNER</th>
                            <th>STATUS</th>
                            <th>ACTION</th>
                          </tr>
                        </thead>
                        <tbody>
                          {filteredExceptions.map((item) => {
                            const isSelected = selectedId === item.id;
                            const bulkEligible =
                              item.status === 'Open' ||
                              item.status === 'Evidence Requested';
                            return (
                              <tr
                                key={item.id}
                                className={isSelected ? styles.rowSelected : undefined}
                                onClick={() => setSelectedId(item.id)}
                              >
                                <td
                                  className={styles.checkCol}
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  <input
                                    type="checkbox"
                                    disabled={!bulkEligible}
                                    checked={selectedBulkIds.includes(item.id)}
                                    onChange={() => toggleBulkId(item.id)}
                                    aria-label={`Select ${item.id} for bulk review`}
                                  />
                                </td>
                                <td>
                                  <div className={styles.refCell}>
                                    <span className={styles.reference}>{item.id}</span>
                                    <span
                                      className={`${styles.microType} ${
                                        item.classification === 'confirmed_error'
                                          ? styles.microError
                                          : styles.microAnomaly
                                      }`}
                                    >
                                      {item.classification === 'confirmed_error'
                                        ? 'Confirmed error'
                                        : 'System anomaly'}
                                    </span>
                                  </div>
                                </td>
                                <td>
                                  <div className={styles.issueCell}>
                                    <strong>{item.issue}</strong>
                                    <small>
                                      {item.client} · {item.sourceAccount} ·{' '}
                                      {item.transactionRef}
                                    </small>
                                  </div>
                                </td>
                                <td className={`${styles.amountCell} ${styles.tabular}`}>
                                  {item.amountFormatted}
                                  <small>{item.period}</small>
                                </td>
                                <td className={styles.mutedCell}>{item.age}</td>
                                <td className={styles.mutedCell}>{item.assignee}</td>
                                <td>
                                  <span
                                    className={`${styles.status} ${
                                      styles[`status${item.status.replace(/\s+/g, '')}`]
                                    }`}
                                  >
                                    {item.status}
                                  </span>
                                </td>
                                <td onClick={(e) => e.stopPropagation()}>
                                  <button
                                    type="button"
                                    className={styles.investigateBtn}
                                    onClick={() => setSelectedId(item.id)}
                                  >
                                    Investigate
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>

                      {filteredExceptions.length === 0 && (
                        <div className={styles.emptyState}>
                          <p>No exceptions match the selected accounting filters.</p>
                          <button
                            type="button"
                            className={styles.resetFilterBtn}
                            onClick={resetFilters}
                          >
                            Clear all filters
                          </button>
                        </div>
                      )}
                    </div>
                  </section>
                )}

                {/* Reconciliation Control View (also shown as compact section on Overview) */}
                {(view === 'reconciliation' || view === 'overview') && (
                  <section className={styles.panelTable}>
                    <div className={styles.panelHeader}>
                      <div>
                        <h2>Reconciliation Control</h2>
                        <p>
                          Matched, unmatched, and partially matched ledger-to-source comparisons with variance context.
                        </p>
                      </div>
                      <span className={styles.resultCount}>
                        {filteredReconciliations.length} accounts shown
                      </span>
                    </div>

                    <div className={styles.tableScroll}>
                      <table>
                        <thead>
                          <tr>
                            <th>ENTITY &amp; ACCOUNT</th>
                            <th>SOURCE COMPARISON</th>
                            <th>MATCH STATUS</th>
                            <th>VARIANCE (INR)</th>
                            <th>RATIONALE / EVIDENCE</th>
                            <th />
                          </tr>
                        </thead>
                        <tbody>
                          {filteredReconciliations.map((row) => (
                            <tr key={row.id}>
                              <td>
                                <div className={styles.issueCell}>
                                  <strong>{row.account}</strong>
                                  <small>
                                    {row.client} · {row.period}
                                  </small>
                                </div>
                              </td>
                              <td>
                                <div className={styles.issueCell}>
                                  <strong>{row.sourcePair}</strong>
                                  <small>
                                    {row.externalAmount} vs. {row.ledgerAmount}
                                  </small>
                                </div>
                              </td>
                              <td>
                                <span
                                  className={`${styles.status} ${
                                    row.matchStatus === 'Matched'
                                      ? styles.good
                                      : row.matchStatus === 'Partially matched'
                                      ? styles.warning
                                      : styles.danger
                                  }`}
                                >
                                  {row.matchStatus}
                                </span>
                              </td>
                              <td className={`${styles.amountCell} ${styles.tabular}`}>
                                {row.variance}
                              </td>
                              <td className={styles.rationaleCell}>
                                <span>{row.rationale}</span>
                                <small>Ref: {row.evidenceRef}</small>
                              </td>
                              <td>
                                {row.linkedExceptionId ? (
                                  <button
                                    type="button"
                                    className={styles.investigateBtn}
                                    onClick={() =>
                                      setSelectedId(row.linkedExceptionId!)
                                    }
                                  >
                                    Drill down ({row.linkedExceptionId})
                                  </button>
                                ) : (
                                  <span className={styles.mutedCell}>Verified</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                )}

                {/* Review & Approval Queue */}
                {view === 'close' && (
                  <section className={styles.panelTable}>
                    <div className={styles.panelHeader}>
                      <div>
                        <h1>Review &amp; Approval Queue</h1>
                        <p>
                          Human sign-off gate for reviewed discrepancies. AI findings never auto-post adjustments.
                        </p>
                      </div>
                      <span className={styles.resultCount}>
                        Role: {role === 'partner' ? 'Partner / Approver' : 'Staff Preparer (Read-only)'}
                      </span>
                    </div>

                    {role !== 'partner' && (
                      <div className={styles.permissionNotice}>
                        <strong>Partner permission required for final sign-off:</strong> Switch active role to Partner / Approver in the sidebar to approve reviewed exceptions.
                      </div>
                    )}

                    <div className={styles.tableScroll}>
                      <table>
                        <thead>
                          <tr>
                            <th>REF</th>
                            <th>ENTITY &amp; ITEM</th>
                            <th>IMPACT (INR)</th>
                            <th>REVIEWER</th>
                            <th>LATEST COMMENT</th>
                            <th>DECISION STATUS</th>
                            <th />
                          </tr>
                        </thead>
                        <tbody>
                          {exceptions.map((item) => (
                            <tr key={item.id}>
                              <td className={styles.reference}>{item.id}</td>
                              <td>
                                <div className={styles.issueCell}>
                                  <strong>{item.issue}</strong>
                                  <small>
                                    {item.client} · {item.sourceAccount}
                                  </small>
                                </div>
                              </td>
                              <td className={`${styles.amountCell} ${styles.tabular}`}>
                                {item.amountFormatted}
                              </td>
                              <td className={styles.mutedCell}>
                                {item.lastReviewer ?? item.assignee}
                              </td>
                              <td className={styles.rationaleCell}>
                                <span>
                                  {item.lastComment ?? 'Awaiting initial reviewer note.'}
                                </span>
                              </td>
                              <td>
                                <span
                                  className={`${styles.status} ${
                                    styles[`status${item.status.replace(/\s+/g, '')}`]
                                  }`}
                                >
                                  {item.status}
                                </span>
                              </td>
                              <td>
                                <button
                                  type="button"
                                  className={styles.investigateBtn}
                                  onClick={() => setSelectedId(item.id)}
                                >
                                  Open review
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                )}

                {/* Audit & Control Trail */}
                {view === 'audit' && (
                  <section className={styles.panelTable}>
                    <div className={styles.panelHeader}>
                      <div>
                        <h1>Audit &amp; Control Log</h1>
                        <p>
                          Chronological activity history, evidence requests, assignments, and partner approvals (session-live demo log).
                        </p>
                      </div>
                      <span className={styles.resultCount}>
                        {filteredAudit.length} events recorded
                      </span>
                    </div>

                    <div className={styles.tableScroll}>
                      <table>
                        <thead>
                          <tr>
                            <th>TIMESTAMP</th>
                            <th>ACTOR &amp; ROLE</th>
                            <th>ENTITY</th>
                            <th>REF</th>
                            <th>ACTION</th>
                            <th>DETAIL</th>
                          </tr>
                        </thead>
                        <tbody>
                          {filteredAudit.map((ev) => (
                            <tr key={ev.id}>
                              <td className={styles.mutedCell}>{ev.timestamp}</td>
                              <td>
                                <div className={styles.issueCell}>
                                  <strong>{ev.actor}</strong>
                                  <small>{ev.role}</small>
                                </div>
                              </td>
                              <td className={styles.mutedCell}>{ev.entity}</td>
                              <td className={styles.reference}>{ev.referenceId}</td>
                              <td>
                                <span className={styles.auditActionPill}>
                                  {ev.action}
                                </span>
                              </td>
                              <td className={styles.rationaleCell}>
                                <span>{ev.detail}</span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                )}

                {/* Client Entities (Overview bottom summary + Clients view) */}
                {(view === 'clients' || view === 'overview') && (
                  <section className={styles.panelTable}>
                    <div className={styles.panelHeader}>
                      <div>
                        <h2>Client Entity Close Status</h2>
                        <p>
                          Period close readiness, open exceptions, and active close blockers across demo entities.
                        </p>
                      </div>
                      <span className={styles.resultCount}>
                        {filteredClients.length} entities
                      </span>
                    </div>

                    <div className={styles.tableScroll}>
                      <table>
                        <thead>
                          <tr>
                            <th>CLIENT ENTITY</th>
                            <th>CLOSE STATUS</th>
                            <th>RECONCILIATION</th>
                            <th>OPEN EXCEPTIONS</th>
                            <th>CLOSE PROGRESS</th>
                            <th>BLOCKER</th>
                            <th />
                          </tr>
                        </thead>
                        <tbody>
                          {filteredClients.map((client) => (
                            <tr key={client.id}>
                              <td>
                                <div className={styles.clientCell}>
                                  <span className={styles.clientAvatar}>
                                    {client.initials}
                                  </span>
                                  <span>
                                    <strong>{client.name}</strong>
                                    <small>{client.sector}</small>
                                  </span>
                                </div>
                              </td>
                              <td>
                                <span
                                  className={`${styles.status} ${styles[client.tone]}`}
                                >
                                  {client.status}
                                </span>
                              </td>
                              <td className={styles.mutedCell}>
                                {client.reconciliationState}
                              </td>
                              <td className={styles.tabular}>
                                <span
                                  className={
                                    client.openExceptions > 2
                                      ? styles.exceptionNumber
                                      : ''
                                  }
                                >
                                  {client.openExceptions}
                                </span>
                              </td>
                              <td>
                                <div className={styles.progressCell}>
                                  <div className={styles.progressTrack}>
                                    <span style={{ width: client.closeProgress }} />
                                  </div>
                                  <small className={styles.tabular}>
                                    {client.closeProgress}
                                  </small>
                                </div>
                              </td>
                              <td className={styles.mutedCell}>
                                {client.closeBlocker}
                              </td>
                              <td>
                                <button
                                  type="button"
                                  className={styles.investigateBtn}
                                  onClick={() => {
                                    setEntityFilter(client.name);
                                    switchView(
                                      'exceptions',
                                      '/dashboard?view=exceptions'
                                    );
                                  }}
                                >
                                  Filter queue
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                )}
              </>
            )}

            <footer className={styles.dashboardFooter}>
              <span>ClientVault · Financial close &amp; exception workbench</span>
              <span>
                Demo dataset · All figures illustrative · Authorised human sign-off required
              </span>
            </footer>
          </div>

          <InvestigationPanel
            item={selectedException}
            role={role}
            auditEvents={auditLog}
            onClose={() => setSelectedId(null)}
            onAssign={handleAssign}
            onClassify={handleClassify}
            onAction={handleExceptionAction}
          />
        </div>
      </main>
    </div>
  );
}
