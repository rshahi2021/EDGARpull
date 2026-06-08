import datetime as dt

from edgarpull import parser


def test_coercion_helpers():
    assert parser.to_date("01-31-2024") == dt.date(2024, 1, 31)
    assert parser.to_date("2024-01-31") == dt.date(2024, 1, 31)
    assert parser.to_date("garbage") is None
    assert parser.to_num("48,250,000.00") == 48250000.0
    assert parser.to_num("(1234)") == -1234.0
    assert parser.to_num("") is None
    assert parser.to_int("12.0") == 12
    assert parser.to_bool("true") is True
    assert parser.to_bool("N") is False
    assert parser.to_bool("maybe") is None


def test_sniff_and_parse(fixture_bytes):
    assert parser.sniff_asset_class(fixture_bytes) == "cmbs"
    assert parser.is_cmbs(fixture_bytes) is True

    parsed = parser.parse_asset_data(fixture_bytes)
    assert parsed.asset_class == "cmbs"
    assert parsed.n_assets == 2
    assert parsed.n_properties == 3
    assert parsed.reporting_period_end == dt.date(2024, 1, 31)

    loan1 = parsed.loans[0]
    assert loan1["columns"]["loan_number"] == "0001"
    assert loan1["columns"]["original_balance"] == 50000000.0
    assert loan1["columns"]["interest_only_ind"] is False
    assert loan1["columns"]["balloon_ind"] is True
    assert len(loan1["properties"]) == 2

    # Raw capture is lossless even for fields not in the curated map.
    assert "originatorName" in loan1["raw"]

    prop1 = loan1["properties"][0]["columns"]
    assert prop1["property_type_code"] == "OF"
    assert prop1["sqft"] == 250000.0
    assert prop1["allocated_pct_of_balance"] == 60.0


def test_non_cmbs_is_rejected():
    rmbs = b'<?xml version="1.0"?><assetData xmlns="http://x/absee/rmbs/assetdata"><assets/></assetData>'
    assert parser.sniff_asset_class(rmbs) == "rmbs"
    parsed = parser.parse_asset_data(rmbs, require_cmbs=True)
    assert parsed.loans == []


def test_malformed_asset_is_counted_not_fatal():
    xml = (
        b'<?xml version="1.0"?><assetData xmlns="http://x/cmbs/assetdata"><assets>'
        b"<asset><assetNumber>1</assetNumber>"
        b"<reportingPeriodEndDate>01-31-2024</reportingPeriodEndDate></asset>"
        b"</assets></assetData>"
    )
    parsed = parser.parse_asset_data(xml)
    assert parsed.n_assets == 1
    assert parsed.loans[0]["columns"]["loan_number"] == "1"
