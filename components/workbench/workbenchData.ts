export type WorkspaceKey = 'reconciliation' | 'exceptions' | 'close';

export type ReconciliationSource =
  | 'All'
  | 'Bank Statement'
  | 'General Ledger'
  | 'Accounts Payable'
  | 'Settlements';

export type MatchStatus = 'Matched' | 'Timing Difference' | 'Partial Match' | 'Unmatched';
export type SeverityLevel = 'Critical' | 'High' | 'Medium' | 'Low';
export type ExceptionReviewStatus =
  | 'Open'
  | 'Evidence Requested'
  | 'Reviewed'
  | 'Approved'
  | 'Escalated';

export interface ReconciliationItem {
  id: string;
  client: string;
  account: string;
  sourceType: Exclude<ReconciliationSource, 'All'>;
  sourcePair: string;
  crossRef: string;
  ledgerAmount: string;
  externalAmount: string;
  varianceAmount: string;
  varianceNumeric: number;
  matchStatus: MatchStatus;
  severity: SeverityLevel | 'None';
  evidenceRef: string;
  period: string;
  linkedExceptionId?: string;
  rationale: string;
  ledgerEntryRef: string;
  externalRecordRef: string;
}

export interface ExceptionRecord {
  id: string;
  title: string;
  client: string;
  period: string;
  category:
    | 'Duplicate Reference'
    | 'Timing Difference'
    | 'Unmatched Payout'
    | 'Balance Variance'
    | 'Missing Evidence';
  severity: SeverityLevel;
  reviewStatus: ExceptionReviewStatus;
  exposureAmount: string;
  exposureNumeric: number;
  exposureSupported: boolean;
  assignee: string;
  linkedLedgerEntries: string[];
  invoiceReference: string;
  bankRemittanceRef: string;
  evidenceSummary: string;
  evidenceDocs: string[];
  likelyCauseTitle: string;
  likelyCauseDetail: string;
  distinctionNote: string;
  recommendedNextStep: string;
  requiresPartnerApproval: boolean;
}

export interface CloseDependencyItem {
  id: string;
  stage: string;
  owner: string;
  evidenceStatus: string;
  outstandingCount: number;
  approvalState: 'Verified' | 'Pending Review' | 'Awaiting Sign-off' | 'Blocked';
  detail: string;
}

export interface DemoAuditEvent {
  id: string;
  timestamp: string;
  actor: string;
  role: string;
  reference: string;
  action: string;
  detail: string;
}

export const WORKBENCH_REVIEWERS = [
  'Arjun Nair (Partner)',
  'Rohan Shah (Senior Reviewer)',
  'Meera Krishnan (Preparer)',
  'Unassigned',
];

