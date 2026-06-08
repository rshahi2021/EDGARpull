# EDGARpull — SEC EDGAR CMBS asset-level warehouse

Pull historical **CMBS** (commercial mortgage-backed securities) asset-level data
from SEC EDGAR, store it in a clean, well-indexed local warehouse at both the
**loan** and **property** grain, refresh it weekly, de-duplicate and normalise
it, and query it with plain SQL — including one-line aggregations like
"total balance and average occupancy by city."

```
$ edgarpull city --state NY --limit 5
state | city        | n_properties | n_loans | est_allocated_balance | total_sqft | avg_occupancy_pct | avg_dscr_ncf
------+-------------+--------------+---------+-----------------------+------------+-------------------+-------------
NY    | New York    | 1421         | 612     | 38420115000           | 168240932  | 91.4              | 2.01
...
```

---

## What the data is

Under **Regulation AB II**, CMBS issuers file standardized asset-level data with
the SEC on **Form ABS-EE**, as an XML *asset data file* (exhibit EX-102). Each
monthly filing reports every loan in the deal and every property securing those
loans — balances, rates, maturity, delinquency status, location, square footage,
occupancy, valuation, NOI/NCF, DSCR, and more. A loan can be secured by many
properties (cross-collateralised portfolios), so the natural shape is
**loan → many properties**, refreshed each month.

EDGARpull discovers these filings, parses them, and lands them in a
[DuckDB](https://duckdb.org) database (embedded, columnar, no server — ideal for
aggregation), keeping a full monthly time series plus convenient "latest
snapshot" views.

---

## ⚠️ Network access (read this first)

EDGARpull talks to three SEC hosts: `www.sec.gov`, `data.sec.gov`,
`efts.sec.gov`. **It can only pull data from an environment that is allowed to
reach those hosts.**

- **Your laptop / a normal VM / GitHub Actions** → works out of the box (open
  internet). The included weekly workflow runs on GitHub's runners for exactly
  this reason.
