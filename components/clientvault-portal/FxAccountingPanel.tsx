'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import styles from './portal.module.css';
import {
  ApiEntityFxPolicy,
  ApiJournalEntry,
  fetchEffectiveFxPolicy,
  fetchJournals,
  formatApiError,
  runFxRevaluation,
  runPresentationTranslation,
} from '@/lib/api';
import { formatCurrencyAmount } from '@/lib/currency';

export interface FxClientOption {
  id: string;
  name: string;
}

export interface FxPeriodOption {
  id: string;
  client_id: string;
  period_code: string;
  period_name: string;
}

export interface FxAccountingPanelProps {
  mode: 'live' | 'demo';
  clients: FxClientOption[];
  periods: FxPeriodOption[];
}

export default function FxAccountingPanel({
  mode,
  clients,
  periods,
}: FxAccountingPanelProps) {
  const [selectedClientId, setSelectedClientId] = useState<string>(clients[0]?.id ?? '');
  const [selectedPeriodId, setSelectedPeriodId] = useState<string>('');
  const [presentationCurrency, setPresentationCurrency] = useState<string>('');
  const [incomeExpenseMethod, setIncomeExpenseMethod] = useState<'transaction_date' | 'period_average'>('transaction_date');
  const [rateSource, setRateSource] = useState<string>('');

  const [policy, setPolicy] = useState<ApiEntityFxPolicy | null>(null);
  const [journals, setJournals] = useState<ApiJournalEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<Record<string, unknown> | null>(null);

  const clientPeriods = useMemo(
    () => periods.filter((p) => !selectedClientId || p.client_id === selectedClientId),
    [periods, selectedClientId]
  );

  useEffect(() => {
    if (!selectedClientId && clients.length > 0) {
      setSelectedClientId(clients[0].id);
    }
  }, [clients, selectedClientId]);

  useEffect(() => {
    if (clientPeriods.length > 0 && !clientPeriods.some((p) => p.id === selectedPeriodId)) {
      setSelectedPeriodId(clientPeriods[0].id);
    }
  }, [clientPeriods, selectedPeriodId]);

  const loadFxState = useCallback(async () => {
    if (mode !== 'live' || !selectedClientId) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const [effectivePolicy, journalRows] = await Promise.all([
        fetchEffectiveFxPolicy(selectedClientId),
        fetchJournals({
          client_id: selectedClientId,
          period_id: selectedPeriodId || undefined,
        }),
      ]);
      setPolicy(effectivePolicy);
      setIncomeExpenseMethod(effectivePolicy.income_expense_translation_method);
      setJournals(journalRows);
    } catch (err) {
      setErrorMsg(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [mode, selectedClientId, selectedPeriodId]);

  useEffect(() => {
    if (mode === 'live' && selectedClientId) {
      void loadFxState();
    }
  }, [mode, selectedClientId, selectedPeriodId, loadFxState]);

  async function handleRunRevaluation() {
    if (!selectedClientId || !selectedPeriodId) return;
    setActionBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await runFxRevaluation({
        client_id: selectedClientId,
        period_id: selectedPeriodId,
        rate_source: rateSource.trim() || undefined,
      });
      setLastResult(res);
      setStatusMsg('Period-end FX revaluation request completed. Review and maker-checker approval remain mandatory before posting.');
      await loadFxState();
    } catch (err) {
      setErrorMsg(formatApiError(err));
    } finally {
      setActionBusy(false);
    }
  }

  async function handleRunTranslation() {
    if (!selectedClientId || !selectedPeriodId) return;
    setActionBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const trimmedCurrency = presentationCurrency.trim().toUpperCase();
      const res = await runPresentationTranslation({
        client_id: selectedClientId,
        period_id: selectedPeriodId,
        presentation_currency: trimmedCurrency || undefined,
        income_expense_method: incomeExpenseMethod,
        rate_source: rateSource.trim() || undefined,
      });
      setLastResult(res);
      setStatusMsg('Presentation-currency translation snapshot generated without mutating functional-currency ledger balances.');
    } catch (err) {
      setErrorMsg(formatApiError(err));
    } finally {
      setActionBusy(false);
    }
  }

  if (mode !== 'live') {
    return (
      <section className={styles.aiSectionStack} aria-label="FX and Functional-Currency Journals">
        <div className={styles.aiGuardBanner}>
          Demonstration mode active — sign in to a live firm session to inspect entity IAS 21 FX policies, functional-currency double-entry journals, period-end revaluations, and presentation-currency translation snapshots. No FX balances or rates are fabricated in demo mode.
        </div>
      </section>
    );
  }

  return (
    <section className={styles.aiSectionStack} aria-label="FX and Functional-Currency Journals">
      <div className={styles.aiCard}>
        <div className={styles.aiCardHeader}>
          <div>
            <h2>IAS 21 FX Policy &amp; Functional-Currency Controls</h2>
            <p className={styles.aiSummary}>
              Entity-level functional currency governance, double-entry journals, monetary revaluation, and non-mutating presentation translation.
            </p>
          </div>
          <button
            type="button"
            className={styles.btnSecondary}
            disabled={loading || actionBusy || !selectedClientId}
            onClick={() => void loadFxState()}
          >
            {loading ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>

        <div className={styles.aiFormGrid}>
          <label className={styles.aiField}>
            <span>Client entity</span>
            <select
              className={styles.controlField}
              value={selectedClientId}
              onChange={(e) => setSelectedClientId(e.target.value)}
            >
              {clients.length === 0 && <option value="">No authorized clients</option>}
              {clients.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          <label className={styles.aiField}>
            <span>Accounting period</span>
            <select
              className={styles.controlField}
              value={selectedPeriodId}
              onChange={(e) => setSelectedPeriodId(e.target.value)}
            >
              {clientPeriods.length === 0 && <option value="">No periods</option>}
              {clientPeriods.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.period_code} — {p.period_name}
                </option>
              ))}
            </select>
          </label>
          <label className={styles.aiField}>
            <span>Rate source (optional)</span>
            <input
              type="text"
              className={styles.controlField}
              placeholder="Policy default"
              value={rateSource}
              onChange={(e) => setRateSource(e.target.value)}
            />
          </label>
          <label className={styles.aiField}>
            <span>Presentation currency (ISO-4217)</span>
            <input
              type="text"
              maxLength={3}
              className={styles.controlField}
              placeholder="Firm base currency"
              value={presentationCurrency}
              onChange={(e) => setPresentationCurrency(e.target.value.toUpperCase())}
            />
          </label>
        </div>

        {errorMsg && (
          <div className={styles.aiBannerError} role="alert">
            {errorMsg}
          </div>
        )}
        {statusMsg && (
          <div className={styles.aiBannerOk} role="status">
            {statusMsg}
          </div>
        )}

        {policy && (
          <div className={styles.drawerContextGrid} aria-label="Effective FX policy">
            <div className={styles.aiFactBox}>
              <span>Reversal policy</span>
              <strong>{policy.revaluation_reversal_policy}</strong>
            </div>
            <div className={styles.aiFactBox}>
              <span>Staleness SLA (Spot / Closing)</span>
              <strong>
                {policy.spot_rate_max_age_hours}h / {policy.closing_rate_max_age_hours}h
              </strong>
            </div>
            <div className={styles.aiFactBox}>
              <span>Approval / Close gate</span>
              <strong>
                {policy.auto_post_requires_approval ? 'Maker-checker required' : 'Policy override'} ·{' '}
                {policy.require_revaluation_before_close ? 'Close gated' : 'Optional gate'}
              </strong>
            </div>
            <div className={styles.aiFactBox}>
              <span>Rounding / Hyperinflation</span>
              <strong>
                {policy.rounding_policy} · {policy.hyperinflation_flag ? 'BLOCKED (IAS 29)' : 'Standard'}
              </strong>
            </div>
          </div>
        )}

        <div className={styles.aiInlineActions}>
          <label className={styles.aiField}>
            <span>I&amp;E translation method</span>
            <select
              className={styles.controlField}
              value={incomeExpenseMethod}
              onChange={(e) =>
                setIncomeExpenseMethod(
                  e.target.value === 'period_average' ? 'period_average' : 'transaction_date'
                )
              }
            >
              <option value="transaction_date">Transaction-date spot rate</option>
              <option value="period_average">Period average rate</option>
            </select>
          </label>
          <button
            type="button"
            className={styles.btnPrimary}
            disabled={actionBusy || !selectedClientId || !selectedPeriodId}
            onClick={() => void handleRunRevaluation()}
          >
            Run Period-End Revaluation
          </button>
          <button
            type="button"
            className={styles.btnSecondary}
            disabled={actionBusy || !selectedClientId || !selectedPeriodId}
            onClick={() => void handleRunTranslation()}
          >
            Generate Translation Snapshot
          </button>
        </div>

        {lastResult && (
          <pre className={styles.aiCodeBox} aria-label="Latest FX run response">
            {JSON.stringify(lastResult, null, 2)}
          </pre>
        )}
      </div>

      <div className={styles.aiCard}>
        <div className={styles.aiCardHeader}>
          <h3>Functional-Currency Journal Entries ({journals.length})</h3>
        </div>
        {journals.length === 0 ? (
          <div className={styles.emptyInline}>
            {loading ? 'Loading journal entries…' : 'No journal entries found for the selected client and period.'}
          </div>
        ) : (
          <div className={styles.tableScroll}>
            <table className={styles.panelTable}>
              <thead>
                <tr>
                  <th>Reference</th>
                  <th>Date</th>
                  <th>Kind</th>
                  <th>Status</th>
                  <th>Functional Debit</th>
                  <th>Functional Credit</th>
                  <th>Controls</th>
                </tr>
              </thead>
              <tbody>
                {journals.map((je) => (
                  <tr key={je.id}>
                    <td className={styles.aiMono}>{je.journal_ref}</td>
                    <td>{je.entry_date}</td>
                    <td>{je.entry_kind}</td>
                    <td>{je.status}</td>
                    <td className={styles.aiMono}>
                      {formatCurrencyAmount(je.total_functional_debit, je.functional_currency)}
                    </td>
                    <td className={styles.aiMono}>
                      {formatCurrencyAmount(je.total_functional_credit, je.functional_currency)}
                    </td>
                    <td>
                      {je.requires_approval ? 'SoD approval' : 'Standard'}
                      {je.is_legacy_single_sided ? ' · Legacy single-sided' : ''}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