export const INITIAL_RECONCILIATION_ITEMS: ReconciliationItem[] = [
  {
    id: 'REC-101',
    client: 'Northstar Components Pvt. Ltd.',
    account: 'Operating Bank · GL 1010',
    sourceType: 'Bank Statement',
    sourcePair: 'Bank statement vs. Cash ledger',
    crossRef: 'BS-DEC-1048 ↔ JE-4412',
    ledgerAmount: '₹ 42,18,400',
    externalAmount: '₹ 37,35,800',
    varianceAmount: '₹ 4,82,600',
    varianceNumeric: 482600,
    matchStatus: 'Unmatched',
    severity: 'High',
    evidenceRef: 'BS-DEC-1048.pdf',
    period: 'Dec 2026',
    linkedExceptionId: 'EX-2048',
    rationale:
      'Closing bank statement balance differs from cash ledger GL 1010 by ₹ 4,82,600 with two uncleared remittance lines.',
    ledgerEntryRef: 'JE-4412 · GL 1010 Cash Control',
    externalRecordRef: 'HDFC Statement #1048 · 08 Dec 2026',
  },
  {
    id: 'REC-102',
    client: 'Aster Digital Services',
    account: 'Accounts Payable · GL 2100',
    sourceType: 'Accounts Payable',
    sourcePair: 'Bank payout vs. AP sub-ledger',
    crossRef: 'PAY-7731 ↔ AP-OPEN',
    ledgerAmount: '₹ 0',
    externalAmount: '₹ 2,14,000',
    varianceAmount: '₹ 2,14,000',
    varianceNumeric: 214000,
    matchStatus: 'Unmatched',
    severity: 'Critical',
    evidenceRef: 'PAY-7731-Advice.pdf',
    period: 'Dec 2026',
    linkedExceptionId: 'EX-2045',
    rationale:
      'Outgoing bank payout PAY-7731 settled on 07 Dec without a corresponding approved vendor invoice in the AP sub-ledger.',
    ledgerEntryRef: 'No matching AP posting in GL 2100',
    externalRecordRef: 'Remittance Advice PAY-7731 · ₹ 2,14,000',
  },
  {
    id: 'REC-103',
    client: 'Northstar Components Pvt. Ltd.',
    account: 'Vendor Clearing · GL 2140',
    sourceType: 'General Ledger',
    sourcePair: 'Vendor invoice vs. AP postings',
    crossRef: 'INV-8821 ↔ JE-4388 / JE-4394',
    ledgerAmount: '₹ 1,72,500',
    externalAmount: '₹ 86,250',
    varianceAmount: '₹ 86,250',
    varianceNumeric: 86250,
    matchStatus: 'Partial Match',
    severity: 'High',
    evidenceRef: 'INV-8821.pdf',
    period: 'Dec 2026',
    linkedExceptionId: 'EX-2041',
    rationale:
      'Duplicate transaction identification: one vendor invoice PDF (₹ 86,250) matched to two identical GL 2140 postings.',
    ledgerEntryRef: 'JE-4388 & JE-4394 · GL 2140',
    externalRecordRef: 'Supplier Bill INV-8821 · ₹ 86,250',
  },
  {
    id: 'REC-104',
    client: 'Fieldstone Foods LLP',
    account: 'Gateway Settlements · GL 1180',
    sourceType: 'Settlements',
    sourcePair: 'Payment settlement vs. Recorded sales',
    crossRef: 'BATCH-B309 ↔ SL-9921',
    ledgerAmount: '₹ 1,26,400',
    externalAmount: '₹ 0 (In-period)',
    varianceAmount: '₹ 1,26,400',
    varianceNumeric: 126400,
    matchStatus: 'Timing Difference',
    severity: 'Medium',
    evidenceRef: 'Gateway-B309.csv',
    period: 'Dec 2026',
    linkedExceptionId: 'EX-2043',
    rationale:
      'Settlement batch B-309 cleared bank on the next business day after period cut-off; revenue entry booked in-period.',
    ledgerEntryRef: 'SL-9921 · GL 1180 Clearing',
    externalRecordRef: 'Gateway Payout Batch B-309',
  },
  {
    id: 'REC-105',
    client: 'Meridian Retail Group',
    account: 'Operating Expenses · GL 5200',
    sourceType: 'Accounts Payable',
    sourcePair: 'Expense ledger vs. Tax vouchers',
    crossRef: 'EXP-1194 ↔ Missing PDF',
    ledgerAmount: '₹ 32,800',
    externalAmount: 'No voucher',
    varianceAmount: '₹ 32,800',
    varianceNumeric: 32800,
    matchStatus: 'Partial Match',
    severity: 'Low',
    evidenceRef: 'Awaiting receipt',
    period: 'Dec 2026',
    linkedExceptionId: 'EX-2038',
    rationale:
      'Expense journal posted in GL 5200 lacks an attached supplier tax receipt for audit verification.',
    ledgerEntryRef: 'EXP-1194 · GL 5200',
    externalRecordRef: 'Client document request pending',
  },
  {
    id: 'REC-106',
    client: 'Cedar Healthcare Supplies',
    account: 'Operating Bank · GL 1010',
    sourceType: 'Bank Statement',
    sourcePair: 'Bank statement vs. Cash ledger',
    crossRef: 'BS-DEC-0812 ↔ JE-4290',
    ledgerAmount: '₹ 18,94,500',
    externalAmount: '₹ 18,94,500',
    varianceAmount: '₹ 0',
    varianceNumeric: 0,
    matchStatus: 'Matched',
    severity: 'None',
    evidenceRef: 'CH-BS-DEC.pdf',
    period: 'Dec 2026',
    rationale:
      'All 142 bank statement lines reconciled against GL 1010 cash postings with zero residual variance.',
    ledgerEntryRef: 'JE-4290 · GL 1010',
    externalRecordRef: 'Bank Feed Verified · 06 Dec 2026',
  },
  {
    id: 'REC-107',
    client: 'Cedar Healthcare Supplies',
    account: 'Payroll Clearing · GL 2210',
    sourceType: 'General Ledger',
    sourcePair: 'Payroll register vs. Bank debit',
    crossRef: 'PAYROLL-DEC ↔ JE-4310',
    ledgerAmount: '₹ 9,45,000',
    externalAmount: '₹ 9,45,000',
    varianceAmount: '₹ 0',
    varianceNumeric: 0,
    matchStatus: 'Matched',
    severity: 'None',
    evidenceRef: 'Payroll-Summary-Dec.pdf',
    period: 'Dec 2026',
    rationale:
      'Net payroll disbursement and statutory withholding summaries match cleared bank debits and GL 2210.',
    ledgerEntryRef: 'JE-4310 · GL 2210',
    externalRecordRef: 'Payroll Batch #PR-12',
  },
];

