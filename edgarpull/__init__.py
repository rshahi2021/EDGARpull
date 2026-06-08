"""EDGARpull: pull, store, clean and query SEC EDGAR CMBS asset-level data.

The package is organised into small, single-purpose modules:

    config      - runtime configuration (paths, User-Agent, rate limits, scope)
    reference   - SEC code lists and the curated XML-field -> column mappings
    edgar_client- a polite, rate-limited HTTP client for SEC EDGAR
    discovery   - find CMBS ABS-EE filings and maintain a filing catalog
    parser      - parse ABS-EE EX-102 CMBS XML into loan + property records
    db          - DuckDB schema and load/upsert logic
    clean       - normalisation, de-duplication and error flagging
    pipeline    - orchestration (discover -> download -> parse -> load -> clean)
    query       - convenience queries and example aggregations
    cli         - command-line entry point
"""

__version__ = "0.1.0"
