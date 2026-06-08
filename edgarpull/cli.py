"""Command-line interface for EDGARpull.

    edgarpull init                 create the database and schema
    edgarpull update               pull new CMBS filings (incremental) + clean
    edgarpull discover             count ABS-EE filings (no download)
    edgarpull ingest-file FILE     load a single local asset-data XML
    edgarpull clean                re-run de-dup / normalisation only
    edgarpull stats                warehouse summary
    edgarpull city [--state XX]    aggregate properties by city
    edgarpull state                aggregate by state
    edgarpull proptype             aggregate by property type
    edgarpull delinquency          delinquency share by state
    edgarpull sql "SELECT ..."     run arbitrary SQL
    edgarpull export [--out DIR]   export cleaned tables to Parquet
"""
from __future__ import annotations

import argparse
import logging
import sys
from typing import List

from .config import CONFIG
from . import db, clean, query, pipeline


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _print_result(res, max_rows: int = 200) -> None:
    cols = [d[0] for d in res.description]
    rows = res.fetchall()
    if not rows:
        print("(no rows)")
        return
    widths = [len(c) for c in cols]
    str_rows = []
    for row in rows[:max_rows]:
        cells = ["" if v is None else str(v) for v in row]
        str_rows.append(cells)
        widths = [max(w, len(c)) for w, c in zip(widths, cells)]
    line = " | ".join(c.ljust(widths[i]) for i, c in enumerate(cols))
    print(line)
    print("-+-".join("-" * w for w in widths))
    for cells in str_rows:
        print(" | ".join(c.ljust(widths[i]) for i, c in enumerate(cells)))
    if len(rows) > max_rows:
        print(f"... ({len(rows) - max_rows} more rows)")


def _read_only_conn():
    return query.open_db(CONFIG, read_only=True)


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------
def cmd_init(args) -> int:
    con = db.connect(CONFIG)
    db.init_schema(con)
    con.close()
    print(f"Initialised database at {CONFIG.db_path}")
    return 0


def cmd_update(args) -> int:
    res = pipeline.run_update(
        CONFIG,
        mode="full" if args.full else "incremental",
        start_year=args.start_year,
        limit=args.limit,
    )
    print("Update complete:")
    for k, v in res.as_dict().items():
        print(f"  {k:18} {v}")
    return 0


def cmd_discover(args) -> int:
    from .edgar_client import EdgarClient
    from . import discovery

    client = EdgarClient(CONFIG)
    filings = discovery.discover_filings(client, start_year=args.start_year)
    print(f"Found {len(filings)} ABS-EE filings since {args.start_year or CONFIG.history_start_year}.")
    for f in filings[:20]:
        print(f"  {f.date_filed}  {f.accession}  {f.company}")
    if len(filings) > 20:
        print(f"  ... and {len(filings) - 20} more")
    return 0


def cmd_ingest_file(args) -> int:
    con = db.connect(CONFIG)
    db.init_schema(con)
    data = open(args.file, "rb").read()
    meta = {
        "accession": args.accession or "LOCAL-" + args.file.replace("/", "_"),
        "cik": args.cik or "0",
        "deal_name": args.deal_name or args.file,
        "form_type": "ABS-EE",
        "filing_date": args.filing_date,
        "source_xml_url": args.file,
    }
    counts = pipeline.ingest_xml_bytes(con, data, meta)
    clean.clean_all(con)
    con.close()
    print(f"Ingested {args.file}: loans={counts['loans']} properties={counts['properties']}")
    return 0


def cmd_clean(args) -> int:
    con = db.connect(CONFIG)
    db.init_schema(con)
    summary = clean.clean_all(con)
    con.close()
    print("Clean complete:", summary)
    return 0


def cmd_stats(args) -> int:
    con = _read_only_conn()
    for k, v in query.summary(con).items():
        print(f"  {k:20} {v}")
    con.close()
    return 0


def cmd_city(args) -> int:
    con = _read_only_conn()
    _print_result(query.aggregate_by_city(con, state=args.state, limit=args.limit))
    con.close()
    return 0


def cmd_state(args) -> int:
    con = _read_only_conn()
    _print_result(query.aggregate_by_state(con))
    con.close()
    return 0


def cmd_proptype(args) -> int:
    con = _read_only_conn()
    _print_result(query.aggregate_by_property_type(con))
    con.close()
    return 0


def cmd_delinquency(args) -> int:
    con = _read_only_conn()
    _print_result(query.delinquency_by_state(con))
    con.close()
    return 0


def cmd_sql(args) -> int:
    con = _read_only_conn()
    _print_result(con.execute(args.query))
    con.close()
    return 0


def cmd_export(args) -> int:
    con = _read_only_conn()
    out = db.export_parquet(con, args.out)
    con.close()
    print(f"Exported Parquet snapshots to {out}/")
    return 0


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="edgarpull", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-v", "--verbose", action="store_true", help="show progress logging")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create database and schema").set_defaults(func=cmd_init)

    up = sub.add_parser("update", help="pull new CMBS filings then clean")
    up.add_argument("--full", action="store_true", help="re-examine all filings, not just new ones")
    up.add_argument("--start-year", type=int, default=None, help="earliest filing year to scan")
    up.add_argument("--limit", type=int, default=None, help="stop after N newly-processed filings")
    up.set_defaults(func=cmd_update)

    di = sub.add_parser("discover", help="count ABS-EE filings without downloading them")
    di.add_argument("--start-year", type=int, default=None)
    di.set_defaults(func=cmd_discover)

    ing = sub.add_parser("ingest-file", help="load a single local asset-data XML")
    ing.add_argument("file")
    ing.add_argument("--accession", default=None)
    ing.add_argument("--cik", default=None)
    ing.add_argument("--deal-name", default=None)
    ing.add_argument("--filing-date", default=None)
    ing.set_defaults(func=cmd_ingest_file)

    sub.add_parser("clean", help="re-run de-dup / normalisation").set_defaults(func=cmd_clean)
    sub.add_parser("stats", help="warehouse summary").set_defaults(func=cmd_stats)

    ci = sub.add_parser("city", help="aggregate properties by city")
    ci.add_argument("--state", default=None, help="filter to a 2-letter state")
    ci.add_argument("--limit", type=int, default=50)
    ci.set_defaults(func=cmd_city)

    sub.add_parser("state", help="aggregate by state").set_defaults(func=cmd_state)
    sub.add_parser("proptype", help="aggregate by property type").set_defaults(func=cmd_proptype)
    sub.add_parser("delinquency", help="delinquency share by state").set_defaults(func=cmd_delinquency)

    sq = sub.add_parser("sql", help="run arbitrary SQL")
    sq.add_argument("query")
    sq.set_defaults(func=cmd_sql)

    ex = sub.add_parser("export", help="export cleaned tables to Parquet")
    ex.add_argument("--out", default="exports", help="output directory (default: exports/)")
    ex.set_defaults(func=cmd_export)

    return p


def main(argv: List[str] = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(getattr(args, "verbose", False))
    try:
        return args.func(args)
    except FileNotFoundError:
        print(
            "No database found. Run `edgarpull init` and `edgarpull update` first.",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
