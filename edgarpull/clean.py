"""Cleaning: de-duplication, geographic normalisation, and error scrubbing.

All operations are **idempotent** (safe to re-run every update) and
**non-destructive**: the as-filed values are always preserved in each row's
``raw`` JSON. We only normalise the curated query columns so that aggregations
behave sensibly.

Steps
-----
1. ``mark_superseded`` - a deal files the *same* reporting period more than once
   only via amendments/restatements/re-files. We keep the newest (amendment >
   original, later filing date wins) and flag the rest ``superseded`` so the
   ``*_latest`` views and clean aggregations ignore them. Different reporting
   periods are NOT duplicates - they are the intended monthly time series.
2. ``normalize_geography`` - upper-case/standardise state to 2-letter codes,
   title-case city/county, reduce ZIP to 5 digits.
3. ``scrub_outliers`` - null out impossible values (occupancy outside 0-100,
   negative areas, absurd years/dates) so they don't poison aggregates.
"""
from __future__ import annotations

import logging
from typing import Dict

import duckdb

log = logging.getLogger("edgarpull.clean")

# Full US state/territory names + abbreviations -> 2-letter code.
_STATE_NAME_TO_CODE = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR",
    "CALIFORNIA": "CA", "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE",
    "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID",
    "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS",
    "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK",
    "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI",
    "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX",
    "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
    "DISTRICT OF COLUMBIA": "DC", "PUERTO RICO": "PR", "GUAM": "GU",
    "VIRGIN ISLANDS": "VI", "AMERICAN SAMOA": "AS", "NORTHERN MARIANA ISLANDS": "MP",
}


def _titlecase_sql(col: str) -> str:
    """A pure-SQL title-case: collapse whitespace, capitalise each word.

    Done in SQL (rather than a Python UDF) so cleaning needs no extra
    dependencies and runs identically everywhere DuckDB does.
    """
    return (
        "NULLIF(list_aggr(list_transform("
        "string_split(regexp_replace(trim(" + col + r"), '\s+', ' ', 'g'), ' '), "
        "x -> upper(left(x, 1)) || lower(x[2:])), 'string_agg', ' '), '')"
    )


def mark_superseded(con: duckdb.DuckDBPyConnection) -> int:
    """Flag older duplicate filings for the same (deal, reporting period)."""
    con.execute("UPDATE filings SET superseded = FALSE;")
    con.execute(
        """
        WITH ranked AS (
          SELECT accession, ROW_NUMBER() OVER (
            PARTITION BY cik, reporting_period_end
            ORDER BY is_amendment DESC, filing_date DESC, ingested_at DESC
          ) AS rn
          FROM filings
          WHERE reporting_period_end IS NOT NULL
        )
        UPDATE filings SET superseded = TRUE
        WHERE accession IN (SELECT accession FROM ranked WHERE rn > 1);
        """
    )
    return con.execute("SELECT COUNT(*) FROM filings WHERE superseded").fetchone()[0]


def normalize_geography(con: duckdb.DuckDBPyConnection) -> None:
    # Seed a temp lookup of full state names -> 2-letter codes.
    con.execute("CREATE OR REPLACE TEMP TABLE _state_map (k VARCHAR, code VARCHAR);")
    con.executemany("INSERT INTO _state_map VALUES (?, ?);", list(_STATE_NAME_TO_CODE.items()))
    con.execute(
        rf"""
        UPDATE properties SET
          city   = {_titlecase_sql('city')},
          county = {_titlecase_sql('county')},
          zip    = NULLIF(left(regexp_replace(trim(COALESCE(zip, '')), '[^0-9]', '', 'g'), 5), ''),
          state  = COALESCE(
                     (SELECT code FROM _state_map m
                      WHERE m.k = upper(regexp_replace(trim(state), '\s+', ' ', 'g'))),
                     NULLIF(upper(left(regexp_replace(trim(COALESCE(state, '')), '[^A-Za-z]', '', 'g'), 2)), '')
                   );
        """
    )


_SCRUB_STATEMENTS = (
    # Occupancy is a 0-100 percentage.
    "UPDATE properties SET occupancy_most_recent = NULL "
    "WHERE occupancy_most_recent < 0 OR occupancy_most_recent > 100",
    "UPDATE properties SET occupancy_at_securitization = NULL "
    "WHERE occupancy_at_securitization < 0 OR occupancy_at_securitization > 100",
    # Physical quantities cannot be negative.
    "UPDATE properties SET sqft = NULL WHERE sqft < 0",
    "UPDATE properties SET units = NULL WHERE units < 0",
    # Construction years must be plausible.
    "UPDATE properties SET year_built = NULL "
    "WHERE year_built < 1700 OR year_built > YEAR(CURRENT_DATE) + 1",
    "UPDATE properties SET year_renovated = NULL "
    "WHERE year_renovated < 1700 OR year_renovated > YEAR(CURRENT_DATE) + 1",
)


def scrub_outliers(con: duckdb.DuckDBPyConnection) -> int:
    """Null out impossible values so they don't poison aggregates.

    Returns the number of suspect rows found before scrubbing (for reporting).
    """
    suspect = con.execute(
        """
        SELECT COUNT(*) FROM properties WHERE
          occupancy_most_recent < 0 OR occupancy_most_recent > 100
          OR occupancy_at_securitization < 0 OR occupancy_at_securitization > 100
          OR sqft < 0 OR units < 0
          OR year_built < 1700 OR year_built > YEAR(CURRENT_DATE) + 1
          OR year_renovated < 1700 OR year_renovated > YEAR(CURRENT_DATE) + 1
        """
    ).fetchone()[0]
    for stmt in _SCRUB_STATEMENTS:
        con.execute(stmt)
    return suspect


def clean_all(con: duckdb.DuckDBPyConnection) -> Dict[str, int]:
    superseded = mark_superseded(con)
    normalize_geography(con)
    suspect = scrub_outliers(con)
    summary = {
        "superseded_filings": superseded,
        "scrubbed_property_values": suspect,
        "active_filings": con.execute(
            "SELECT COUNT(*) FROM filings WHERE NOT superseded"
        ).fetchone()[0],
    }
    log.info("cleaned: %s", summary)
    return summary
