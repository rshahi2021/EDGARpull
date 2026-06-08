"""Convenience queries and example aggregations.

These return DuckDB relations, so callers can ``.fetchall()``, ``.df()`` (if
pandas is installed), or just print them. The headline use case - "aggregate at
the city level" - is ``aggregate_by_city``.

Balance attribution
--------------------
A loan can be secured by several properties, so summing a loan's balance once
per property would double count. We attribute balance to each property using its
reported ``allocated_pct_of_balance`` (falling back to 100% when absent, which is
correct for single-property loans), via the ``est_property_balance`` expression.
"""
from __future__ import annotations

from typing import Optional

import duckdb

from .config import CONFIG, Config

# Per-property share of its loan's current scheduled balance.
_EST_BALANCE = (
    "end_scheduled_balance * COALESCE(allocated_pct_of_balance, 100) / 100.0"
)


def open_db(config: Config = CONFIG, read_only: bool = True) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(config.db_path), read_only=read_only)


def query(con, sql: str, params: Optional[list] = None):
    """Run arbitrary SQL against the warehouse."""
    return con.execute(sql, params or [])


def aggregate_by_city(con, state: Optional[str] = None, limit: int = 50):
    where = "WHERE city IS NOT NULL"
    params = []
    if state:
        where += " AND state = ?"
        params.append(state.upper())
    return con.execute(
        f"""
        SELECT
          state,
          city,
          COUNT(*)                                  AS n_properties,
          COUNT(DISTINCT loan_pk)                   AS n_loans,
          ROUND(SUM({_EST_BALANCE}))                AS est_allocated_balance,
          ROUND(SUM(sqft))                          AS total_sqft,
          ROUND(AVG(occupancy_most_recent), 1)      AS avg_occupancy_pct,
          ROUND(AVG(dscr_ncf_recent), 2)            AS avg_dscr_ncf
        FROM property_loan_latest
        {where}
        GROUP BY state, city
        ORDER BY est_allocated_balance DESC NULLS LAST
        LIMIT {int(limit)}
        """,
        params,
    )


def aggregate_by_state(con):
    return con.execute(
        f"""
        SELECT
          state,
          COUNT(*)                              AS n_properties,
          COUNT(DISTINCT loan_pk)               AS n_loans,
          ROUND(SUM({_EST_BALANCE}))            AS est_allocated_balance,
          ROUND(AVG(occupancy_most_recent), 1)  AS avg_occupancy_pct
        FROM property_loan_latest
        WHERE state IS NOT NULL
        GROUP BY state
        ORDER BY est_allocated_balance DESC NULLS LAST
        """
    )


def aggregate_by_property_type(con):
    return con.execute(
        f"""
        SELECT
          COALESCE(property_type, 'Unknown')    AS property_type,
          COUNT(*)                              AS n_properties,
          ROUND(SUM({_EST_BALANCE}))            AS est_allocated_balance,
          ROUND(SUM(sqft))                      AS total_sqft,
          ROUND(AVG(occupancy_most_recent), 1)  AS avg_occupancy_pct
        FROM property_loan_latest
        GROUP BY 1
        ORDER BY est_allocated_balance DESC NULLS LAST
        """
    )


def delinquency_by_state(con):
    """Share of current loan balance that is delinquent, by property state.

    Uses each loan's worst (max) payment_status_code mapped through the CREFC
    convention where codes 1,2,3,5 are delinquent/non-performing.
    """
    return con.execute(
        f"""
        SELECT
          state,
          ROUND(SUM(bal))                                                     AS total_balance,
          ROUND(SUM(CASE WHEN payment_status_code IN ('1','2','3','5')
                         THEN bal ELSE 0 END))                                AS delinquent_balance,
          ROUND(100.0 * SUM(CASE WHEN payment_status_code IN ('1','2','3','5')
                         THEN bal ELSE 0 END)
                / NULLIF(SUM(bal), 0), 2)                                     AS delinquent_pct
        FROM (
          SELECT state, payment_status_code, {_EST_BALANCE} AS bal
          FROM property_loan_latest
        )
        WHERE state IS NOT NULL
        GROUP BY state
        ORDER BY delinquent_pct DESC NULLS LAST
        """
    )


def summary(con) -> dict:
    def scalar(sql):
        row = con.execute(sql).fetchone()
        return row[0] if row else None

    return {
        "filings": scalar("SELECT COUNT(*) FROM filings"),
        "active_filings": scalar("SELECT COUNT(*) FROM filings WHERE NOT superseded"),
        "deals": scalar("SELECT COUNT(DISTINCT cik) FROM filings"),
        "loan_rows": scalar("SELECT COUNT(*) FROM loans"),
        "property_rows": scalar("SELECT COUNT(*) FROM properties"),
        "loans_latest": scalar("SELECT COUNT(*) FROM loans_latest"),
        "properties_latest": scalar("SELECT COUNT(*) FROM properties_latest"),
        "period_min": scalar("SELECT MIN(reporting_period_end) FROM filings"),
        "period_max": scalar("SELECT MAX(reporting_period_end) FROM filings"),
        "states_covered": scalar("SELECT COUNT(DISTINCT state) FROM properties_latest"),
    }
