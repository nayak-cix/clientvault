"""Centralized ISO-4217 currency metadata, precision validation, and rounding helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Literal

CurrencyStatus = Literal["active", "deprecated", "unsupported"]

DEFAULT_ROUNDING_POLICY = ROUND_HALF_UP
MAX_STORAGE_DECIMAL = Decimal("99999999999999.9999")
STORAGE_SCALE = Decimal("0.0001")
_ISO_CODE_RE = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class CurrencyInfo:
    """Authoritative ISO-4217 currency specification."""

    code: str
    minor_units: int
    display_name: str
    symbol: str
    status: CurrencyStatus = "active"

    @property
    def quantum(self) -> Decimal:
        if self.minor_units == 0:
            return Decimal("1")
        return Decimal("1").scaleb(-self.minor_units)


# Curated comprehensive ISO-4217 active registry supporting 0, 2, 3, and 4 decimal currencies.
_ACTIVE_SPEC: tuple[tuple[str, int, str, str], ...] = (
    # Major reserve & benchmark currencies
    ("USD", 2, "US Dollar", "$"),
    ("EUR", 2, "Euro", "€"),
    ("GBP", 2, "Pound Sterling", "£"),
    ("INR", 2, "Indian Rupee", "₹"),
    ("JPY", 0, "Japanese Yen", "¥"),
    ("CHF", 2, "Swiss Franc", "CHF"),
    ("CAD", 2, "Canadian Dollar", "CA$"),
    ("AUD", 2, "Australian Dollar", "A$"),
    ("NZD", 2, "New Zealand Dollar", "NZ$"),
    ("SGD", 2, "Singapore Dollar", "S$"),
    ("HKD", 2, "Hong Kong Dollar", "HK$"),
    ("CNY", 2, "Chinese Yuan Renminbi", "¥"),
    # 3-decimal (1000 minor units) currencies
    ("KWD", 3, "Kuwaiti Dinar", "KWD"),
    ("BHD", 3, "Bahraini Dinar", "BHD"),
    ("OMR", 3, "Omani Rial", "OMR"),
    ("JOD", 3, "Jordanian Dinar", "JOD"),
    ("TND", 3, "Tunisian Dinar", "TND"),
    ("LYD", 3, "Libyan Dinar", "LYD"),
    ("IQD", 3, "Iraqi Dinar", "IQD"),
    # 0-decimal currencies
    ("KRW", 0, "South Korean Won", "₩"),
    ("VND", 0, "Vietnamese Dong", "₫"),
    ("CLP", 0, "Chilean Peso", "CLP"),
    ("ISK", 0, "Icelandic Krona", "ISK"),
    ("PYG", 0, "Paraguayan Guarani", "PYG"),
    ("UGX", 0, "Ugandan Shilling", "UGX"),
    ("RWF", 0, "Rwandan Franc", "RWF"),
    ("BIF", 0, "Burundian Franc", "BIF"),
    ("DJF", 0, "Djiboutian Franc", "DJF"),
    ("GNF", 0, "Guinean Franc", "GNF"),
    ("KMF", 0, "Comorian Franc", "KMF"),
    ("VUV", 0, "Vanuatu Vatu", "VUV"),
    ("XAF", 0, "CFA Franc BEAC", "XAF"),
    ("XOF", 0, "CFA Franc BCEAO", "XOF"),
    ("XPF", 0, "CFP Franc", "XPF"),
    # 4-decimal currencies
    ("CLF", 4, "Unidad de Fomento", "CLF"),
    ("UYW", 4, "Unidad Previsional", "UYW"),
    # Additional widely traded global 2-decimal ISO-4217 currencies
    ("AED", 2, "UAE Dirham", "AED"),
    ("SAR", 2, "Saudi Riyal", "SAR"),
    ("QAR", 2, "Qatari Riyal", "QAR"),
    ("SEK", 2, "Swedish Krona", "SEK"),
    ("NOK", 2, "Norwegian Krone", "NOK"),
    ("DKK", 2, "Danish Krone", "DKK"),
    ("PLN", 2, "Polish Zloty", "PLN"),
    ("CZK", 2, "Czech Koruna", "CZK"),
    ("HUF", 2, "Hungarian Forint", "HUF"),
    ("RON", 2, "Romanian Leu", "RON"),
    ("BGN", 2, "Bulgarian Lev", "BGN"),
    ("TRY", 2, "Turkish Lira", "TRY"),
    ("ILS", 2, "Israeli New Shekel", "₪"),
    ("ZAR", 2, "South African Rand", "ZAR"),
    ("EGP", 2, "Egyptian Pound", "EGP"),
    ("MAD", 2, "Moroccan Dirham", "MAD"),
    ("NGN", 2, "Nigerian Naira", "NGN"),
    ("KES", 2, "Kenyan Shilling", "KES"),
    ("GHS", 2, "Ghanaian Cedi", "GHS"),
    ("BRL", 2, "Brazilian Real", "R$"),
    ("MXN", 2, "Mexican Peso", "MX$"),
    ("ARS", 2, "Argentine Peso", "ARS"),
    ("COP", 2, "Colombian Peso", "COP"),
    ("PEN", 2, "Peruvian Sol", "PEN"),
    ("UYU", 2, "Uruguayan Peso", "UYU"),
    ("IDR", 2, "Indonesian Rupiah", "IDR"),
    ("MYR", 2, "Malaysian Ringgit", "MYR"),
    ("THB", 2, "Thai Baht", "฿"),
    ("PHP", 2, "Philippine Peso", "₱"),
    ("TWD", 2, "New Taiwan Dollar", "NT$"),
    ("PKR", 2, "Pakistani Rupee", "PKR"),
    ("BDT", 2, "Bangladeshi Taka", "BDT"),
    ("LKR", 2, "Sri Lankan Rupee", "LKR"),
    ("NPR", 2, "Nepalese Rupee", "NPR"),
    ("MUR", 2, "Mauritian Rupee", "MUR"),
    # Modern ISO-4217 replacements referenced by deprecated codes (FX-AUD-008)
    ("BYN", 2, "Belarusian Ruble", "BYN"),
    ("MRU", 2, "Mauritanian Ouguiya", "MRU"),
    ("RUB", 2, "Russian Ruble", "RUB"),
    ("STN", 2, "Sao Tome and Principe Dobra", "STN"),
    ("VES", 2, "Venezuelan Bolivar Soberano", "VES"),
    ("ZMW", 2, "Zambian Kwacha", "ZMW"),
)

_DEPRECATED_SPEC: dict[str, tuple[int, str]] = {
    "ATS": (2, "Austrian Schilling (replaced by EUR)"),
    "BEF": (0, "Belgian Franc (replaced by EUR)"),
    "BYR": (0, "Belarusian Ruble (replaced by BYN)"),
    "CYP": (2, "Cypriot Pound (replaced by EUR)"),
    "DEM": (2, "Deutsche Mark (replaced by EUR)"),
    "EEK": (2, "Estonian Kroon (replaced by EUR)"),
    "ESP": (0, "Spanish Peseta (replaced by EUR)"),
    "FIM": (2, "Finnish Markka (replaced by EUR)"),
    "FRF": (2, "French Franc (replaced by EUR)"),
    "GRD": (2, "Greek Drachma (replaced by EUR)"),
    "HRK": (2, "Croatian Kuna (replaced by EUR)"),
    "IEP": (2, "Irish Pound (replaced by EUR)"),
    "ITL": (0, "Italian Lira (replaced by EUR)"),
    "LTL": (2, "Lithuanian Litas (replaced by EUR)"),
    "LUF": (0, "Luxembourg Franc (replaced by EUR)"),
    "LVL": (2, "Latvian Lats (replaced by EUR)"),
    "MRO": (2, "Mauritanian Ouguiya (replaced by MRU)"),
    "MTL": (2, "Maltese Lira (replaced by EUR)"),
    "NLG": (2, "Dutch Guilder (replaced by EUR)"),
    "PTE": (0, "Portuguese Escudo (replaced by EUR)"),
    "ROL": (2, "Romanian Leu pre-2005 (replaced by RON)"),
    "RUR": (2, "Russian Ruble pre-1998 (replaced by RUB)"),
    "SIT": (2, "Slovenian Tolar (replaced by EUR)"),
    "SKK": (2, "Slovak Koruna (replaced by EUR)"),
    "STD": (2, "Sao Tome Dobra pre-2018 (replaced by STN)"),
    "TRL": (0, "Turkish Lira pre-2005 (replaced by TRY)"),
    "VEB": (2, "Venezuelan Bolivar pre-2008"),
    "VEF": (2, "Venezuelan Bolivar Fuerte (replaced by VES)"),
    "ZMK": (2, "Zambian Kwacha pre-2013 (replaced by ZMW)"),
    "ZWD": (2, "Zimbabwean Dollar (obsolete)"),
}

_UNSUPPORTED_PSEUDO_CODES: dict[str, str] = {
    "XXX": "ISO-4217 'No currency' code cannot be used for monetary records",
    "XTS": "ISO-4217 testing pseudo-code is prohibited in financial records",
    "XAU": "Precious metal unit XAU is unsupported",
    "XAG": "Precious metal unit XAG is unsupported",
    "XPT": "Precious metal unit XPT is unsupported",
    "XPD": "Precious metal unit XPD is unsupported",
}

CURRENCY_REGISTRY: dict[str, CurrencyInfo] = {
    code: CurrencyInfo(code=code, minor_units=units, display_name=name, symbol=sym, status="active")
    for code, units, name, sym in _ACTIVE_SPEC
}
for _code, (_units, _name) in _DEPRECATED_SPEC.items():
    CURRENCY_REGISTRY[_code] = CurrencyInfo(
        code=_code, minor_units=_units, display_name=_name, symbol=_code, status="deprecated"
    )
for _code, _desc in _UNSUPPORTED_PSEUDO_CODES.items():
    CURRENCY_REGISTRY[_code] = CurrencyInfo(
        code=_code, minor_units=2, display_name=_desc, symbol=_code, status="unsupported"
    )

ACTIVE_CURRENCY_CODES: tuple[str, ...] = tuple(sorted(c for c, i in CURRENCY_REGISTRY.items() if i.status == "active"))
ACTIVE_CURRENCY_ALTERNATION: str = "|".join(ACTIVE_CURRENCY_CODES)


def validate_currency_code(code: str, *, allow_deprecated: bool = False) -> CurrencyInfo:
    """Validate an ISO-4217 currency code strictly against the centralized registry."""
    if not isinstance(code, str) or not _ISO_CODE_RE.fullmatch(code):
        raise ValueError("Currency must be a 3-letter uppercase ISO-4217 code (e.g., USD, EUR, JPY, KWD)")
    info = CURRENCY_REGISTRY.get(code)
    if info is None:
        raise ValueError(f"Unsupported ISO-4217 currency code '{code}'")
    if info.status == "deprecated" and not allow_deprecated:
        raise ValueError(f"Deprecated ISO-4217 currency '{code}' ({info.display_name}) is not permitted")
    if info.status == "unsupported":
        raise ValueError(info.display_name)
    return info


def get_currency_info(code: str | None) -> CurrencyInfo | None:
    """Look up currency metadata without raising, returning None for unknown/missing codes."""
    if not code:
        return None
    return CURRENCY_REGISTRY.get(code.strip().upper())


def currency_minor_units(code: str | None) -> int:
    """Return minor-unit decimal places (0, 2, 3, or 4) for an ISO currency."""
    info = get_currency_info(code)
    if info is not None and info.status == "active":
        return info.minor_units
    return 2


def currency_quantum(code: str | None) -> Decimal:
    """Return the minimum monetary step Decimal (e.g., 1 for JPY, 0.01 for USD, 0.001 for KWD)."""
    units = currency_minor_units(code)
    return Decimal("1") if units == 0 else Decimal("1").scaleb(-units)


def currency_reconciliation_tolerance(code: str | None) -> Decimal:
    """Return currency-aware deterministic arithmetic rounding tolerance.

    0-decimal currencies (e.g., JPY) enforce exact 0 integer tolerance.
    2/3/4-decimal currencies allow at most 1 minor unit for tax/line rounding.
    """
    units = currency_minor_units(code)
    if units == 0:
        return Decimal("0")
    return currency_quantum(code).quantize(STORAGE_SCALE)


def validate_monetary_precision(
    amount: Decimal,
    currency: str | None,
    *,
    field_name: str = "amount",
) -> Decimal:
    """Ensure finite Decimal fits NUMERIC(18,4) and has no non-zero fractional sub-minor digits."""
    try:
        dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"{field_name} must be a valid finite decimal number") from exc
    if not dec.is_finite():
        raise ValueError(f"{field_name} must be finite")
    if abs(dec) > MAX_STORAGE_DECIMAL:
        raise ValueError(f"{field_name} exceeds maximum precision NUMERIC(18, 4)")

    units = currency_minor_units(currency)
    quantum = Decimal("1") if units == 0 else Decimal("1").scaleb(-units)
    # Check modulo against quantum so storage-padded trailing zeroes (e.g. 100.0000 JPY) remain valid
    # while true fractional excess (e.g. 100.50 JPY or 10.123 USD or 10.1234 KWD) is rejected.
    if (abs(dec) % quantum) != Decimal("0"):
        raise ValueError(
            f"{field_name} ({dec}) exceeds {units} decimal place(s) allowed for currency '{currency or 'DEFAULT'}'"
        )
    return dec.quantize(STORAGE_SCALE, rounding=DEFAULT_ROUNDING_POLICY)


def has_valid_minor_unit_precision(amount: Decimal, currency: str | None) -> bool:
    """Non-throwing precision predicate used by document extraction validation."""
    if not amount.is_finite() or abs(amount) > MAX_STORAGE_DECIMAL:
        return False
    quantum = currency_quantum(currency)
    return (abs(amount) % quantum) == Decimal("0")


def quantize_for_currency(
    amount: Decimal,
    currency: str | None,
    *,
    rounding: str = DEFAULT_ROUNDING_POLICY,
) -> Decimal:
    """Round an amount to the target currency minor unit (e.g. at FX conversion boundary), stored in 4dp scale."""
    quantum = currency_quantum(currency)
    rounded = amount.quantize(quantum, rounding=rounding)
    scaled = rounded.quantize(STORAGE_SCALE, rounding=rounding)
    return Decimal("0.0000") if scaled == Decimal("0") else scaled


def list_supported_currencies() -> list[CurrencyInfo]:
    """Return all active ISO-4217 currencies sorted deterministically by code."""
    return [CURRENCY_REGISTRY[c] for c in ACTIVE_CURRENCY_CODES]


def group_amounts_by_currency(
    items: list[tuple[str, Decimal]] | tuple[tuple[str, Decimal], ...],
) -> dict[str, Decimal]:
    """Aggregate monetary Decimal amounts strictly per ISO-4217 currency code without cross-currency mixing."""
    totals: dict[str, Decimal] = {}
    for currency_code, amount in items:
        code = str(currency_code).strip().upper()
        totals[code] = totals.get(code, Decimal("0.0000")) + amount
    return {code: totals[code] for code in sorted(totals)}
