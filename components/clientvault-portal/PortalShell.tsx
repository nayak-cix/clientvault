'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import styles from './portal.module.css';
import ClientVaultLogo from '@/components/ClientVaultLogo';
import FirmAccessView from './FirmAccessView';
import InvestigationPanel from './InvestigationPanel';
import FxAccountingPanel from './FxAccountingPanel';
import AiApprovalsPanel from './ai/AiApprovalsPanel';
import AiEvaluationPanel from './ai/AiEvaluationPanel';
import AiKnowledgePanel from './ai/AiKnowledgePanel';
import AiObservabilityPanel from './ai/AiObservabilityPanel';
import AiToolsPanel from './ai/AiToolsPanel';
import AiWorkflowsPanel from './ai/AiWorkflowsPanel';
import { WorkflowType } from '@/lib/ai-api';
import {
  AuditEvent,
  ClientEntity,
  ExceptionClassification,
  ExceptionItem,
  ExceptionStatus,
  INITIAL_AUDIT_LOG,
  INITIAL_CLIENTS,
  INITIAL_EXCEPTIONS,
  INITIAL_RECONCILIATIONS,
  ReconciliationRow,
  Severity,
  TEAM_MEMBERS,
  UserRole,
  WorkbenchView,
} from './WorkbenchData';
import {
  ApiClientRecord,
  ApiError,
  ApiExceptionRecord,
  ApiExceptionStatus,
  ApiFirmCurrencySettings,
  ApiPeriodRecord,
  ApiReconciliationRunRecord,
  BackendUnavailableError,
  CurrentUserResponse,
  MembershipItemResponse,
  addExceptionNote,
  fetchClients,
  fetchCurrentUser,
  fetchExceptionActivity,
  fetchExceptions,
  fetchFirmSettings,
  fetchMemberships,
  fetchPeriods,
  fetchReconciliationRuns,
  logoutSession,
  selectFirmContext,
  transitionExceptionStatus,
  updateExceptionMetadata,
} from '@/lib/api';
import { formatCurrencyAmount, groupExposureByCurrency } from '@/lib/currency';

export function FirmLogin() {
  return <FirmAccessView />;
}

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

function mapViewParam(raw: string | null): WorkbenchView {
  switch (raw) {
    case 'clients':
      return 'clients';
    case 'fx':
      return 'fx';
    case 'exceptions':
      return 'exceptions';
    case 'reconciliation':
      return 'reconciliation';
    case 'close':
      return 'close';
    case 'reports':
    case 'audit':
      return 'audit';
    case 'ai-knowledge':
      return 'ai-knowledge';
    case 'ai-tools':
      return 'ai-tools';
    case 'ai-workflows':
      return 'ai-workflows';
    case 'ai-approvals':
      return 'ai-approvals';
    case 'ai-evaluation':
      return 'ai-evaluation';
    case 'ai-observability':
      return 'ai-observability';
    default:
      return 'overview';
  }
}

function formatAmount(value: number, currency?: string | null): string {
  return formatCurrencyAmount(value, currency);
}

