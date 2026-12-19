/**
 * Centralized ISO-4217 currency validation, minor-unit precision formatting via Intl.NumberFormat,
 * and cross-currency exposure grouping utilities for ClientVault.
 */

const ISO_CURRENCY_RE = /^[A-Z]{3}$/;

const ZERO_DECIMAL_CURRENCIES = new Set<string>([
  'BIF',
  'CLP',
  'DJF',
  'GNF',
  'ISK',
  'JPY',
  'KMF',
  'KRW',
  'PYG',
  'RWF',
  'UGX',
  'VND',
  'VUV',
  'XAF',
  'XOF',
  'XPF',
]);

const THREE_DECIMAL_CURRENCIES = new Set<string>([
  'BHD',
  'IQD',
  'JOD',
  'KWD',
  'LYD',
  'OMR',
  'TND',
]);

const FOUR_DECIMAL_CURRENCIES = new Set<string>(['CLF', 'UYW']);

const DEPRECATED_OR_UNSUPPORTED_CODES = new Set<string>([
  'ATS',
  'BEF',
  'BYR',
  'CYP',
  'DEM',
  'EEK',
  'ESP',
  'FIM',
  'FRF',
  'GRD',
  'IEP',
  'ITL',
  'LTL',
  'LUF',
  'LVL',
  'MTL',
  'NLG',
  'PTE',
  'SIT',
  'SKK',
  'VEB',
  'VEF',
  'XTS',
  'XXX',
  'ZMK',
]);

export function getCurrencyMinorUnits(currency?: string | null): number {
  if (!currency) return 2;
  const code = currency.trim().toUpperCase();
  if (ZERO_DECIMAL_CURRENCIES.has(code)) return 0;
  if (THREE_DECIMAL_CURRENCIES.has(code)) return 3;
  if (FOUR_DECIMAL_CURRENCIES.has(code)) return 4;
  return 2;
}

export function isValidIsoCurrencyCode(code?: string | null): boolean {
  if (typeof code !== 'string') return false;
  if (!ISO_CURRENCY_RE.test(code)) return false;
  return !DEPRECATED_OR_UNSUPPORTED_CODES.has(code);
}

export function formatCurrencyAmount(
  value: number | string | null | undefined,
  currency?: string | null,
  locale?: string
): string {
  const numeric = typeof value === 'number' ? value : Number(value ?? 0);
  const safeNumber = Number.isFinite(numeric) ? numeric : 0;

  if (!currency || !isValidIsoCurrencyCode(currency)) {
    const label = typeof currency === 'string' && currency.trim() ? currency.trim() : 'UNSPECIFIED';
    return `${label} ${safeNumber.toLocaleString(locale ?? 'en-US', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 4,
    })}`;
  }

  const minorUnits = getCurrencyMinorUnits(currency);
  try {
    return new Intl.NumberFormat(locale, {
      style: 'currency',
      currency,
      minimumFractionDigits: minorUnits,
      maximumFractionDigits: minorUnits,
    }).format(safeNumber);
  } catch {
    return `${currency} ${safeNumber.toLocaleString(locale ?? 'en-US', {
      minimumFractionDigits: minorUnits,
      maximumFractionDigits: minorUnits,
    })}`;
  }
}

const MONEY_SCALE_DIGITS = 4;
const MONEY_SCALE_FACTOR = BigInt(10000);

function toScaledBigInt(value: number | string | null | undefined): bigint {
  if (value === null || value === undefined) return BigInt(0);
  const raw = typeof value === 'string' ? value.trim() : Number.isFinite(value) ? value.toFixed(MONEY_SCALE_DIGITS) : '0';
  const match = raw.match(/^([+-]?)(\d+)(?:\.(\d+))?$/);
  if (!match) {
    const parsed = Number(raw);
    if (!Number.isFinite(parsed)) return BigInt(0);
    return toScaledBigInt(parsed.toFixed(MONEY_SCALE_DIGITS));
  }
  const sign = match[1] === '-' ? BigInt(-1) : BigInt(1);
  const intPart = BigInt(match[2]);
  const fracRaw = (match[3] ?? '').padEnd(MONEY_SCALE_DIGITS + 1, '0');
  let fracPart = BigInt(fracRaw.slice(0, MONEY_SCALE_DIGITS));
  // Half-up rounding of 5th decimal digit if supplied as string
  if (fracRaw[MONEY_SCALE_DIGITS] >= '5') {
    fracPart += BigInt(1);
  }
  return sign * (intPart * MONEY_SCALE_FACTOR + fracPart);
}

function scaledBigIntToDecimalString(scaled: bigint): string {
  const neg = scaled < BigInt(0);
  const abs = neg ? -scaled : scaled;
  const intPart = abs / MONEY_SCALE_FACTOR;
  const fracPart = (abs % MONEY_SCALE_FACTOR).toString().padStart(MONEY_SCALE_DIGITS, '0');
  return `${neg ? '-' : ''}${intPart.toString()}.${fracPart}`;
}

export interface CurrencyExposureSummary {
  currency: string;
  amount: number;
  amountDecimal: string;
  formatted: string;
}

export function groupExposureByCurrency(
  items: ReadonlyArray<{ amountValue: number | string; currency: string | null | undefined }>,
  locale?: string
): CurrencyExposureSummary[] {
  const grouped = new Map<string, bigint>();

  for (const item of items) {
    const cur =
      item.currency && isValidIsoCurrencyCode(item.currency)
        ? item.currency
        : typeof item.currency === 'string' && item.currency.trim()
        ? item.currency.trim().toUpperCase()
        : 'UNSPECIFIED';
    const scaled = toScaledBigInt(item.amountValue);
    grouped.set(cur, (grouped.get(cur) ?? BigInt(0)) + scaled);
  }

  return Array.from(grouped.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([currency, scaled]) => {
      const amountDecimal = scaledBigIntToDecimalString(scaled);
      const amount = Number(amountDecimal);
      return {
        currency,
        amount,
        amountDecimal,
        formatted: formatCurrencyAmount(amountDecimal, currency, locale),
      };
    });
}
