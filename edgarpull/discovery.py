"""Discover CMBS ABS-EE filings on SEC EDGAR.

Strategy
--------
1. EDGAR publishes a quarterly *full index* of every filing. We scan the
   ``master.idx`` for each quarter (one cheap request per quarter) and keep the
   rows whose form type is ``ABS-EE`` — the Reg AB II form that carries
   asset-level exhibits.

2. ABS-EE covers several asset classes (CMBS, RMBS, auto, etc.). We confirm an
   individual filing is *commercial* mortgage data at ingest time by sniffing
   the asset-data XML namespace (see ``parser.sniff_asset_class``), which is the
   only fully reliable signal. To keep that cheap we locate the candidate XML
   files from the filing's folder listing here.

This module is deliberately I/O-light: it returns lightweight ``Filing``
records that the pipeline then fetches and parses.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, asdict
from typing import Iterable, Iterator, List, Optional

from .config import CONFIG, Config
from .edgar_client import EdgarClient

log = logging.getLogger("edgarpull.discovery")


@dataclass
class Filing:
    cik: str
    company: str
    form_type: str
    date_filed: str          # YYYY-MM-DD
    accession: str           # 0001234567-24-000123

    @property
    def accession_nodash(self) -> str:
        return self.accession.replace("-", "")

    @property
    def folder_url(self) -> str:
        return f"{CONFIG.sec_base}/Archives/edgar/data/{int(self.cik)}/{self.accession_nodash}"

    @property
    def index_json_url(self) -> str:
        return f"{self.folder_url}/index.json"

    def to_dict(self) -> dict:
        return asdict(self)


def parse_master_idx(text: str, forms: Iterable[str] = ("ABS-EE",)) -> Iterator[Filing]:
    """Yield filings of the requested form types from a ``master.idx`` body.

    Format (pipe-delimited, after a header block):
        CIK|Company Name|Form Type|Date Filed|Filename
    """
    wanted = {f.upper() for f in forms}
    for line in text.splitlines():
        if line.count("|") != 4:
            continue
        cik, company, form_type, date_filed, filename = line.split("|")
        if form_type.strip().upper() not in wanted:
            continue
        # Filename: edgar/data/<cik>/<accession>.txt
        accession = filename.rsplit("/", 1)[-1].replace(".txt", "").strip()
        if not accession:
            continue
        yield Filing(
            cik=cik.strip(),
            company=company.strip(),
            form_type=form_type.strip(),
            date_filed=date_filed.strip(),
            accession=accession,
        )


def _quarters(start_year: int, end: Optional[dt.date] = None):
    end = end or dt.date.today()
    for year in range(start_year, end.year + 1):
        last_q = (end.month - 1) // 3 + 1 if year == end.year else 4
        for q in range(1, last_q + 1):
            yield year, q


def discover_filings(
    client: EdgarClient,
    start_year: Optional[int] = None,
    forms: Iterable[str] = ("ABS-EE",),
    config: Config = CONFIG,
) -> List[Filing]:
    """Return all ABS-EE filings from ``start_year`` to today.

    Quarterly index files are immutable once a quarter closes, so they cache
    permanently; only the current quarter is refetched on each run.
    """
    start_year = start_year or config.history_start_year
    today = dt.date.today()
    results: List[Filing] = []
    for year, q in _quarters(start_year, today):
        url = f"{config.sec_base}/Archives/edgar/full-index/{year}/QTR{q}/master.idx"
        # Don't cache the current (still-growing) quarter.
        is_current_quarter = (year == today.year) and (q == (today.month - 1) // 3 + 1)
        try:
            text = client.get_text(url, use_cache=not is_current_quarter)
        except Exception as exc:  # noqa: BLE001 - a missing quarter shouldn't abort the run
            log.warning("could not fetch index %s: %s", url, exc)
            continue
        n_before = len(results)
        results.extend(parse_master_idx(text, forms=forms))
        log.info("%s QTR%s: %d %s filings", year, q, len(results) - n_before, ",".join(forms))
    return results


def list_folder_files(client: EdgarClient, filing: Filing) -> List[dict]:
    """Return ``[{name, size}]`` for files in the filing's EDGAR folder."""
    try:
        data = client.get_json(filing.index_json_url)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not list folder for %s: %s", filing.accession, exc)
        return []
    items = data.get("directory", {}).get("item", [])
    return [{"name": it.get("name", ""), "size": int(it.get("size") or 0)} for it in items]


def candidate_asset_xml_urls(filing: Filing, files: List[dict]) -> List[str]:
    """Ordered best guesses for the asset-data (EX-102) XML in a filing.

    The asset-data file is the large XML that is *not* the form cover
    (``primary_doc.xml``). We rank by name hints first, then by size, so the
    pipeline can sniff the top candidate and usually confirm CMBS in one fetch.
    """
    hints = ("assetdata", "asset_data", "abs-ee", "absee", "cmbs", "asset", "exh102", "ex102")

    def score(name: str) -> tuple:
        low = name.lower()
        hint_score = sum(h in low for h in hints)
        return (hint_score,)

    xmls = [
        f for f in files
        if f["name"].lower().endswith(".xml")
        and f["name"].lower() != "primary_doc.xml"
        and "index" not in f["name"].lower()
    ]
    xmls.sort(key=lambda f: (score(f["name"]), f["size"]), reverse=True)
    return [f"{filing.folder_url}/{f['name']}" for f in xmls]
