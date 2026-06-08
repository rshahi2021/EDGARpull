"""DuckDB storage layer.

Schema overview
---------------
    filings      one row per ABS-EE submission (a deal x monthly period)
    loans        one row per loan per filing  -> a monthly time series
    properties   one row per property per loan per filing (loans are 1->many)
    ingest_runs  bookkeeping for each update run

The curated typed columns are generated from ``reference`` so the schema and the
parser never drift apart. Every row also keeps a ``raw`` JSON blob with the full
set of reported datapoints.

Views ``loans_latest`` / ``properties_latest`` expose the most recent snapshot
per loan/property (ignoring superseded filings), which is what you want for
"current state" questions like city-level aggregation.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path
from typing import Optional

import duckdb

from .config import CONFIG, Config
from .parser import ParsedFiling
from .reference import LOAN_COLUMNS, PROPERTY_COLUMNS, PROPERTY_TYPE_CODES

log = logging.getLogger("edgarpull.db")


def _col_ddl(columns) -> str:
    return "".join(f'  "{c}" {t},\n' for c, t in columns)


def connect(config: Config = CONFIG, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    config.ensure_dirs()
    con = duckdb.connect(str(config.db_path), read_only=read_only)
    return con  # DuckDB ships with JSON support built in


def init_schema(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS filings (
          accession            VARCHAR PRIMARY KEY,
          cik                  VARCHAR,
          deal_name            VARCHAR,
          form_type            VARCHAR,
          filing_date          DATE,
          reporting_period_end DATE,
          asset_class          VARCHAR,
          source_xml_url       VARCHAR,
          n_loans              INTEGER,
          n_properties         INTEGER,
          n_errors             INTEGER,
          content_hash         VARCHAR,
          is_amendment         BOOLEAN,
          superseded           BOOLEAN DEFAULT FALSE,
          ingested_at          TIMESTAMP
        );
        """
    )

    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS loans (
          loan_pk              VARCHAR PRIMARY KEY,
          accession            VARCHAR,
          cik                  VARCHAR,
          deal_name            VARCHAR,
          filing_date          DATE,
          reporting_period_end DATE,
        {_col_ddl(LOAN_COLUMNS)}  raw JSON,
          ingested_at          TIMESTAMP
        );
        """
    )

    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS properties (
          property_pk          VARCHAR PRIMARY KEY,
          accession            VARCHAR,
          loan_pk              VARCHAR,
          cik                  VARCHAR,
          deal_name            VARCHAR,
          loan_number          VARCHAR,
          property_seq         INTEGER,
          filing_date          DATE,
          reporting_period_end DATE,
          property_type        VARCHAR,
        {_col_ddl(PROPERTY_COLUMNS)}  raw JSON,
          ingested_at          TIMESTAMP
        );
        """
    )

    con.execute(
        """
        CREATE TABLE IF NOT EXISTS ingest_runs (
          run_id       BIGINT,
          started_at   TIMESTAMP,
          finished_at  TIMESTAMP,
          mode         VARCHAR,
          filings_seen INTEGER,
          filings_new  INTEGER,
          loans_loaded INTEGER,
          properties_loaded INTEGER,
          errors       INTEGER
        );
        """
    )

    # Remember ABS-EE filings that turned out not to be CMBS (or had no
    # parseable asset file) so incremental runs never re-examine them.
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS skipped_filings (
          accession  VARCHAR PRIMARY KEY,
          cik        VARCHAR,
          reason     VARCHAR,
          checked_at TIMESTAMP
        );
        """
    )

    # Property-type lookup as a real table so it can be joined.
    con.execute(
        "CREATE TABLE IF NOT EXISTS property_type_codes (code VARCHAR PRIMARY KEY, label VARCHAR);"
    )
    con.executemany(
        "INSERT INTO property_type_codes VALUES (?, ?) ON CONFLICT DO NOTHING;",
        list(PROPERTY_TYPE_CODES.items()),
    )

    # Secondary indexes for common filters / aggregations.
    for ddl in (
        "CREATE INDEX IF NOT EXISTS idx_loans_period ON loans(reporting_period_end);",
        "CREATE INDEX IF NOT EXISTS idx_loans_cik ON loans(cik);",
        "CREATE INDEX IF NOT EXISTS idx_props_geo ON properties(state, city);",
        "CREATE INDEX IF NOT EXISTS idx_props_period ON properties(reporting_period_end);",
        "CREATE INDEX IF NOT EXISTS idx_props_loan ON properties(loan_pk);",
    ):
        con.execute(ddl)

    _create_views(con)


def _create_views(con: duckdb.DuckDBPyConnection) -> None:
    # Latest non-superseded snapshot per loan.
    con.execute(
        """
        CREATE OR REPLACE VIEW loans_latest AS
        SELECT * EXCLUDE (rn) FROM (
          SELECT l.*, ROW_NUMBER() OVER (
            PARTITION BY l.cik, l.loan_number
            ORDER BY l.reporting_period_end DESC NULLS LAST, l.filing_date DESC
          ) AS rn
          FROM loans l
          JOIN filings f USING (accession)
          WHERE f.superseded = FALSE
        ) WHERE rn = 1;
        """
    )
    con.execute(
        """
        CREATE OR REPLACE VIEW properties_latest AS
        SELECT * EXCLUDE (rn) FROM (
          SELECT p.*, ROW_NUMBER() OVER (
            PARTITION BY p.cik, p.loan_number, p.property_seq
            ORDER BY p.reporting_period_end DESC NULLS LAST, p.filing_date DESC
          ) AS rn
          FROM properties p
          JOIN filings f USING (accession)
          WHERE f.superseded = FALSE
        ) WHERE rn = 1;
        """
    )
    # Convenience join of each current property to its current loan balance.
    con.execute(
        """
        CREATE OR REPLACE VIEW property_loan_latest AS
        SELECT
          p.* EXCLUDE (raw),
          l.end_scheduled_balance,
          l.report_period_rate,
          l.payment_status_code,
          l.maturity_date
        FROM properties_latest p
        LEFT JOIN loans_latest l
          ON p.cik = l.cik AND p.loan_number = l.loan_number;
        """
    )


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def filing_state(con, accession: str) -> Optional[str]:
    """Return the stored content_hash for an accession, or None if absent."""
    row = con.execute(
        "SELECT content_hash FROM filings WHERE accession = ?", [accession]
    ).fetchone()
    return row[0] if row else None


def _row_values(columns, source: dict, leading: list, trailing: list) -> list:
    vals = list(leading)
    for col, _typ in columns:
        vals.append(source.get(col))
    vals.extend(trailing)
    return vals


def load_parsed_filing(con, meta: dict, parsed: ParsedFiling) -> dict:
    """Insert/replace a filing and all its loans & properties idempotently.

    ``meta`` carries the filing-level fields the parser doesn't know:
    accession, cik, deal_name, form_type, filing_date, source_xml_url,
    content_hash.
    """
    accession = meta["accession"]
    now = dt.datetime.utcnow()
    period = parsed.reporting_period_end

    con.execute("BEGIN TRANSACTION;")
    try:
        # Idempotent re-ingest: clear any prior rows for this accession.
        con.execute("DELETE FROM properties WHERE accession = ?", [accession])
        con.execute("DELETE FROM loans WHERE accession = ?", [accession])
        con.execute("DELETE FROM filings WHERE accession = ?", [accession])

        con.execute(
            """
            INSERT INTO filings VALUES
            (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, FALSE, ?)
            """,
            [
                accession,
                meta.get("cik"),
                meta.get("deal_name"),
                meta.get("form_type"),
                meta.get("filing_date"),
                period,
                parsed.asset_class,
                meta.get("source_xml_url"),
                parsed.n_assets,
                parsed.n_properties,
                parsed.n_errors,
                meta.get("content_hash"),
                str(meta.get("form_type", "")).endswith("/A"),
                now,
            ],
        )

        loan_rows = []
        prop_rows = []
        for loan in parsed.loans:
            cols = loan["columns"]
            loan_number = cols.get("loan_number") or "NA"
            loan_pk = f"{accession}:{loan_number}"
            loan_rows.append(
                _row_values(
                    LOAN_COLUMNS,
                    cols,
                    leading=[loan_pk, accession, meta.get("cik"), meta.get("deal_name"),
                             meta.get("filing_date"), period],
                    trailing=[json.dumps(loan["raw"]), now],
                )
            )
            for seq, prop in enumerate(loan["properties"], start=1):
                pcols = prop["columns"]
                property_pk = f"{loan_pk}:{seq}"
                property_type = PROPERTY_TYPE_CODES.get(
                    str(pcols.get("property_type_code") or "").upper(),
                    pcols.get("property_type_code"),
                )
                prop_rows.append(
                    _row_values(
                        PROPERTY_COLUMNS,
                        pcols,
                        leading=[property_pk, accession, loan_pk, meta.get("cik"),
                                 meta.get("deal_name"), loan_number, seq,
                                 meta.get("filing_date"), period, property_type],
                        trailing=[json.dumps(prop["raw"]), now],
                    )
                )

        if loan_rows:
            con.executemany(
                f"INSERT INTO loans VALUES ({_placeholders(len(loan_rows[0]))})", loan_rows
            )
        if prop_rows:
            con.executemany(
                f"INSERT INTO properties VALUES ({_placeholders(len(prop_rows[0]))})", prop_rows
            )
        con.execute("COMMIT;")
    except Exception:
        con.execute("ROLLBACK;")
        raise

    return {"loans": len(parsed.loans), "properties": parsed.n_properties}


def _placeholders(n: int) -> str:
    return ", ".join(["?"] * n)


def export_parquet(con, out_dir) -> Path:
    """Write cleaned tables/views to Parquet for BI tools or external storage.

    Base tables keep their full ``raw`` JSON; the lean ``*_latest`` snapshots
    drop it. Parquet is columnar + compressed, so these snapshots are small and
    can be queried directly by DuckDB, pandas, Spark, etc.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for table in ("filings", "loans", "properties"):
        con.execute(f"COPY (SELECT * FROM {table}) TO '{out / (table + '.parquet')}' (FORMAT PARQUET);")
    for view in ("loans_latest", "properties_latest"):
        con.execute(
            f"COPY (SELECT * EXCLUDE (raw) FROM {view}) "
            f"TO '{out / (view + '.parquet')}' (FORMAT PARQUET);"
        )
    return out


def record_run(con, run: dict) -> None:
    next_id = con.execute("SELECT COALESCE(MAX(run_id), 0) + 1 FROM ingest_runs").fetchone()[0]
    con.execute(
        "INSERT INTO ingest_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            next_id,
            run.get("started_at"),
            run.get("finished_at"),
            run.get("mode"),
            run.get("filings_seen"),
            run.get("filings_new"),
            run.get("loans_loaded"),
            run.get("properties_loaded"),
            run.get("errors"),
        ],
    )