function initialsOf(name: string): string {
  const parts = name.trim().split(/\s+/);
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0] ?? ''}${parts[1][0] ?? ''}`.toUpperCase();
}

function mapApiStatus(status: ApiExceptionStatus): ExceptionStatus {
  switch (status) {
    case 'evidence_requested':
      return 'Evidence Requested';
    case 'reviewed':
      return 'Reviewed';
    case 'approved':
    case 'resolved':
      return 'Approved';
    case 'escalated':
      return 'Escalated';
    default:
      return 'Open';
  }
}

function mapApiSeverity(severity: ApiExceptionRecord['severity']): Severity {
  if (severity === 'critical' || severity === 'high') return 'High';
  if (severity === 'medium') return 'Medium';
  return 'Low';
}

function formatAgeFromIso(iso: string): string {
  const ms = Date.now() - new Date(iso).getTime();
  const days = Math.max(0, Math.floor(ms / 86_400_000));
  if (days === 0) return 'Today';
  return `${days} day${days === 1 ? '' : 's'}`;
}

function isApproverRole(roleCode: string | null | undefined): boolean {
  if (!roleCode) return false;
  const norm = roleCode.toLowerCase();
  return norm.includes('partner') || norm.includes('admin') || norm.includes('approver') || norm.includes('owner');
}

interface LiveExceptionMeta {
  uuid: string;
  version: number;
}

export function Dashboard() {
  const router = useRouter();
  const [view, setView] = useState<WorkbenchView>('overview');
  const [mobileNav, setMobileNav] = useState(false);
  const [query, setQuery] = useState('');
  const [demoRole, setDemoRole] = useState<UserRole>('partner');
  const [isLoading, setIsLoading] = useState(true);
  const [actionBusy, setActionBusy] = useState(false);
  const [bannerMessage, setBannerMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Mode: 'live' when authenticated against backend /api/v1, 'demo' for illustrative workbench
  const [mode, setMode] = useState<'live' | 'demo'>('demo');
  const [currentUser, setCurrentUser] = useState<CurrentUserResponse | null>(null);
  const [memberships, setMemberships] = useState<MembershipItemResponse[]>([]);
  const [firmSettings, setFirmSettings] = useState<ApiFirmCurrencySettings | null>(null);

  const [clients, setClients] = useState<ClientEntity[]>(INITIAL_CLIENTS);
  const [livePeriods, setLivePeriods] = useState<ApiPeriodRecord[]>([]);
  const [exceptions, setExceptions] = useState<ExceptionItem[]>(INITIAL_EXCEPTIONS);
  const [reconciliations, setReconciliations] = useState<ReconciliationRow[]>(INITIAL_RECONCILIATIONS);
  const [auditLog, setAuditLog] = useState<AuditEvent[]>(INITIAL_AUDIT_LOG);
  const [liveMetaByRef, setLiveMetaByRef] = useState<Record<string, LiveExceptionMeta>>({});

  // Cross-module AI navigation state
  const [prefillRagQuery, setPrefillRagQuery] = useState<string>('');
  const [prefillWorkflowType, setPrefillWorkflowType] = useState<WorkflowType | undefined>(undefined);
  const [prefillWorkflowClientId, setPrefillWorkflowClientId] = useState<string | undefined>(undefined);
  const [prefillWorkflowExceptionUuid, setPrefillWorkflowExceptionUuid] = useState<string | undefined>(undefined);
  const [prefillTraceWorkflowId, setPrefillTraceWorkflowId] = useState<string>('');

  const [selectedId, setSelectedId] = useState<string | null>('EX-2048');
  const [selectedBulkIds, setSelectedBulkIds] = useState<string[]>([]);

  // Workbench filters
  const [entityFilter, setEntityFilter] = useState('All');
  const [accountFilter, setAccountFilter] = useState('All');
  const [periodFilter, setPeriodFilter] = useState('All');
  const [materialityFilter, setMaterialityFilter] = useState('All');
  const [statusFilter, setStatusFilter] = useState('All');
  const [assigneeFilter, setAssigneeFilter] = useState('All');

  const loadLiveWorkbench = useCallback(async () => {
    setIsLoading(true);
    setErrorMessage(null);
    try {
      const [user, firmMemberships, apiClients, apiPeriods, apiExceptions, apiRuns, apiFirmSettings] =
        await Promise.all([
          fetchCurrentUser(),
          fetchMemberships().catch(() => [] as MembershipItemResponse[]),
          fetchClients(),
          fetchPeriods(),
          fetchExceptions(),
          fetchReconciliationRuns(),
          fetchFirmSettings().catch(() => null),
        ]);
      setFirmSettings(apiFirmSettings);

      const clientMap = new Map<string, ApiClientRecord>(apiClients.map((c) => [c.id, c]));
      const periodMap = new Map<string, ApiPeriodRecord>(apiPeriods.map((p) => [p.id, p]));

      const mappedClients: ClientEntity[] = apiClients.map((c) => {
        const clientEx = apiExceptions.filter((e) => e.client_id === c.id && e.status !== 'approved' && e.status !== 'resolved');
        const clientPeriods = apiPeriods.filter((p) => p.client_id === c.id);
        const latestPeriod = clientPeriods[0];
        const progressNum = latestPeriod ? Number(latestPeriod.close_progress_pct) : 0;
        const statusLabel: ClientEntity['status'] =
          clientEx.some((e) => e.severity === 'critical' || e.severity === 'high')
            ? 'At risk'
            : clientEx.length > 0
            ? 'Needs attention'
            : latestPeriod?.close_status === 'closed'
            ? 'On track'
            : 'In progress';
        const tone: ClientEntity['tone'] =
          statusLabel === 'At risk'
            ? 'danger'
            : statusLabel === 'Needs attention'
            ? 'warning'
            : statusLabel === 'On track'
            ? 'good'
            : 'neutral';

        return {
          id: c.id,
          name: c.legal_name,
          initials: initialsOf(c.legal_name),
          sector: c.sector || c.client_code,
          status: statusLabel,
          tone,
          openExceptions: clientEx.length,
          closeProgress: `${Math.round(progressNum)}%`,
          reconciliationState:
            clientEx.length > 0 ? `${clientEx.length} open item(s)` : 'No open exceptions',
          closeBlocker: clientEx[0]?.title || 'None',
          lastActivity: new Date(c.updated_at).toLocaleDateString('en-GB', {
            day: '2-digit',
            month: 'short',
            year: 'numeric',
          }),
        };
      });

      const metaRecord: Record<string, LiveExceptionMeta> = {};
      const mappedExceptions: ExceptionItem[] = apiExceptions.map((ex) => {
        const client = clientMap.get(ex.client_id);
        const period = periodMap.get(ex.period_id);
        const impactNum = Number(ex.impact_amount) || 0;
        metaRecord[ex.exception_ref] = { uuid: ex.id, version: ex.version };

        return {
          id: ex.exception_ref,
          clientId: ex.client_id,
          client: client?.legal_name || 'Firm Client',
          issue: ex.title,
          detail: ex.flagged_reason,
          sourceAccount: ex.financial_account_id ? `Account ${ex.financial_account_id.slice(0, 8)}` : 'General ledger',
          transactionRef: ex.transaction_id ? `TX-${ex.transaction_id.slice(0, 8)}` : ex.exception_ref,
          period: period?.period_name || 'Active period',
          currency: ex.currency,
          amountValue: impactNum,
          amountFormatted: formatAmount(impactNum, ex.currency),
          materiality: ex.materiality === 'material' ? 'Material' : 'Standard',
          priority: mapApiSeverity(ex.severity),
          age: formatAgeFromIso(ex.ageing_started_at),
          assignee: ex.assignee_membership_id ? `Member ${ex.assignee_membership_id.slice(0, 6)}` : 'Unassigned',
          classification: ex.classification === 'confirmed_error' ? 'confirmed_error' : 'system_anomaly',
          status: mapApiStatus(ex.status),
          flaggedReason: ex.flagged_reason,
          requiredAction: ex.required_action,
          sourceSummary: {
            externalLabel: 'Source record comparison',
            externalValue: ex.flagged_reason,
            ledgerLabel: 'Required investigation step',
            ledgerValue: ex.required_action,
            evidenceRefs: ex.reconciliation_match_id ? [`Match ${ex.reconciliation_match_id.slice(0, 8)}`] : [],
          },
          aiFinding: {
            summary: ex.flagged_reason,
            rationale: ex.required_action,
            confidence: 'Medium',
            confidenceNote: 'Derived from firm exception workflow record. Run AI document analysis for detailed extraction.',
          },
        };
      });

      const mappedRuns: ReconciliationRow[] = apiRuns.map((run) => {
        const client = clientMap.get(run.client_id);
        const period = periodMap.get(run.period_id);
        const varianceNum = Number(run.net_variance_amount) || 0;
        return {
          id: run.id.slice(0, 8).toUpperCase(),
          client: client?.legal_name || 'Firm Client',
          account: `Account ${run.financial_account_id.slice(0, 8)}`,
          period: period?.period_name || 'Active period',
          sourcePair: 'Source vs. General ledger',
          ledgerAmount: formatAmount(Number(run.total_ledger_amount) || 0, run.currency),
          externalAmount: formatAmount(Number(run.total_source_amount) || 0, run.currency),
          variance: formatAmount(varianceNum, run.currency),
          matchStatus:
            run.run_status === 'completed' && varianceNum === 0
              ? 'Matched'
              : run.run_status === 'failed'
              ? 'Unmatched'
              : 'Partially matched',
          rationale: `Run status: ${run.run_status}`,
          evidenceRef: run.idempotency_key,
        };
      });

      setMode('live');
      setCurrentUser(user);
      setMemberships(firmMemberships);
      setClients(mappedClients);
      setLivePeriods(apiPeriods);
      setExceptions(mappedExceptions);
      setReconciliations(mappedRuns);
      setLiveMetaByRef(metaRecord);
      setAuditLog([]);
      setSelectedId(mappedExceptions[0]?.id ?? null);
      setBannerMessage('Live firm workspace synced');
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        router.replace('/firm-access');
        return;
      }
      if (err instanceof BackendUnavailableError) {
        setMode('demo');
        setClients(INITIAL_CLIENTS);
        setExceptions(INITIAL_EXCEPTIONS);
        setReconciliations(INITIAL_RECONCILIATIONS);
        setAuditLog(INITIAL_AUDIT_LOG);
        setSelectedId('EX-2048');
        setBannerMessage('Standalone preview · Loaded illustrative demonstration dataset');
      } else {
        setErrorMessage(err instanceof Error ? err.message : 'Unable to load workspace data.');
      }
    } finally {
      setIsLoading(false);
    }
  }, [router]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setView(mapViewParam(params.get('view')));

    if (params.get('mode') === 'demo') {
      setMode('demo');
      setClients(INITIAL_CLIENTS);
      setExceptions(INITIAL_EXCEPTIONS);
      setReconciliations(INITIAL_RECONCILIATIONS);
      setAuditLog(INITIAL_AUDIT_LOG);
      setSelectedId('EX-2048');
      setIsLoading(false);
      return;
    }

    loadLiveWorkbench();
  }, [loadLiveWorkbench]);

  useEffect(() => {
    if (mode !== 'live' || !selectedId) return;
    const meta = liveMetaByRef[selectedId];
    if (!meta) return;

    let cancelled = false;
    fetchExceptionActivity(meta.uuid)
      .then((activity) => {
        if (cancelled) return;
        const mapped: AuditEvent[] = activity.items.map((item, idx) => ({
          id: `${selectedId}-${idx}`,
          timestamp: new Date(item.occurred_at).toLocaleString('en-GB', {
            day: '2-digit',
            month: 'short',
            hour: '2-digit',
            minute: '2-digit',
          }),
          actor: item.actor_membership_id ? `Member ${item.actor_membership_id.slice(0, 6)}` : 'System',
          role: item.activity_type,
          entity: exceptions.find((e) => e.id === selectedId)?.client || 'Firm Client',
          referenceId: selectedId,
          action: item.activity_type,
          detail: item.summary,
        }));
        setAuditLog((prev) => [
          ...mapped,
          ...prev.filter((ev) => ev.referenceId !== selectedId),
        ]);
      })
      .catch(() => {
        // Activity read errors are non-fatal in summary drawer
      });

    return () => {
      cancelled = true;
    };
  }, [mode, selectedId, liveMetaByRef, exceptions]);

  const effectiveRole: UserRole =
    mode === 'live'
      ? isApproverRole(currentUser?.active_role_code)
        ? 'partner'
        : 'preparer'
      : demoRole;

  function switchView(nextView: WorkbenchView, href: string) {
    setView(nextView);
    setMobileNav(false);
    setBannerMessage(null);
    const suffix = mode === 'demo' ? (href.includes('?') ? '&mode=demo' : '?mode=demo') : '';
    router.push(`${href}${suffix}`);
  }

  function refreshWorkbench() {
    if (mode === 'live') {
      loadLiveWorkbench();
      return;
    }
    setIsLoading(true);
    window.setTimeout(() => {
      setIsLoading(false);
      setBannerMessage('Workbench synced · Demonstration dataset (08 Dec 2026)');
    }, 240);
  }

  async function handleFirmSwitch(firmId: string) {
    if (mode !== 'live') return;
    try {
      await selectFirmContext(firmId);
      await loadLiveWorkbench();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Unable to switch firm context.');
    }
  }

  async function handleSignOut() {
    if (mode === 'live') {
      try {
        await logoutSession();
      } catch {
        // Navigate to firm-access regardless
      }
    }
    router.push('/firm-access');
  }

  const uniqueAccounts = useMemo(
    () => Array.from(new Set(exceptions.map((e) => e.sourceAccount))),
    [exceptions]
  );
  const uniquePeriods = useMemo(
    () => Array.from(new Set(exceptions.map((e) => e.period))),
    [exceptions]
  );
  const uniqueAssignees = useMemo(
    () =>
      mode === 'demo'
        ? TEAM_MEMBERS
        : Array.from(new Set(exceptions.map((e) => e.assignee))),
    [mode, exceptions]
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
    if (!q) return clients;
    return clients.filter((c) =>
      `${c.name} ${c.sector} ${c.status} ${c.closeBlocker}`
        .toLowerCase()
        .includes(q)
    );
  }, [clients, query]);

  const filteredReconciliations = useMemo(() => {
    const q = query.trim().toLowerCase();
    return reconciliations.filter((r) => {
      if (entityFilter !== 'All' && r.client !== entityFilter) return false;
      if (!q) return true;
      return `${r.client} ${r.account} ${r.sourcePair} ${r.matchStatus} ${r.evidenceRef}`
        .toLowerCase()
        .includes(q);
    });
  }, [reconciliations, entityFilter, query]);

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
  const unresolvedExposureByCurrency = useMemo(
    () => groupExposureByCurrency(unresolvedItems),
    [unresolvedItems]
  );
  const blockerEntities = clients.filter(
    (c) => c.tone === 'danger' || c.tone === 'warning'
  );
  const averageCompletion = useMemo(() => {
    if (clients.length === 0) return '0%';
    const avg =
      clients.reduce((sum, c) => sum + (parseInt(c.closeProgress, 10) || 0), 0) /
      clients.length;
    return `${Math.round(avg)}%`;
  }, [clients]);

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
        {
          id: 'fx',
          name: 'FX & Journals',
          icon: 'reconciliation',
          href: '/dashboard?view=fx',
        },
      ],
    },
    {
      label: 'AI Intelligence',
      items: [
        {
          id: 'ai-knowledge',
          name: 'Knowledge & RAG',
          icon: 'search',
          href: '/dashboard?view=ai-knowledge',
        },
        {
          id: 'ai-workflows',
          name: 'Agent Workflows',
          icon: 'refresh',
          href: '/dashboard?view=ai-workflows',
        },
        {
          id: 'ai-tools',
          name: 'Governed Tools',
          icon: 'reconciliation',
          href: '/dashboard?view=ai-tools',
        },
      ],
    },
    {
      label: 'AI Governance & Eval',
      items: [
        {
          id: 'ai-approvals',
          name: 'HITL Approvals',
          icon: 'check',
          href: '/dashboard?view=ai-approvals',
        },
        {
          id: 'ai-evaluation',
          name: 'LLM Evaluation',
          icon: 'reports',
          href: '/dashboard?view=ai-evaluation',
        },
        {
          id: 'ai-observability',
          name: 'Traces & Cost',
          icon: 'clock',
          href: '/dashboard?view=ai-observability',
        },
      ],
    },
  ];

  function appendDemoAudit(entity: string, referenceId: string, action: string, detail: string) {
    const actor = effectiveRole === 'partner' ? 'Arjun Nair' : 'Meera Krishnan';
    const roleLabel = effectiveRole === 'partner' ? 'Partner / Approver' : 'Staff Preparer';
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
    if (mode === 'live') return;
    const target = exceptions.find((e) => e.id === id);
    if (!target) return;
    setExceptions((prev) =>
      prev.map((e) => (e.id === id ? { ...e, assignee } : e))
    );
    appendDemoAudit(
      target.client,
      target.id,
      'Owner updated',
      `Assigned ${target.id} to ${assignee}.`
    );
  }

  async function handleClassify(id: string, classification: ExceptionClassification) {
    const target = exceptions.find((e) => e.id === id);
    if (!target) return;

    if (mode === 'live') {
      const meta = liveMetaByRef[id];
      if (!meta) return;
      setActionBusy(true);
      try {
        const updated = await updateExceptionMetadata(meta.uuid, {
          classification,
          version: meta.version,
        });
        setLiveMetaByRef((prev) => ({
          ...prev,
          [id]: { uuid: updated.id, version: updated.version },
        }));
        setExceptions((prev) =>
          prev.map((e) => (e.id === id ? { ...e, classification } : e))
        );
      } catch (err) {
        setBannerMessage(err instanceof Error ? err.message : 'Unable to update classification.');
      } finally {
        setActionBusy(false);
      }
      return;
    }

    setExceptions((prev) =>
      prev.map((e) => (e.id === id ? { ...e, classification } : e))
    );
    appendDemoAudit(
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

  async function handleExceptionAction(
    id: string,
    actionType: 'request_evidence' | 'mark_reviewed' | 'approve' | 'escalate',
    note: string
  ): Promise<string | null> {
    const target = exceptions.find((e) => e.id === id);
    if (!target) return 'Exception record not found.';

    if (actionType === 'approve') {
      if (effectiveRole !== 'partner') {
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

    const apiStatusMap: Record<typeof actionType, ApiExceptionStatus> = {
      request_evidence: 'evidence_requested',
      mark_reviewed: 'reviewed',
      approve: 'approved',
      escalate: 'escalated',
    };

    if (mode === 'live') {
      const meta = liveMetaByRef[id];
      if (!meta) return 'Missing live exception identifier.';
      setActionBusy(true);
      try {
        const updated = await transitionExceptionStatus(meta.uuid, {
          target_status: apiStatusMap[actionType],
          resolution_notes: note || undefined,
          version: meta.version,
        });
        if (note) {
          await addExceptionNote(meta.uuid, note).catch(() => undefined);
        }
        setLiveMetaByRef((prev) => ({
          ...prev,
          [id]: { uuid: updated.id, version: updated.version },
        }));
        setExceptions((prev) =>
          prev.map((e) =>
            e.id === id
              ? {
                  ...e,
                  status: mapApiStatus(updated.status),
                  lastReviewer: currentUser?.full_name || 'Reviewer',
                  lastComment: note || e.lastComment,
                }
              : e
          )
        );
        setSelectedBulkIds((prev) => prev.filter((item) => item !== id));
        return null;
      } catch (err) {
        return err instanceof Error ? err.message : 'Unable to transition exception.';
      } finally {
        setActionBusy(false);
      }
    }

    const actionLabelMap = {
      request_evidence: 'Evidence requested',
      mark_reviewed: 'Marked reviewed',
      approve: 'Approved',
      escalate: 'Escalated',
    } as const;

    const actorName = effectiveRole === 'partner' ? 'Arjun Nair' : 'Meera Krishnan';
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
    appendDemoAudit(target.client, target.id, actionLabelMap[actionType], summaryNote);
    return null;
  }

  function toggleBulkId(id: string) {
    setSelectedBulkIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  }

  async function handleBulkMarkReviewed() {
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

    if (mode === 'live') {
      setActionBusy(true);
      let completed = 0;
      for (const item of eligible) {
        const err = await handleExceptionAction(
          item.id,
          'mark_reviewed',
          'Bulk-marked reviewed after evidence check.'
        );
        if (!err) completed += 1;
      }
      setActionBusy(false);
      setSelectedBulkIds([]);
      setBannerMessage(`${completed} item(s) transitioned to Reviewed.`);
      return;
    }

    const actorName = effectiveRole === 'partner' ? 'Arjun Nair' : 'Meera Krishnan';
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
      appendDemoAudit(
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
    fx: 'IAS 21 FX & Functional-Currency Journals',
    'ai-knowledge': 'AI Knowledge & Grounded RAG',
    'ai-tools': 'Governed AI Tool Execution',
    'ai-workflows': 'Agentic Workflows & Orchestration',
    'ai-approvals': 'AI HITL Approval Queue',
    'ai-evaluation': 'LLM Evaluation & Regression Gates',
    'ai-observability': 'AI Execution Traces & Cost Telemetry',
  };

  const isAiView = view.startsWith('ai-');

  const activeFirmMembership =
    memberships.find((m) => m.firm_id === currentUser?.active_firm_id) ?? memberships[0];
  const activeMembershipId =
    mode === 'live' ? activeFirmMembership?.membership_id ?? null : null;
  const activeFirmLabel =
    mode === 'live'
      ? activeFirmMembership?.firm_legal_name || 'Firm Workspace'
      : 'Arbor & Co.';

  return (
    <div className={styles.appShell}>
      <aside className={`${styles.sidebar} ${mobileNav ? styles.sidebarOpen : ''}`}>
        <Link className={styles.sideBrand} href="/">
          <ClientVaultLogo tone="dark" size={28} />
        </Link>

        <div className={styles.firmSwitcher}>
          <div className={styles.firmAvatar}>{initialsOf(activeFirmLabel).slice(0, 1)}</div>
          <div>
            <strong>{activeFirmLabel}</strong>
            <small>{mode === 'live' ? 'Active firm session' : 'Dec 2026 close · Demo'}</small>
          </div>
          {mode === 'live' && memberships.length > 1 && (
            <select
              aria-label="Switch active firm"
              className={styles.firmSelectOverlay}
              value={currentUser?.active_firm_id ?? ''}
              onChange={(e) => handleFirmSwitch(e.target.value)}
            >
              {memberships.map((m) => (
                <option key={m.firm_id} value={m.firm_id}>
                  {m.firm_legal_name}
                </option>
              ))}
            </select>
          )}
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
          {mode === 'demo' && (
            <div className={styles.roleBox}>
              <span>Active role (demo)</span>
              <select
                value={demoRole}
                onChange={(e) => setDemoRole(e.target.value as UserRole)}
                aria-label="Active permission role"
              >
                <option value="partner">Partner / Approver</option>
                <option value="preparer">Staff Preparer (Restricted)</option>
              </select>
            </div>
          )}

          <div className={styles.userProfile}>
            <div className={styles.userAvatar}>
              {mode === 'live'
                ? initialsOf(currentUser?.full_name || 'User')
                : effectiveRole === 'partner'
                ? 'AN'
                : 'MK'}
            </div>
            <div>
              <strong>
                {mode === 'live'
                  ? currentUser?.full_name || 'Firm User'
                  : effectiveRole === 'partner'
                  ? 'Arjun Nair'
                  : 'Meera Krishnan'}
              </strong>
              <small>
                {mode === 'live'
                  ? currentUser?.active_role_code || 'Member'
                  : effectiveRole === 'partner'
                  ? 'Partner · Approver'
                  : 'Preparer · No sign-off'}
              </small>
            </div>
            <button
              type="button"
              aria-label="Sign out"
              onClick={handleSignOut}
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
            {activeFirmLabel} <span>/</span> <strong>{currentViewTitle[view]}</strong>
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
              disabled={isLoading}
              aria-busy={isLoading}
              aria-label="Refresh workbench data"
            >
              <Icon name="refresh" size={14} />
              <span>{isLoading ? 'Syncing…' : 'Sync'}</span>
            </button>
          </div>
        </header>

        <div className={styles.demoStrip}>
          <div>
            <span className={styles.demoBadge}>
              {mode === 'live' ? 'Live firm session' : 'Demonstration workbench'}
            </span>
            <span>
              {mode === 'live'
                ? `Connected to ${activeFirmLabel} · Role: ${currentUser?.active_role_code ?? 'Verified'}${firmSettings ? ` · Base currency: ${firmSettings.base_currency}` : ''}`
                : 'Illustrative accounting dataset · Period: Dec 2026 (as of 08 Dec 2026) · Currency: INR (₹)'}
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
            {errorMessage && (
              <div className={styles.permissionNotice} role="alert">
                <strong>Workspace notice:</strong> {errorMessage}
              </div>
            )}

            {/* Unified Segmented Workspace Switcher */}
            <div className={styles.workspaceSwitcherBar}>
              <div
                className={styles.workspaceSegment}
                role="navigation"
                aria-label="Primary financial workspaces"
              >
                <button
                  type="button"
                  className={`${styles.workspaceSegmentBtn} ${
                    view === 'overview' ? styles.workspaceSegmentBtnActive : ''
                  }`}
                  onClick={() => switchView('overview', '/dashboard')}
                >
                  Overview
                </button>
                <button
                  type="button"
                  className={`${styles.workspaceSegmentBtn} ${
                    view === 'reconciliation' ? styles.workspaceSegmentBtnActive : ''
                  }`}
                  onClick={() =>
                    switchView('reconciliation', '/dashboard?view=reconciliation')
                  }
                >
                  Reconciliation
                  <span>{reconciliations.length}</span>
                </button>
                <button
                  type="button"
                  className={`${styles.workspaceSegmentBtn} ${
                    view === 'exceptions' ? styles.workspaceSegmentBtnActive : ''
                  }`}
                  onClick={() => switchView('exceptions', '/dashboard?view=exceptions')}
                >
                  Exceptions
                  <span>{unresolvedItems.length}</span>
                </button>
                <button
                  type="button"
                  className={`${styles.workspaceSegmentBtn} ${
                    view === 'close' ? styles.workspaceSegmentBtnActive : ''
                  }`}
                  onClick={() => switchView('close', '/dashboard?view=close')}
                >
                  Close readiness
                  <span>{pendingApprovalItems.length}</span>
                </button>
                <button
                  type="button"
                  className={`${styles.workspaceSegmentBtn} ${
                    isAiView ? styles.workspaceSegmentBtnActive : ''
                  }`}
                  onClick={() => switchView('ai-workflows', '/dashboard?view=ai-workflows')}
                >
                  AI Intelligence
                </button>
              </div>
              <span className={styles.workspacePolicyTag}>
                Human sign-off mandatory
              </span>
            </div>

            {/* Compact Financial Close Control Strip */}
            {!isAiView && view !== 'fx' && (
              <section
                className={styles.controlSummaryStrip}
                aria-label="Financial close control status"
              >
              <div className={styles.summaryCell}>
                <span>Close period</span>
                <strong>{mode === 'live' ? 'Active' : 'Dec 2026'}</strong>
                <small>{mode === 'live' ? `${clients.length} client entities` : 'As of 08 Dec 2026 · Day 8'}</small>
              </div>
              <div className={styles.summaryCell}>
                <span>Portfolio completion</span>
                <strong className={styles.tabular}>{mode === 'live' ? averageCompletion : '78%'}</strong>
                <small>{clients.length} active entities</small>
              </div>
              <div className={styles.summaryCell}>
                <span>Unresolved exceptions</span>
                <strong className={styles.tabular}>{unresolvedItems.length}</strong>
                <small className={styles.tabular}>
                  {unresolvedExposureByCurrency.length === 0
                    ? 'No open exposure'
                    : unresolvedExposureByCurrency
                        .map((group) => `${group.currency}: ${group.formatted}`)
                        .join(' · ')}
                </small>
              </div>
              <div className={styles.summaryCell}>
                <span>Pending approvals</span>
                <strong className={styles.tabular}>{pendingApprovalItems.length}</strong>
                <small>Reviewed · awaiting partner sign-off</small>
              </div>
              <div className={styles.summaryCell}>
                <span>Close blockers</span>
                <strong className={styles.tabular}>{blockerEntities.length} entities</strong>
                <small>{blockerEntities.length > 0 ? 'Attention required' : 'No active blockers'}</small>
              </div>
            </section>
            )}

            {isLoading ? (
              <div className={styles.loadingState} role="status">
                Loading reconciliation and exception workspace…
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
                            disabled={actionBusy}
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
                        {clients.map((c) => (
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
                        {uniqueAssignees.map((m) => (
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
                            <th>Ref / Type</th>
                            <th>Discrepancy &amp; Source Account</th>
                            <th>Impact</th>
                            <th>Age</th>
                            <th>Owner</th>
                            <th>Status</th>
                            <th>Action</th>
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
                          <p>
                            {exceptions.length === 0
                              ? 'No exceptions have been raised for the active firm yet.'
                              : 'No exceptions match the selected accounting filters.'}
                          </p>
                          {exceptions.length > 0 && (
                            <button
                              type="button"
                              className={styles.resetFilterBtn}
                              onClick={resetFilters}
                            >
                              Clear all filters
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  </section>
                )}

                {/* Reconciliation Control View */}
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
                            <th>Entity &amp; Account</th>
                            <th>Source Comparison</th>
                            <th>Match Status</th>
                            <th>Variance</th>
                            <th>Rationale / Evidence</th>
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

                      {filteredReconciliations.length === 0 && (
                        <div className={styles.emptyState}>
                          <p>No reconciliation runs or comparisons recorded yet.</p>
                        </div>
                      )}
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
                        Role: {effectiveRole === 'partner' ? 'Partner / Approver' : 'Staff Preparer (Read-only)'}
                      </span>
                    </div>

                    {effectiveRole !== 'partner' && (
                      <div className={styles.permissionNotice}>
                        <strong>Partner permission required for final sign-off:</strong> Only Partner / Approver roles can authorise reviewed exceptions.
                      </div>
                    )}

                    <div className={styles.tableScroll}>
                      <table>
                        <thead>
                          <tr>
                            <th>Ref</th>
                            <th>Entity &amp; Item</th>
                            <th>Impact</th>
                            <th>Reviewer</th>
                            <th>Latest Comment</th>
                            <th>Decision Status</th>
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

                      {exceptions.length === 0 && (
                        <div className={styles.emptyState}>
                          <p>No exceptions are currently awaiting review.</p>
                        </div>
                      )}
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
                          Chronological activity history, evidence requests, assignments, and partner approvals.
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
                            <th>Timestamp</th>
                            <th>Actor &amp; Role</th>
                            <th>Entity</th>
                            <th>Ref</th>
                            <th>Action</th>
                            <th>Detail</th>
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

                      {filteredAudit.length === 0 && (
                        <div className={styles.emptyState}>
                          <p>
                            {mode === 'live'
                              ? 'Select an exception item to inspect its chronological activity trail.'
                              : 'No audit events match your filter.'}
                          </p>
                        </div>
                      )}
                    </div>
                  </section>
                )}

                {/* Client Entities */}
                {(view === 'clients' || view === 'overview') && (
                  <section className={styles.panelTable}>
                    <div className={styles.panelHeader}>
                      <div>
                        <h2>Client Entity Close Status</h2>
                        <p>
                          Period close readiness, open exceptions, and active close blockers across entities.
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
                            <th>Client Entity</th>
                            <th>Close Status</th>
                            <th>Reconciliation</th>
                            <th>Open Exceptions</th>
                            <th>Close Progress</th>
                            <th>Blocker</th>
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

                      {filteredClients.length === 0 && (
                        <div className={styles.emptyState}>
                          <p>No client entities match the current filter.</p>
                        </div>
                      )}
                    </div>
                  </section>
                )}
                {/* Phase 5 Integrated AI Intelligence, Tools, Agents, HITL, Eval & Observability Views */}
                {view === 'ai-knowledge' && (
                  <AiKnowledgePanel
                    mode={mode}
                    clients={clients}
                    initialQuery={prefillRagQuery}
                  />
                )}

                {view === 'ai-tools' && (
                  <AiToolsPanel
                    mode={mode}
                    clients={clients}
                    onNavigateApprovals={() =>
                      switchView('ai-approvals', '/dashboard?view=ai-approvals')
                    }
                  />
                )}

                {view === 'ai-workflows' && (
                  <AiWorkflowsPanel
                    mode={mode}
                    clients={clients}
                    periods={livePeriods}
                    exceptions={exceptions}
                    exceptionUuidByRef={Object.fromEntries(
                      Object.entries(liveMetaByRef).map(([ref, m]) => [ref, m.uuid])
                    )}
                    activeRoleCode={currentUser?.active_role_code ?? null}
                    initialWorkflowType={prefillWorkflowType}
                    initialClientId={prefillWorkflowClientId}
                    initialExceptionUuid={prefillWorkflowExceptionUuid}
                    onInspectTraces={(wfId) => {
                      setPrefillTraceWorkflowId(wfId);
                      switchView('ai-observability', '/dashboard?view=ai-observability');
                    }}
                  />
                )}

                {view === 'ai-approvals' && (
                  <AiApprovalsPanel
                    mode={mode}
                    activeMembershipId={activeMembershipId}
                    activeRoleCode={currentUser?.active_role_code ?? null}
                  />
                )}

                {view === 'ai-evaluation' && <AiEvaluationPanel mode={mode} />}

                {view === 'fx' && (
                  <FxAccountingPanel
                    mode={mode}
                    clients={clients.map((c) => ({ id: c.id, name: c.name }))}
                    periods={livePeriods.map((p) => ({
                      id: p.id,
                      client_id: p.client_id,
                      period_code: p.period_code,
                      period_name: p.period_name,
                    }))}
                  />
                )}

                {view === 'ai-observability' && (
                  <AiObservabilityPanel
                    mode={mode}
                    initialWorkflowRunId={prefillTraceWorkflowId}
                  />
                )}
              </>
            )}

            <footer className={styles.dashboardFooter}>
              <span>ClientVault · Financial close &amp; exception workbench</span>
              <span>
                {mode === 'live'
                  ? 'Live firm session · Authorised human sign-off required'
                  : 'Demonstration dataset · Illustrative records only · Authorised human sign-off required'}
              </span>
            </footer>
          </div>

          {!isAiView && view !== 'fx' && (
            <InvestigationPanel
              item={selectedException}
              role={effectiveRole}
              isLiveMode={mode === 'live'}
              auditEvents={auditLog}
              busy={actionBusy}
              onClose={() => setSelectedId(null)}
              onAssign={handleAssign}
              onClassify={handleClassify}
              onLaunchAiInvestigation={(item) => {
                setPrefillWorkflowType('financial_investigation');
                setPrefillWorkflowClientId(item.clientId);
                setPrefillWorkflowExceptionUuid(liveMetaByRef[item.id]?.uuid);
                switchView('ai-workflows', '/dashboard?view=ai-workflows');
              }}
              onQueryRagKnowledge={(item) => {
                setPrefillRagQuery(`${item.issue} — ${item.flaggedReason}`);
                switchView('ai-knowledge', '/dashboard?view=ai-knowledge');
              }}
              onAction={handleExceptionAction}
            />
          )}
        </div>
      </main>
    </div>
  );
}
