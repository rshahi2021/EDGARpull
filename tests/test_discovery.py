from edgarpull import discovery
from edgarpull.discovery import Filing

SAMPLE_IDX = """Description:           Master Index of EDGAR Dissemination Feed
Last Data Received:    March 31, 2024
CIK|Company Name|Form Type|Date Filed|Filename
1013272|BIG BANK COMMERCIAL MORTGAGE TRUST 2019-C1|ABS-EE|2024-02-15|edgar/data/1013272/0001013272-24-000001.txt
1013272|BIG BANK COMMERCIAL MORTGAGE TRUST 2019-C1|10-D|2024-02-15|edgar/data/1013272/0001013272-24-000002.txt
1555555|SOME AUTO OWNER TRUST 2023-A|ABS-EE|2024-02-10|edgar/data/1555555/0001555555-24-000003.txt
"""


def test_parse_master_idx_filters_form_type():
    filings = list(discovery.parse_master_idx(SAMPLE_IDX, forms=("ABS-EE",)))
    assert len(filings) == 2
    accessions = {f.accession for f in filings}
    assert "0001013272-24-000001" in accessions
    assert all(f.form_type == "ABS-EE" for f in filings)


def test_filing_urls():
    f = Filing(
        cik="1013272",
        company="X",
        form_type="ABS-EE",
        date_filed="2024-02-15",
        accession="0001013272-24-000001",
    )
    assert f.accession_nodash == "000101327224000001"
    assert f.folder_url.endswith("/1013272/000101327224000001")
    assert f.index_json_url.endswith("/index.json")


def test_candidate_ordering_prefers_hints_then_size():
    f = Filing("1", "X", "ABS-EE", "2024-02-15", "0001-24-000001")
    files = [
        {"name": "primary_doc.xml", "size": 5000},
        {"name": "0001-24-000001-index.htm", "size": 9000},
        {"name": "exhibit99.xml", "size": 2000},
        {"name": "cmbs_assetdata_2024.xml", "size": 8000},
    ]
    urls = discovery.candidate_asset_xml_urls(f, files)
    # primary_doc and index files excluded; CMBS-hinted file ranked first.
    assert urls[0].endswith("cmbs_assetdata_2024.xml")
    assert not any("primary_doc" in u for u in urls)
    assert not any("index" in u for u in urls)
