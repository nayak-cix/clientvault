export type UserRole = 'partner' | 'preparer';

export type WorkbenchView =
  | 'overview'
  | 'exceptions'
  | 'reconciliation'
  | 'close'
  | 'audit'
  | 'clients'
  | 'fx'
  | 'ai-knowledge'
  | 'ai-tools'
  | 'ai-workflows'
  | 'ai-approvals'
  | 'ai-evaluation'
  | 'ai-observability';

export type ExceptionClassification = 'system_anomaly' | 'confirmed_error';

export type ExceptionStatus =
  | 'Open'
  | 'Evidence Requested'
  | 'Reviewed'
  | 'Approved'
  | 'Escalated';

export type Severity = 'High' | 'Medium' | 'Low';

export interface ClientEntity {
  id: string;
  name: string;
  initials: string;
  sector: string;
  status: 'Needs attention' | 'On track' | 'At risk' | 'In progress';
  tone: 'warning' | 'good' | 'danger' | 'neutral';
  openExceptions: number;
  closeProgress: string;
  reconciliationState: string;
  closeBlocker: string;
  lastActivity: string;
}

export interface ExceptionItem {
  id: string;
  clientId: string;
  client: string;
  issue: string;
  detail: string;
  sourceAccount: string;
  transactionRef: string;
  period: string;
  currency: string;
  amountValue: number;
  amountFormatted: string;
  materiality: 'Material' | 'Standard';
  priority: Severity;
  age: string;
  assignee: string;
  classification: ExceptionClassification;
  status: ExceptionStatus;
  flaggedReason: string;
  requiredAction: string;
  sourceSummary: {
    externalLabel: string;
    externalValue: string;
    ledgerLabel: string;
    ledgerValue: string;
    evidenceRefs: string[];
  };
  aiFinding: {
    summary: string;
    rationale: string;
    confidence: 'High' | 'Medium';
    confidenceNote: string;
  };
  lastReviewer?: string;
  lastComment?: string;
}

export interface ReconciliationRow {
  id: string;
  client: string;
  account: string;
  period: string;
  sourcePair: string;
  ledgerAmount: string;
  externalAmount: string;
  variance: string;
  matchStatus: 'Matched' | 'Unmatched' | 'Partially matched';
  rationale: string;
  evidenceRef: string;
  linkedExceptionId?: string;
}

export interface AuditEvent {
  id: string;
  timestamp: string;
  actor: string;
  role: string;
  entity: string;
  referenceId: string;
  action: string;
  detail: string;
}

export const TEAM_MEMBERS = [
  'Arjun Nair',
  'Meera Krishnan',
  'Rohan Shah',
  'Unassigned',
];

export const INITIAL_CLIENTS: ClientEntity[] = [
  {
    id: 'northstar',
    name: 'Northstar Components Pvt. Ltd.',
    initials: 'NC',
    sector: 'Manufacturing',
    status: 'Needs attention',
    tone: 'warning',
    openExceptions: 4,
    closeProgress: '68%',
    reconciliationState: '2 variances open',
    closeBlocker: 'Bank variance & duplicate AP ref',
    lastActivity: '08 Dec 2026',
  },
  {
    id: 'meridian',
    name: 'Meridian Retail Group',
    initials: 'MR',
    sector: 'Retail',
    status: 'On track',
    tone: 'good',
    openExceptions: 1,
    closeProgress: '92%',
    reconciliationState: '1 missing receipt',
    closeBlocker: 'Awaiting expense receipt',
    lastActivity: '08 Dec 2026',
  },
  {
    id: 'aster',
    name: 'Aster Digital Services',
    initials: 'AD',
    sector: 'Professional services',
    status: 'At risk',
    tone: 'danger',
    openExceptions: 6,
    closeProgress: '41%',
    reconciliationState: 'Unmatched AP payout',
    closeBlocker: 'AP reference unresolved',
    lastActivity: '07 Dec 2026',
  },
  {
    id: 'cedar',
    name: 'Cedar Healthcare Supplies',
    initials: 'CH',
    sector: 'Distribution',
    status: 'On track',
    tone: 'good',
    openExceptions: 0,
    closeProgress: '100%',
    reconciliationState: 'All accounts matched',
    closeBlocker: 'None',
    lastActivity: '06 Dec 2026',
  },
  {
    id: 'fieldstone',
    name: 'Fieldstone Foods LLP',
    initials: 'FF',
    sector: 'Food & beverage',
    status: 'In progress',
    tone: 'neutral',
    openExceptions: 1,
    closeProgress: '76%',
    reconciliationState: 'Pending cut-off check',
    closeBlocker: 'Period cut-off confirmation',
    lastActivity: '08 Dec 2026',
  },
];

