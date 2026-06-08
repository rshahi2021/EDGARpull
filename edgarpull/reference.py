"""SEC CMBS asset-level reference data.

Two things live here:

1. Curated field maps that promote the most-queried elements of the SEC
   Regulation AB II "Commercial Mortgages" (CMBS) asset data file into clean,
   typed columns. The parser ALSO captures every raw leaf element into a JSON
   blob, so the curated map is an analyst convenience, not a bottleneck: if a
   given filing names a field slightly differently, the value is still stored
   and queryable via the raw JSON.

2. Code lookups (property type, payment/delinquency status, etc.). These follow
   the SEC schema / CREFC Investor Reporting Package conventions. Every lookup
   falls back to returning the raw code unchanged, so a label is only ever
   applied when we are confident — we never silently mislabel.

Field map entries are ``(xml_localname, column_name, type)`` where type is one
of: text, int, num, date, pct, bool. ``num``/``pct`` are stored as DOUBLE,
``date`` as DATE, ``int`` as BIGINT, ``bool`` as BOOLEAN.

Element names are matched case-insensitively and namespace-agnostically by the
parser, which makes the map resilient to the namespace-prefix and casing
variation seen across CMBS shelves.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

FieldSpec = Tuple[str, str, str]

# ---------------------------------------------------------------------------
# Loan-level (the <asset> grain). Covers identity, origination terms, the
# securitisation snapshot, and the monthly reporting-period values that make a
# loan a time series.
# ---------------------------------------------------------------------------
LOAN_FIELDS: List[FieldSpec] = [
    # Identity & reporting window
    ("assetTypeNumber",                                  "asset_type_number",            "text"),
    ("assetNumber",                                      "loan_number",                  "text"),
    ("reportingPeriodBeginningDate",                     "report_period_begin",          "date"),
    ("reportingPeriodEndDate",                           "report_period_end",            "date"),
    ("originatorName",                                   "originator_name",              "text"),
    ("originationDate",                                  "origination_date",             "date"),

    # Origination / securitisation terms
    ("originalLoanAmount",                               "original_balance",             "num"),
    ("originalTermLoanNumber",                           "original_term_months",         "int"),
    ("maturityDate",                                     "maturity_date",                "date"),
    ("originalInterestRatePercentage",                   "original_rate",                "pct"),
    ("interestRateSecuritizationPercentage",             "rate_at_securitization",       "pct"),
    ("originalInterestRateTypeCode",                     "rate_type_code",               "text"),
    ("interestAccrualMethodCode",                        "accrual_method_code",          "text"),
    ("originalInterestOnlyTermNumber",                   "original_io_term_months",      "int"),
    ("originalAmortizationTermNumber",                   "original_amort_term_months",   "int"),
    ("firstLoanPaymentDueDate",                          "first_payment_date",           "date"),
    ("lienPositionSecuritizationCode",                   "lien_position_code",           "text"),
    ("loanStructureCode",                                "loan_structure_code",          "text"),
    ("paymentTypeCode",                                  "payment_type_code",            "text"),
    ("periodicPrincipalAndInterestPaymentSecuritizationAmount", "scheduled_pi_payment",  "num"),
    ("scheduledPrincipalBalanceSecuritizationAmount",    "balance_at_securitization",    "num"),
    ("paymentFrequencyCode",                             "payment_frequency_code",       "text"),
    ("numberPropertiesSecuritizationNumber",             "num_properties_at_secur",      "int"),
    ("numberProperties",                                 "num_properties",               "int"),
    ("graceDaysAllowedNumber",                           "grace_days",                   "int"),

    # Reporting-period (monthly) snapshot
    ("reportPeriodBeginningScheduleLoanBalanceAmount",   "begin_scheduled_balance",      "num"),
    ("reportPeriodEndActualBalanceAmount",               "end_actual_balance",           "num"),
    ("reportPeriodEndScheduledLoanBalanceAmount",        "end_scheduled_balance",        "num"),
    ("totalScheduledPrincipalInterestDueAmount",         "total_pi_due",                 "num"),
    ("reportPeriodInterestRatePercentage",               "report_period_rate",           "pct"),
    ("servicerTrusteeFeeRatePercentage",                 "servicer_trustee_fee_rate",    "pct"),
    ("scheduledInterestAmount",                          "scheduled_interest",           "num"),
    ("scheduledPrincipalAmount",                         "scheduled_principal",          "num"),
    ("unscheduledPrincipalCollectionsAmount",            "unscheduled_principal",        "num"),
    ("paidThroughDate",                                  "paid_through_date",            "date"),
    ("nextPaymentDueDate",                               "next_payment_due_date",        "date"),
    ("paymentStatusLoanCode",                            "payment_status_code",          "text"),
    ("servicingAdvanceMethodCode",                       "servicing_advance_method_code","text"),
    ("nonRecoverabilityIndicator",                       "non_recoverability_ind",       "bool"),
    ("totalPrincipalInterestAdvanceOutstandingAmount",   "pi_advances_outstanding",      "num"),
    ("otherExpenseAdvanceOutstandingAmount",             "other_advances_outstanding",   "num"),

    # Flags
    ("interestOnlyIndicator",                            "interest_only_ind",            "bool"),
    ("balloonIndicator",                                 "balloon_ind",                  "bool"),
    ("modifiedIndicator",                                "modified_ind",                 "bool"),
    ("prepaymentPremiumIndicator",                       "prepay_premium_ind",           "bool"),
    ("negativeAmortizationIndicator",                    "neg_amort_ind",                "bool"),
]

# ---------------------------------------------------------------------------
# Property-level (the repeating <property> grain within a loan). A single loan
# may be secured by many properties (cross-collateralised portfolios), so this
# is a one-to-many child of the loan.
# ---------------------------------------------------------------------------
PROPERTY_FIELDS: List[FieldSpec] = [
    # Location (the backbone of city/state/county aggregation)
    ("propertyName",                                     "property_name",                "text"),
    ("propertyAddress",                                  "address",                      "text"),
    ("propertyCity",                                     "city",                         "text"),
    ("propertyState",                                    "state",                        "text"),
    ("propertyZip",                                      "zip",                          "text"),
    ("propertyCounty",                                   "county",                       "text"),

    # Physical characteristics
    ("propertyTypeCode",                                 "property_type_code",           "text"),
    ("netRentableSquareFeetSecuritizationNumber",        "sqft_at_securitization",       "num"),
    ("netRentableSquareFeetNumber",                      "sqft",                         "num"),
    ("unitsBedsRoomsSecuritizationNumber",               "units_at_securitization",      "num"),
    ("unitsBedsRoomsNumber",                             "units",                        "num"),
    ("yearBuiltNumber",                                  "year_built",                   "int"),
    ("yearLastRenovated",                                "year_renovated",               "int"),

    # Valuation
    ("valuationSecuritizationAmount",                    "value_at_securitization",      "num"),
    ("valuationSourceSecuritizationCode",                "value_source_secur_code",      "text"),
    ("valuationSecuritizationDate",                      "value_secur_date",             "date"),
    ("mostRecentValuationAmount",                        "value_most_recent",            "num"),
    ("mostRecentValuationDate",                          "value_most_recent_date",       "date"),
    ("mostRecentValuationSourceCode",                    "value_most_recent_code",       "text"),

    # Occupancy
    ("physicalOccupancySecuritizationPercentage",        "occupancy_at_securitization",  "pct"),
    ("mostRecentPhysicalOccupancyPercentage",            "occupancy_most_recent",        "pct"),
    ("propertyStatusCode",                               "property_status_code",         "text"),
    ("defeasedStatusCode",                               "defeased_status_code",         "text"),

    # Income / cash flow / coverage
    ("revenueSecuritizationAmount",                      "revenue_at_securitization",    "num"),
    ("operatingExpensesSecuritizationAmount",            "opex_at_securitization",       "num"),
    ("netOperatingIncomeSecuritizationAmount",           "noi_at_securitization",        "num"),
    ("netCashFlowSecuritizationAmount",                  "ncf_at_securitization",        "num"),
    ("mostRecentNetOperatingIncomeAmount",               "noi_most_recent",              "num"),
    ("mostRecentNetCashFlowAmount",                      "ncf_most_recent",              "num"),
    ("debtServiceCoverageSecuritizationNetOperatingIncomePercentage", "dscr_noi_at_secur", "num"),
    ("debtServiceCoverageNetCashFlowSecuritizationPercentage",        "dscr_ncf_at_secur", "num"),
    ("mostRecentDebtServiceCoverageNetOperatingIncomePercentage",     "dscr_noi_recent",  "num"),
    ("mostRecentDebtServiceCoverageNetCashFlowPercentage",            "dscr_ncf_recent",  "num"),

    # Allocation of the loan across its properties
    ("allocatedPercentageOfPrincipalBalance",            "allocated_pct_of_balance",     "pct"),
]


def _columns(fields: List[FieldSpec]) -> List[Tuple[str, str]]:
    """Return ``[(column, sql_type)]`` for a field map (dedupe by column)."""
    sql_type = {
        "text": "VARCHAR",
        "int": "BIGINT",
        "num": "DOUBLE",
        "pct": "DOUBLE",
        "date": "DATE",
        "bool": "BOOLEAN",
    }
    seen: Dict[str, str] = {}
    out: List[Tuple[str, str]] = []
    for _xml, col, typ in fields:
        if col in seen:
            continue
        seen[col] = typ
        out.append((col, sql_type[typ]))
    return out


LOAN_COLUMNS = _columns(LOAN_FIELDS)
PROPERTY_COLUMNS = _columns(PROPERTY_FIELDS)

# Lookup: lowercased xml localname -> (column, type), for the parser.
LOAN_BY_XML = {x.lower(): (c, t) for x, c, t in LOAN_FIELDS}
PROPERTY_BY_XML = {x.lower(): (c, t) for x, c, t in PROPERTY_FIELDS}


# ---------------------------------------------------------------------------
# Code lookups. Each returns the raw code unchanged when unmapped.
# ---------------------------------------------------------------------------
PROPERTY_TYPE_CODES: Dict[str, str] = {
    "MF": "Multifamily",
    "RT": "Retail",
    "HC": "Health Care",
    "IN": "Industrial",
    "WH": "Warehouse",
    "MH": "Manufactured Housing",
    "OF": "Office",
    "MU": "Mixed Use",
    "LO": "Lodging",
    "SS": "Self Storage",
    "98": "Other",
    "99": "Unknown",
}

# CREFC Investor Reporting Package loan payment / delinquency status.
PAYMENT_STATUS_CODES: Dict[str, str] = {
    "0": "Current",
    "1": "30-59 days delinquent",
    "2": "60-89 days delinquent",
    "3": "90+ days delinquent",
    "4": "Performing matured balloon",
    "5": "Non-performing matured balloon",
    "A": "Late, within grace period or not yet due",
    "B": "Late, less than 30 days",
}

PROPERTY_STATUS_CODES: Dict[str, str] = {
    "1": "In foreclosure",
    "2": "REO",
    "3": "Defeased",
    "4": "Partial release",
    "5": "Substituted",
    "6": "Same as at securitization",
}

RATE_TYPE_CODES: Dict[str, str] = {
    "1": "Fixed",
    "2": "ARM (adjustable)",
    "3": "Step",
    "4": "Other",
}


def describe(table: Dict[str, str], code) -> str:
    """Map a code to its label, falling back to the raw code if unknown."""
    if code is None:
        return ""
    key = str(code).strip()
    return table.get(key, table.get(key.upper(), key))