export const INITIAL_EXCEPTION_RECORDS: ExceptionRecord[] = [
  {
    id: 'EX-2045',
    title: 'Unmatched outgoing vendor payout',
    client: 'Aster Digital Services',
    period: 'Dec 2026',
    category: 'Unmatched Payout',
    severity: 'Critical',
    reviewStatus: 'Evidence Requested',
    exposureAmount: '₹ 2,14,000',
    exposureNumeric: 214000,
    exposureSupported: true,
    assignee: 'Meera Krishnan (Preparer)',
    linkedLedgerEntries: ['GL 2100 · No AP entry posted', 'GL 1010 · Cash outflow recorded'],
    invoiceReference: 'No vendor invoice attached (Missing bill)',
    bankRemittanceRef: 'PAY-7731 · Bank UTR 60891124',
    evidenceSummary:
      'Bank remittance advice confirms ₹ 2,14,000 paid on 07 Dec 2026, but no matching vendor invoice exists in the AP sub-ledger.',
    evidenceDocs: ['PAY-7731-Advice.pdf', 'AP-Open-Items-Dec.csv', 'Bank-Feed-07Dec.csv'],
    likelyCauseTitle: 'Unrecorded vendor advance or missing supplier bill',
    likelyCauseDetail:
      'Counterparty narration matches an approved supplier master record, indicating an advance payment or unsubmitted bill rather than a duplicate entry.',
    distinctionNote:
      'Classified as a probable missing source record rather than a period cut-off timing difference because cash has cleared with zero AP liability.',
    recommendedNextStep:
      'Confirm receipt of supplier tax invoice from client finance contact, post approved AP bill, and route for reviewer verification.',
    requiresPartnerApproval: true,
  },
  {
    id: 'EX-2041',
    title: 'Duplicate vendor invoice posting',
    client: 'Northstar Components Pvt. Ltd.',
    period: 'Dec 2026',
    category: 'Duplicate Reference',
    severity: 'High',
    reviewStatus: 'Reviewed',
    exposureAmount: '₹ 86,250',
    exposureNumeric: 86250,
    exposureSupported: true,
    assignee: 'Rohan Shah (Senior Reviewer)',
    linkedLedgerEntries: ['JE-4388 · GL 2140 (+₹ 86,250)', 'JE-4394 · GL 2140 (+₹ 86,250)'],
    invoiceReference: 'INV-8821 · Single supplier PDF verified',
    bankRemittanceRef: 'UTR-449018 · Single settlement of ₹ 86,250',
    evidenceSummary:
      'Grouped two AP ledger postings referencing INV-8821 against a single supplier invoice PDF and single bank settlement.',
    evidenceDocs: ['INV-8821.pdf', 'GL-2140-Extract.csv', 'Bank-Remittance-UTR449018.pdf'],
    likelyCauseTitle: 'Probable duplicate posting across consecutive import batches',
    likelyCauseDetail:
      'Both journal entries carry identical vendor code, invoice reference INV-8821, and amount ₹ 86,250 posted 14 hours apart.',
    distinctionNote:
      'Distinguished from timing difference: bank settlement and invoice PDF confirm only one obligation exists.',
    recommendedNextStep:
      'Obtain partner sign-off to record a reversing journal entry for JE-4394 in the accounting system.',
    requiresPartnerApproval: true,
  },
  {
    id: 'EX-2048',
    title: 'Operating cash balance divergence',
    client: 'Northstar Components Pvt. Ltd.',
    period: 'Dec 2026',
    category: 'Balance Variance',
    severity: 'High',
    reviewStatus: 'Open',
    exposureAmount: '₹ 4,82,600',
    exposureNumeric: 482600,
    exposureSupported: true,
    assignee: 'Arjun Nair (Partner)',
    linkedLedgerEntries: ['JE-4412 · GL 1010 Cash Control', 'JE-4419 · Unreconciled batch'],
    invoiceReference: 'Customer remittances REC-902 / REC-904',
    bankRemittanceRef: 'BS-DEC-1048 · Statement closing line',
    evidenceSummary:
      'Cash ledger closing balance exceeds bank statement feed by ₹ 4,82,600 across two grouped deposit lines.',
    evidenceDocs: ['BS-DEC-1048.pdf', 'GL-1010-Trial-Extract.csv'],
    likelyCauseTitle: 'In-transit customer deposits or unposted bank charges',
    likelyCauseDetail:
      'Two customer receipt journals posted on 08 Dec have not yet appeared on the cleared bank statement feed.',
    distinctionNote:
      'Requires statement cut-off confirmation to distinguish genuine in-transit deposits from misapplied cash batches.',
    recommendedNextStep:
      'Verify next-day bank clearing log and attach deposit slip confirmation before marking reviewed.',
    requiresPartnerApproval: true,
  },
  {
    id: 'EX-2043',
    title: 'Gateway settlement cut-off gap',
    client: 'Fieldstone Foods LLP',
    period: 'Dec 2026',
    category: 'Timing Difference',
    severity: 'Medium',
    reviewStatus: 'Reviewed',
    exposureAmount: '₹ 1,26,400',
    exposureNumeric: 126400,
    exposureSupported: true,
    assignee: 'Rohan Shah (Senior Reviewer)',
    linkedLedgerEntries: ['SL-9921 · GL 1180 Gateway Clearing'],
    invoiceReference: 'POS Daily Settlement Summary · 08 Dec',
    bankRemittanceRef: 'BATCH-B309 · Scheduled payout',
    evidenceSummary:
      'In-period card sales recorded in GL 1180 correspond to gateway batch B-309 settling on the subsequent banking day.',
    evidenceDocs: ['Gateway-B309.csv', 'GL-1180-Clearing.csv'],
    likelyCauseTitle: 'Period cut-off timing difference (T+1 settlement)',
    likelyCauseDetail:
      'Gross transaction count and fee schedule match the gateway settlement report; only bank value date crosses the cut-off.',
    distinctionNote:
      'Explicitly separated from posting errors: no ledger correction is required once T+1 bank credit is verified.',
    recommendedNextStep:
      'Attach next-day bank credit confirmation as reconciling schedule evidence and approve close carry-forward.',
    requiresPartnerApproval: true,
  },
  {
    id: 'EX-2038',
    title: 'Missing supporting tax voucher',
    client: 'Meridian Retail Group',
    period: 'Dec 2026',
    category: 'Missing Evidence',
    severity: 'Low',
    reviewStatus: 'Open',
    exposureAmount: '₹ 32,800',
    exposureNumeric: 32800,
    exposureSupported: true,
    assignee: 'Unassigned',
    linkedLedgerEntries: ['EXP-1194 · GL 5200 Operating Expenses'],
    invoiceReference: 'EXP-1194 · Receipt file missing',
    bankRemittanceRef: 'Corporate card line · 28 Nov 2026',
    evidenceSummary:
      'Expense posting exceeds firm documentation threshold without an attached tax invoice or receipt PDF.',
    evidenceDocs: ['GL-5200-Expense-Line.csv'],
    likelyCauseTitle: 'Supporting document not uploaded during intake',
    likelyCauseDetail:
      'Card settlement amount matches ledger entry, but document completeness check detected zero attached source files.',
    distinctionNote:
      'Documentation gap rather than numerical variance; exposure reflects full unverified expense value.',
    recommendedNextStep:
      'Assign preparer, upload supplier tax receipt, and confirm input tax credit eligibility.',
    requiresPartnerApproval: false,
  },
];