export const INITIAL_EXCEPTIONS: ExceptionItem[] = [
  {
    id: 'EX-2048',
    clientId: 'northstar',
    client: 'Northstar Components Pvt. Ltd.',
    issue: 'Bank balance variance',
    detail: 'Bank statement vs. general ledger',
    sourceAccount: 'Operating Bank · GL 1010',
    transactionRef: 'BS-DEC-1048 / JE-4412',
    period: 'Dec 2026',
    currency: 'INR',
    amountValue: 482600,
    amountFormatted: '₹ 4,82,600',
    materiality: 'Material',
    priority: 'High',
    age: '2 days',
    assignee: 'Arjun Nair',
    classification: 'system_anomaly',
    status: 'Open',
    flaggedReason: 'Closing bank statement balance differs from cash ledger by ₹ 4,82,600.',
    requiredAction: 'Verify in-transit deposits / unpresented cheques and document reconciling schedule.',
    sourceSummary: {
      externalLabel: 'Bank statement (08 Dec 2026)',
      externalValue: 'Cleared balance reported in statement feed',
      ledgerLabel: 'General ledger (GL 1010)',
      ledgerValue: 'Unreconciled delta of ₹ 4,82,600 in Dec 2026',
      evidenceRefs: ['Bank Statement · 08 Dec', 'GL 1010 Trial Extract'],
    },
    aiFinding: {
      summary: 'System detected an unexplained gap between bank statement and general ledger.',
      rationale: 'Comparison across Dec 2026 cash postings shows a ₹ 4,82,600 divergence without a matching clearing entry.',
      confidence: 'High',
      confidenceNote: 'Exact account & period comparison across primary bank feed and GL 1010.',
    },
  },
  {
    id: 'EX-2045',
    clientId: 'aster',
    client: 'Aster Digital Services',
    issue: 'Unmatched vendor payment',
    detail: 'Payment reference not found in AP',
    sourceAccount: 'Accounts Payable · GL 2100',
    transactionRef: 'PAY-7731 / AP-UNMATCHED',
    period: 'Dec 2026',
    currency: 'INR',
    amountValue: 126400,
    amountFormatted: '₹ 1,26,400',
    materiality: 'Material',
    priority: 'High',
    age: '1 day',
    assignee: 'Meera Krishnan',
    classification: 'system_anomaly',
    status: 'Evidence Requested',
    flaggedReason: 'Outgoing bank payment has no corresponding open invoice in AP sub-ledger.',
    requiredAction: 'Obtain vendor invoice or advance confirmation from client finance contact.',
    sourceSummary: {
      externalLabel: 'Bank payout advice (PAY-7731)',
      externalValue: '₹ 1,26,400 debit recorded 07 Dec 2026',
      ledgerLabel: 'AP Sub-ledger (GL 2100)',
      ledgerValue: 'No matching posted vendor bill found',
      evidenceRefs: ['Payout Advice PAY-7731', 'AP Open Items Export'],
    },
    aiFinding: {
      summary: 'Payment settled in bank without an approved bill in the AP register.',
      rationale: 'Likely unrecorded vendor advance or missing invoice submission from client.',
      confidence: 'Medium',
      confidenceNote: 'Matched payee string in bank narration; awaiting supporting AP bill.',
    },
    lastReviewer: 'Meera Krishnan',
    lastComment: 'Requested vendor invoice copy from client contact on 08 Dec.',
  },
  {
    id: 'EX-2041',
    clientId: 'northstar',
    client: 'Northstar Components Pvt. Ltd.',
    issue: 'Duplicate invoice detected',
    detail: 'Possible duplicate · INV-8821',
    sourceAccount: 'Vendor Clearing · GL 2140',
    transactionRef: 'INV-8821',
    period: 'Dec 2026',
    currency: 'INR',
    amountValue: 86250,
    amountFormatted: '₹ 86,250',
    materiality: 'Standard',
    priority: 'Medium',
    age: '3 days',
    assignee: 'Rohan Shah',
    classification: 'confirmed_error',
    status: 'Reviewed',
    flaggedReason: 'Same vendor invoice reference INV-8821 posted twice within Dec 2026.',
    requiredAction: 'Partner approval required to reverse duplicate entry in GL 2140.',
    sourceSummary: {
      externalLabel: 'Vendor invoice PDF (INV-8821)',
      externalValue: 'Single supplier invoice for ₹ 86,250',
      ledgerLabel: 'Vendor Clearing (GL 2140)',
      ledgerValue: 'Two identical postings of ₹ 86,250 linked to INV-8821',
      evidenceRefs: ['Invoice INV-8821.pdf', 'GL 2140 Posting Log'],
    },
    aiFinding: {
      summary: 'Duplicate invoice reference and identical ₹ 86,250 amount detected across two entries.',
      rationale: 'Both ledger rows reference INV-8821 with identical vendor ID and line amount.',
      confidence: 'High',
      confidenceNote: 'Exact invoice reference and amount match verified against PDF.',
    },
    lastReviewer: 'Rohan Shah',
    lastComment: 'Confirmed duplicate posting; queued for partner sign-off before reversal.',
  },
  {
    id: 'EX-2038',
    clientId: 'meridian',
    client: 'Meridian Retail Group',
    issue: 'Missing supporting document',
    detail: 'Expense entry · 28 Nov 2026',
    sourceAccount: 'Operating Expenses · GL 5200',
    transactionRef: 'EXP-1194',
    period: 'Nov / Dec 2026',
    currency: 'INR',
    amountValue: 32800,
    amountFormatted: '₹ 32,800',
    materiality: 'Standard',
    priority: 'Low',
    age: '4 days',
    assignee: 'Unassigned',
    classification: 'system_anomaly',
    status: 'Open',
    flaggedReason: 'Expense journal lacks attached voucher or tax receipt.',
    requiredAction: 'Assign reviewer and attach supporting voucher before period sign-off.',
    sourceSummary: {
      externalLabel: 'Supporting receipt / voucher',
      externalValue: 'No supporting file attached',
      ledgerLabel: 'Expense Register (GL 5200)',
      ledgerValue: 'Posted expense ₹ 32,800 on 28 Nov 2026',
      evidenceRefs: ['Expense Entry EXP-1194'],
    },
    aiFinding: {
      summary: 'Expense entry exceeds receipt-attachment threshold without an attached document.',
      rationale: 'Transaction posted in GL 5200 has no linked invoice or receipt attachment.',
      confidence: 'High',
      confidenceNote: 'Document link check on EXP-1194 returned empty attachment state.',
    },
  },
];

