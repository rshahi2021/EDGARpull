"""Parse ABS-EE EX-102 *Commercial Mortgages* (CMBS) asset-data XML.

Design goals
------------
* **Namespace-agnostic.** CMBS shelves vary in namespace prefix/URI and casing;
  we match elements by local name only.
* **Streaming.** Files can be tens of MB. We use ``iterparse`` and clear each
  ``<asset>`` subtree after processing to keep memory flat.
* **Lossless.** Every leaf element is captured into a raw dict, in addition to
  the curated typed columns, so no datapoint is ever silently dropped.
* **Fault tolerant.** A malformed asset is skipped and counted, never aborts the
  whole filing.

Returns plain dicts (not DB rows) so the parser stays independent of storage.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

from .reference import LOAN_BY_XML, PROPERTY_BY_XML

log = logging.getLogger("edgarpull.parser")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def localname(tag: str) -> str:
    """Strip a ``{namespace}local`` tag down to ``local``."""
    if tag and tag[0] == "{":
        return tag.rsplit("}", 1)[-1]
    return tag


_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d", "%m/%d/%y", "%Y%m%d")


def to_date(text: str) -> Optional[dt.date]:
    text = text.strip()
    if not text:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


_NUM_RE = re.compile(r"[,\s$%]")


def to_num(text: str) -> Optional[float]:
    text = text.strip()
    if not text:
        return None
    neg = text.startswith("(") and text.endswith(")")
    cleaned = _NUM_RE.sub("", text.strip("()"))
    if cleaned in ("", "-", "."):
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    return -val if neg else val


def to_int(text: str) -> Optional[int]:
    val = to_num(text)
    return int(val) if val is not None else None


_TRUE = {"true", "t", "y", "yes", "1"}
_FALSE = {"false", "f", "n", "no", "0"}


def to_bool(text: str) -> Optional[bool]:
    t = text.strip().lower()
    if t in _TRUE:
        return True
    if t in _FALSE:
        return False
    return None


_COERCE = {
    "date": to_date,
    "num": to_num,
    "pct": to_num,
    "int": to_int,
    "bool": to_bool,
    "text": lambda s: s.strip() or None,
}


def coerce(value: str, typ: str):
    return _COERCE[typ](value)


# ---------------------------------------------------------------------------
# Parsed record containers
# ---------------------------------------------------------------------------
@dataclass
class ParsedFiling:
    asset_class: str
    loans: List[dict] = field(default_factory=list)
    reporting_period_end: Optional[dt.date] = None
    n_assets: int = 0
    n_properties: int = 0
    n_errors: int = 0


# ---------------------------------------------------------------------------
# Asset-class sniffing
# ---------------------------------------------------------------------------
def sniff_asset_class(data: bytes) -> str:
    """Return 'cmbs' / 'rmbs' / 'auto' / ... from the XML root namespace.

    Reads only until the first start element, so it's cheap even for huge files.
    """
    try:
        for _event, elem in ET.iterparse(io.BytesIO(data), events=("start",)):
            tag = elem.tag or ""
            ns = tag[1:].split("}", 1)[0].lower() if tag.startswith("{") else ""
            for klass in ("cmbs", "rmbs", "auto", "debt", "resecuritization"):
                if klass in ns:
                    return klass
            # Fall back to the root local name if no namespace hint.
            return localname(tag).lower() or "unknown"
    except ET.ParseError:
        return "unknown"
    return "unknown"


def is_cmbs(data: bytes) -> bool:
    return sniff_asset_class(data) == "cmbs"


# ---------------------------------------------------------------------------
# Leaf extraction
# ---------------------------------------------------------------------------
def _iter_leaves(elem, skip: Tuple[str, ...] = ()) -> List[Tuple[str, str]]:
    """Flatten an element into ``[(localname, text)]`` for leaf descendants.

    Elements whose local name is in ``skip`` (and their subtrees) are ignored —
    used to keep <property> data out of the loan record.
    """
    out: List[Tuple[str, str]] = []
    for child in elem:
        name = localname(child.tag)
        if name in skip:
            continue
        children = list(child)
        if children:
            out.extend(_iter_leaves(child, skip=skip))
        else:
            text = child.text or ""
            if text.strip():
                out.append((name, text))
    return out


def _map_record(leaves: List[Tuple[str, str]], field_map: Dict[str, Tuple[str, str]]):
    """Split leaves into curated typed columns and a raw (lossless) dict."""
    columns: Dict[str, object] = {}
    raw: Dict[str, str] = {}
    for name, text in leaves:
        raw[name] = text.strip()
        spec = field_map.get(name.lower())
        if spec:
            col, typ = spec
            if col not in columns or columns[col] is None:
                columns[col] = coerce(text, typ)
    return columns, raw


# ---------------------------------------------------------------------------
# Main parse
# ---------------------------------------------------------------------------
def parse_asset_data(data: bytes, require_cmbs: bool = True) -> ParsedFiling:
    asset_class = sniff_asset_class(data)
    result = ParsedFiling(asset_class=asset_class)
    if require_cmbs and asset_class != "cmbs":
        return result

    period_counts: Dict[dt.date, int] = {}
    context = ET.iterparse(io.BytesIO(data), events=("end",))
    for _event, elem in context:
        if localname(elem.tag) != "asset":
            continue
        try:
            loan_leaves = _iter_leaves(elem, skip=("property",))
            loan_cols, loan_raw = _map_record(loan_leaves, LOAN_BY_XML)

            properties = []
            for child in elem:
                if localname(child.tag) != "property":
                    continue
                prop_leaves = _iter_leaves(child)
                prop_cols, prop_raw = _map_record(prop_leaves, PROPERTY_BY_XML)
                properties.append({"columns": prop_cols, "raw": prop_raw})
                result.n_properties += 1

            result.loans.append(
                {"columns": loan_cols, "raw": loan_raw, "properties": properties}
            )
            result.n_assets += 1

            period = loan_cols.get("report_period_end")
            if isinstance(period, dt.date):
                period_counts[period] = period_counts.get(period, 0) + 1
        except Exception as exc:  # noqa: BLE001 - one bad asset must not kill the file
            result.n_errors += 1
            log.warning("skipping malformed asset: %s", exc)
        finally:
            elem.clear()

    if period_counts:
        # The filing-level period is the one most assets report.
        result.reporting_period_end = max(period_counts, key=period_counts.get)
    return result


def parse_file(path) -> ParsedFiling:
    from pathlib import Path

    return parse_asset_data(Path(path).read_bytes())
