import datetime as dt
from pathlib import Path

import pytest

from edgarpull.config import Config
from edgarpull import db, clean, pipeline

FIXTURE = Path(__file__).parent / "fixtures" / "sample_absee_cmbs.xml"


@pytest.fixture
def cfg(tmp_path):
    return Config(data_dir=tmp_path)


@pytest.fixture
def fixture_bytes():
    return FIXTURE.read_bytes()


def _meta(accession="0001013272-24-000001", cik="1013272"):
    return {
        "accession": accession,
        "cik": cik,
        "deal_name": "BIG BANK COMMERCIAL MORTGAGE TRUST 2019-C1",
        "form_type": "ABS-EE",
        "filing_date": dt.date(2024, 2, 15),
        "source_xml_url": "file://fixture",
    }


@pytest.fixture
def loaded_con(cfg, fixture_bytes):
    con = db.connect(cfg)
    db.init_schema(con)
    pipeline.ingest_xml_bytes(con, fixture_bytes, _meta())
    clean.clean_all(con)
    return con