export const INITIAL_RECONCILIATIONS: ReconciliationRow[] = [
  {
    id: 'REC-01',
    client: 'Northstar Components Pvt. Ltd.',
    account: 'Operating Bank · GL 1010',
    period: 'Dec 2026',
    sourcePair: 'Bank statement vs. General ledger',
    ledgerAmount: 'GL 1010 (Dec)',
    externalAmount: 'Bank feed (08 Dec)',
    variance: '₹ 4,82,600',
    matchStatus: 'Unmatched',
    rationale: 'Open balance variance linked to EX-2048; awaiting clearing schedule.',
    evidenceRef: 'BS-DEC-1048',
    linkedExceptionId: 'EX-2048',
  },
  {
    id: 'REC-02',
    client: 'Aster Digital Services',
    account: 'Accounts Payable · GL 2100',
    period: 'Dec 2026',
    sourcePair: 'Bank payout vs. AP sub-ledger',
    ledgerAmount: 'AP Sub-ledger',
    externalAmount: 'Payout PAY-7731',
    variance: '₹ 1,26,400',
    matchStatus: 'Unmatched',
    rationale: 'Payout not matched to open AP vendor bill; evidence requested.',
    evidenceRef: 'PAY-7731',
    linkedExceptionId: 'EX-2045',
  },
  {
    id: 'REC-03',
    client: 'Northstar Components Pvt. Ltd.',
    account: 'Vendor Clearing · GL 2140',
    period: 'Dec 2026',
    sourcePair: 'Vendor invoice vs. AP postings',
    ledgerAmount: '2 entries (INV-8821)',
    externalAmount: '1 vendor PDF',
    variance: '₹ 86,250',
    matchStatus: 'Partially matched',
    rationale: 'One posting matches INV-8821; second posting confirmed as duplicate.',
    evidenceRef: 'INV-8821',
    linkedExceptionId: 'EX-2041',
  },
  {
    id: 'REC-04',
    client: 'Meridian Retail Group',
    account: 'Operating Expenses · GL 5200',
    period: 'Nov / Dec 2026',
    sourcePair: 'Expense register vs. Vouchers',
    ledgerAmount: 'EXP-1194',
    externalAmount: 'Missing file',
    variance: '₹ 32,800',
    matchStatus: 'Partially matched',
    rationale: 'Entry recorded in GL 5200; supporting tax receipt missing.',
    evidenceRef: 'EXP-1194',
    linkedExceptionId: 'EX-2038',
  },
  {
    id: 'REC-05',
    client: 'Cedar Healthcare Supplies',
    account: 'Operating Bank · GL 1010',
    period: 'Dec 2026',
    sourcePair: 'Bank statement vs. General ledger',
    ledgerAmount: 'Reconciled',
    externalAmount: 'Matched (06 Dec)',
    variance: '₹ 0',
    matchStatus: 'Matched',
    rationale: 'All statement lines and ledger postings verified for Dec 2026.',
    evidenceRef: 'CH-CLOSE-DEC',
  },
];