export const INITIAL_CLOSE_DEPENDENCIES: CloseDependencyItem[] = [
  {
    id: 'DEP-01',
    stage: 'Bank & gateway settlement reconciliations',
    owner: 'Rohan Shah (Senior Reviewer)',
    evidenceStatus: '6 of 7 accounts matched',
    outstandingCount: 1,
    approvalState: 'Pending Review',
    detail: 'Operating cash variance EX-2048 awaiting T+1 clearing confirmation.',
  },
  {
    id: 'DEP-02',
    stage: 'AP & vendor invoice duplicate verification',
    owner: 'Arjun Nair (Partner)',
    evidenceStatus: '100% source PDFs linked',
    outstandingCount: 1,
    approvalState: 'Awaiting Sign-off',
    detail: 'Duplicate posting EX-2041 reviewed; partner sign-off required for reversal.',
  },
  {
    id: 'DEP-03',
    stage: 'Pending client documents & receipts',
    owner: 'Meera Krishnan (Preparer)',
    evidenceStatus: '2 client files pending',
    outstandingCount: 2,
    approvalState: 'Blocked',
    detail: 'Awaiting vendor invoice for PAY-7731 and tax receipt for EXP-1194.',
  },
  {
    id: 'DEP-04',
    stage: 'Payroll & statutory clearing control',
    owner: 'Rohan Shah (Senior Reviewer)',
    evidenceStatus: 'Complete · All vouchers linked',
    outstandingCount: 0,
    approvalState: 'Verified',
    detail: 'All payroll clearing entries matched and verified for Dec 2026.',
  },
];

