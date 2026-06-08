import datetime as dt

from edgarpull import db, clean, query, pipeline
from conftest import _meta


def test_ingest_counts(loaded_con):
    assert loaded_con.execute("SELECT COUNT(*) FROM loans").fetchone()[0] == 2
    assert loaded_con.execute("SELECT COUNT(*) FROM properties").fetchone()[0] == 3
    assert loaded_con.execute("SELECT COUNT(*) FROM filings").fetchone()[0] == 1


def test_geography_normalised(loaded_con):
    rows = loaded_con.execute(
        "SELECT city, state, zip, county FROM properties ORDER BY property_seq, loan_number"
    ).fetchall()
    cities = {r[0] for r in rows}
    states = {r[1] for r in rows}
    assert "New York" in cities          # was "new york"
    assert "Los Angeles" in cities       # was "  los angeles "
    assert "NY" in states                # was "New York"
    assert "CA" in states                # was "ca"
    # ZIP reduced to 5 digits.
    zips = {r[2] for r in rows}
    assert "10001" in zips


def test_outliers_scrubbed(loaded_con):
    # occupancy 999 -> NULL, sqft -100 -> NULL, year_built 12 -> NULL
    bad_occ = loaded_con.execute(
        "SELECT COUNT(*) FROM properties WHERE occupancy_most_recent > 100"
    ).fetchone()[0]
    assert bad_occ == 0
    neg_sqft = loaded_con.execute(
        "SELECT COUNT(*) FROM properties WHERE sqft < 0"
    ).fetchone()[0]
    assert neg_sqft == 0
    bad_year = loaded_con.execute(
        "SELECT COUNT(*) FROM properties WHERE year_built < 1700"
    ).fetchone()[0]
    assert bad_year == 0


def test_property_type_decoded(loaded_con):
    types = dict(
        loaded_con.execute(
            "SELECT property_type_code, property_type FROM properties"
        ).fetchall()
    )
    assert types["OF"] == "Office"
    assert types["MF"] == "Multifamily"
    assert types["RT"] == "Retail"


def test_city_aggregation_attributes_balance(loaded_con):
    rows = query.aggregate_by_city(loaded_con).fetchall()
    by_city = {(r[1], r[0]): r for r in rows}  # (city, state) -> row
    # Loan 1 balance 48.25M split 60/40 between NY and LA.
    ny = by_city[("New York", "NY")]
    la = by_city[("Los Angeles", "CA")]
    chi = by_city[("Chicago", "IL")]
    assert round(ny[4]) == round(48250000 * 0.60)
    assert round(la[4]) == round(48250000 * 0.40)
    # Loan 2 single property -> full balance attributed.
    assert round(chi[4]) == 14500000


def test_delinquency_by_state(loaded_con):
    rows = {r[0]: r for r in query.delinquency_by_state(loaded_con).fetchall()}
    # Loan 2 (Chicago, IL) has payment_status_code '2' -> delinquent.
    assert rows["IL"][3] == 100.0
    # Loan 1 (NY) is current.
    assert rows["NY"][3] == 0.0


def test_summary(loaded_con):
    s = query.summary(loaded_con)
    assert s["loan_rows"] == 2
    assert s["property_rows"] == 3
    assert s["period_max"] == dt.date(2024, 1, 31)


def test_dedup_supersedes_amendment(cfg, fixture_bytes):
    con = db.connect(cfg)
    db.init_schema(con)
    # Same deal (cik) and reporting period filed twice -> later one wins.
    pipeline.ingest_xml_bytes(con, fixture_bytes, _meta(accession="0001013272-24-000001"))
    pipeline.ingest_xml_bytes(con, fixture_bytes, _meta(accession="0001013272-24-000002"))
    clean.clean_all(con)

    assert con.execute("SELECT COUNT(*) FROM filings").fetchone()[0] == 2
    superseded = con.execute("SELECT COUNT(*) FROM filings WHERE superseded").fetchone()[0]
    assert superseded == 1
    # Latest views collapse to a single snapshot per loan/property.
    assert con.execute("SELECT COUNT(*) FROM loans_latest").fetchone()[0] == 2
    assert con.execute("SELECT COUNT(*) FROM properties_latest").fetchone()[0] == 3


def test_reingest_is_idempotent(cfg, fixture_bytes):
    con = db.connect(cfg)
    db.init_schema(con)
    meta = _meta()
    pipeline.ingest_xml_bytes(con, fixture_bytes, meta)
    pipeline.ingest_xml_bytes(con, fixture_bytes, meta)  # same accession again
    assert con.execute("SELECT COUNT(*) FROM loans").fetchone()[0] == 2
    assert con.execute("SELECT COUNT(*) FROM properties").fetchone()[0] == 3