- **Claude Code on the web / a restricted sandbox** → SEC hosts are often *not*
  in the environment's network allowlist, and live pulls will fail with
  `403 Host not in allowlist`. To pull live from such an environment, create it
  with a network policy that permits `sec.gov`, or run the pull on your machine /
  in CI. See the
  [network policy docs](https://code.claude.com/docs/en/claude-code-on-the-web).

Everything except the live download (parsing, storage, cleaning, querying) runs
anywhere and is covered by the test suite using a bundled sample filing.

---

## Install

```bash
pip install -e .            # or: pip install -r requirements.txt
```

Requires Python 3.9+. Runtime dependencies are just `requests` and `duckdb`
(XML parsing uses the standard library).

## Quickstart

```bash
# 1. Identify yourself to SEC (a real contact email is REQUIRED).
export EDGAR_USER_AGENT="Your Name CMBS research (you@example.com)"

# 2. Create the database, then pull. The first run backfills history; later runs
#    are incremental. Use --limit while trying it out.
edgarpull init
edgarpull -v update --limit 25

# 3. Query.
edgarpull stats
edgarpull city --state CA --limit 20
edgarpull state
edgarpull proptype
edgarpull delinquency
edgarpull sql "SELECT property_type, COUNT(*) FROM properties_latest GROUP BY 1"
```

No network handy? You can still see the whole pipeline work on the bundled
sample:

```bash
edgarpull init
edgarpull ingest-file tests/fixtures/sample_absee_cmbs.xml --cik 1013272 \
    --deal-name "SAMPLE CMBS 2019-C1" --accession DEMO-0001
edgarpull city
```

---

## Data model

| Table / view         | Grain                                   | Notes |
|----------------------|-----------------------------------------|-------|
| `filings`            | one ABS-EE submission (deal × month)    | provenance, content hash, `superseded` flag |
| `loans`              | one loan × filing                       | a monthly **time series** per loan |
| `properties`         | one property × loan × filing            | loans are 1→many properties |
| `loans_latest`       | newest snapshot per loan                | ignores superseded filings |
| `properties_latest`  | newest snapshot per property            | use this for "current state" questions |
| `property_loan_latest` | property joined to its current loan   | adds balance/rate/status — used by city aggregation |
| `ingest_runs`        | one row per update run                  | bookkeeping |

Each `loans`/`properties` row carries curated **typed columns** (clean names like
`end_scheduled_balance`, `city`, `occupancy_most_recent`, `dscr_ncf_recent`) for
fast queries, **plus a `raw` JSON column** holding *every* reported datapoint, so
nothing is ever lost. See `queries/query_raw_json.sql` for reaching raw fields.

Indexes are created on the common filter/aggregation columns
(`state, city`, `reporting_period_end`, `cik`, `loan_pk`).

### Balance attribution

A loan secured by several properties would be double counted if you summed its
balance once per property. EDGARpull attributes balance to each property by its
reported `allocated_pct_of_balance` (falling back to 100% for single-property
loans). All built-in aggregations and example queries use this.

---

## Cleaning (runs automatically after every update)

- **De-duplication.** A deal that files the *same* reporting period more than
  once (amendment / restatement / re-file) keeps only the newest filing; the
  rest are flagged `superseded` and excluded from the `*_latest` views. Distinct
  months are preserved — that's the intended time series, not a duplicate.
- **Geographic normalisation.** State → 2-letter code, city/county title-cased
  and whitespace-collapsed, ZIP reduced to 5 digits — so `new york`, `New York`
  and `NEW YORK` aggregate together.
- **Error scrubbing.** Impossible values are nulled out (occupancy outside
  0–100, negative areas, implausible build years) so they don't poison averages.

All cleaning is **idempotent** and **non-destructive**: the as-filed values
remain in each row's `raw` JSON.

---

## Weekly automation

**GitHub Actions (recommended).** `.github/workflows/weekly-update.yml` runs the
incremental pull every Monday. One-time setup: add a repository secret
`EDGAR_USER_AGENT` (a real contact email). The cleaned DuckDB file and Parquet
snapshots are uploaded as build artifacts each run; state persists between runs
via the Actions cache. You can also trigger it manually with a `start_year` /
`limit`.

**Local cron** (equivalent):

```cron
0 7 * * 1  cd /path/to/EDGARpull && EDGAR_USER_AGENT="you (you@example.com)" edgarpull update >> update.log 2>&1
```

Because updates are incremental (already-ingested filings are skipped), a weekly
run only does work for the new monthly filings that appeared since last time.

---

## Configuration (environment variables)

| Variable | Default | Purpose |
|----------|---------|---------|
| `EDGAR_USER_AGENT` | — (required) | SEC contact string; must contain a real email |
| `EDGAR_DATA_DIR` | `data` | where the DB, raw cache and catalog live |
| `EDGAR_DB_PATH` | `<data>/edgar_cmbs.duckdb` | DuckDB file location |
| `EDGAR_START_YEAR` | `2017` | earliest year to scan (CMBS asset data starts ~late 2016) |
| `EDGAR_RPS` | `7` | request rate cap (SEC ceiling is 10/s) |
| `EDGAR_TIMEOUT`, `EDGAR_RETRIES` | `60`, `5` | HTTP timeout / retry budget |

---

## Export / interop

```bash
edgarpull export --out exports     # Parquet snapshots of every table + latest views
```

Parquet is columnar and compressed, and is read natively by DuckDB, pandas,
Polars, Spark, and most BI tools — handy for sharing or pushing to object
storage.

---

## How it works

```
discovery  ── scan quarterly EDGAR full-index → ABS-EE filings
   │
edgar_client ── polite, rate-limited, retrying HTTP with on-disk cache
   │
parser     ── stream EX-102 XML → loan + property records (typed + raw),
   │           confirming CMBS by schema namespace
db         ── load into DuckDB (idempotent per accession)
clean      ── de-dup, normalise geography, scrub errors
query/cli  ── aggregations + arbitrary SQL
```

A note on schema fidelity: the curated column map uses the canonical SEC Reg AB
II CMBS element names. The parser is namespace- and case-agnostic and also
captures every raw leaf element, so it stays robust across shelves; if a curated
field ever fails to populate on a real filing, the value is still present in
`raw` and the map can be adjusted in `edgarpull/reference.py`.

---

## Development

```bash
pip install -e ".[dev]"
pytest                  # 16 tests; fully offline, uses the bundled sample filing
```

## License

MIT