export const INITIAL_AUDIT_EVENTS: DemoAuditEvent[] = [
  {
    id: 'EV-304',
    timestamp: '08 Dec 2026 · 09:42 IST',
    actor: 'ClientVault Engine',
    role: 'Automated comparison',
    reference: 'EX-2048',
    action: 'Variance flagged',
    detail: 'Detected ₹ 4,82,600 discrepancy between bank statement BS-DEC-1048 and GL 1010.',
  },
  {
    id: 'EV-303',
    timestamp: '08 Dec 2026 · 09:15 IST',
    actor: 'Meera Krishnan',
    role: 'Preparer',
    reference: 'EX-2045',
    action: 'Evidence requested',
    detail: 'Logged client document request for unmatched payout PAY-7731 (₹ 2,14,000).',
  },
  {
    id: 'EV-302',
    timestamp: '07 Dec 2026 · 17:10 IST',
    actor: 'Rohan Shah',
    role: 'Senior Reviewer',
    reference: 'EX-2041',
    action: 'Marked reviewed',
    detail: 'Verified duplicate posting on INV-8821; routed for partner approval before reversal.',
  },
  {
    id: 'EV-301',
    timestamp: '06 Dec 2026 · 15:05 IST',
    actor: 'Arjun Nair',
    role: 'Partner / Approver',
    reference: 'REC-106',
    action: 'Reconciliation verified',
    detail: 'Signed off Cedar Healthcare bank reconciliation with zero residual variance.',
  },
];