export const INITIAL_AUDIT_LOG: AuditEvent[] = [
  {
    id: 'AUD-104',
    timestamp: '08 Dec 2026 · 09:42 IST',
    actor: 'ClientVault Engine',
    role: 'System detection',
    entity: 'Northstar Components Pvt. Ltd.',
    referenceId: 'EX-2048',
    action: 'Exception flagged',
    detail: 'Detected ₹ 4,82,600 bank-to-ledger variance on GL 1010 (Dec 2026).',
  },
  {
    id: 'AUD-103',
    timestamp: '08 Dec 2026 · 09:18 IST',
    actor: 'Meera Krishnan',
    role: 'Reviewer',
    entity: 'Aster Digital Services',
    referenceId: 'EX-2045',
    action: 'Evidence requested',
    detail: 'Requested vendor invoice copy for unmatched payout PAY-7731 (₹ 1,26,400).',
  },
  {
    id: 'AUD-102',
    timestamp: '07 Dec 2026 · 17:10 IST',
    actor: 'Rohan Shah',
    role: 'Senior Accountant',
    entity: 'Northstar Components Pvt. Ltd.',
    referenceId: 'EX-2041',
    action: 'Marked reviewed',
    detail: 'Confirmed duplicate posting on INV-8821 (₹ 86,250); awaiting partner approval.',
  },
  {
    id: 'AUD-101',
    timestamp: '06 Dec 2026 · 15:05 IST',
    actor: 'Arjun Nair',
    role: 'Firm administrator',
    entity: 'Cedar Healthcare Supplies',
    referenceId: 'CH-CLOSE-DEC',
    action: 'Close verified',
    detail: 'All Dec 2026 bank & ledger reconciliations matched with zero open exceptions.',
  },
];
