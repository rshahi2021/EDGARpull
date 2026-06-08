"""Orchestration: discover -> download -> classify -> parse -> load -> clean.

``run_update`` is the single entry point used by both the CLI and the weekly
scheduled job. It is incremental by default: filings already ingested (or already
known to be non-CMBS) are skipped, so a weekly run only does work for the new
monthly filings that appeared since last time.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
from dataclasses import dataclass
from typing import List, Optional, Set

from .config import CONFIG, Config
from .edgar_client import EdgarClient
from . import db, clean, discovery, parser
from .discovery import Filing

log = logging.getLogger("edgarpull.pipeline")


@dataclass
class UpdateResult:
    filings_seen: int = 0
    filings_new: int = 0
    filings_skipped: int = 0
    loans_loaded: int = 0
    properties_loaded: int = 0
    errors: int = 0

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _known_accessions(con) -> Set[str]:
    done = {r[0] for r in con.execute("SELECT accession FROM filings").fetchall()}
    skipped = {r[0] for r in con.execute("SELECT accession FROM skipped_filings").fetchall()}
    return done | skipped


def fetch_cmbs_xml(client: EdgarClient, filing: Filing, max_candidates: int = 4):
    """Return ``(xml_bytes, url)`` for the CMBS asset file, or ``(None, None)``.

    Lists the filing folder, then fetches candidate XML files in best-guess
    order and keeps the first whose schema namespace is CMBS.
    """
    files = discovery.list_folder_files(client, filing)
    candidates = discovery.candidate_asset_xml_urls(filing, files)
    for url in candidates[:max_candidates]:
        try:
            data = client.get(url)
        except Exception as exc:  # noqa: BLE001
            log.warning("fetch failed %s: %s", url, exc)
            continue
        if parser.is_cmbs(data):
            return data, url
    return None, None


def ingest_xml_bytes(con, data: bytes, meta: dict) -> dict:
    """Parse CMBS XML bytes and load them under ``meta``. Returns load counts."""
    parsed = parser.parse_asset_data(data, require_cmbs=True)
    if parsed.asset_class != "cmbs":
        raise ValueError(f"not CMBS asset data (sniffed: {parsed.asset_class})")
    meta = {**meta, "content_hash": meta.get("content_hash") or _sha256(data)}
    return db.load_parsed_filing(con, meta, parsed)


def _record_skip(con, filing: Filing, reason: str) -> None:
    con.execute(
        "INSERT INTO skipped_filings VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING;",
        [filing.accession, filing.cik, reason, dt.datetime.utcnow()],
    )


def ingest_filing(con, client: EdgarClient, filing: Filing, result: UpdateResult) -> None:
    data, url = fetch_cmbs_xml(client, filing)
    if data is None:
        _record_skip(con, filing, "no-cmbs-asset-file")
        result.filings_skipped += 1
        return
    meta = {
        "accession": filing.accession,
        "cik": filing.cik,
        "deal_name": filing.company,
        "form_type": filing.form_type,
        "filing_date": filing.date_filed,
        "source_xml_url": url,
        "content_hash": _sha256(data),
    }
    try:
        counts = ingest_xml_bytes(con, data, meta)
    except Exception as exc:  # noqa: BLE001
        log.error("ingest failed for %s: %s", filing.accession, exc)
        result.errors += 1
        return
    result.filings_new += 1
    result.loans_loaded += counts["loans"]
    result.properties_loaded += counts["properties"]
    log.info(
        "ingested %s (%s) loans=%d properties=%d",
        filing.accession, filing.company, counts["loans"], counts["properties"],
    )


def run_update(
    config: Config = CONFIG,
    mode: str = "incremental",
    start_year: Optional[int] = None,
    limit: Optional[int] = None,
    client: Optional[EdgarClient] = None,
) -> UpdateResult:
    """Discover and ingest CMBS ABS-EE filings, then clean.

    mode='incremental' (default) skips anything already processed; mode='full'
    re-examines every discovered filing.
    """
    started = dt.datetime.utcnow()
    client = client or EdgarClient(config)
    con = db.connect(config)
    db.init_schema(con)

    result = UpdateResult()
    filings: List[Filing] = discovery.discover_filings(
        client, start_year=start_year, config=config
    )
    # Process oldest first so the time series builds in order.
    filings.sort(key=lambda f: (f.date_filed, f.accession))
    result.filings_seen = len(filings)

    skip_set = _known_accessions(con) if mode == "incremental" else set()
    processed = 0
    for filing in filings:
        if mode == "incremental" and filing.accession in skip_set:
            continue
        ingest_filing(con, client, filing, result)
        processed += 1
        if limit and processed >= limit:
            log.info("hit limit=%d, stopping", limit)
            break

    clean.clean_all(con)

    db.record_run(
        con,
        {
            "started_at": started,
            "finished_at": dt.datetime.utcnow(),
            "mode": mode,
            "filings_seen": result.filings_seen,
            "filings_new": result.filings_new,
            "loans_loaded": result.loans_loaded,
            "properties_loaded": result.properties_loaded,
            "errors": result.errors,
        },
    )
    con.close()
    log.info("update complete: %s", result.as_dict())
    return result
