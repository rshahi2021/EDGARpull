"""Runtime configuration for EDGARpull.

Everything that a user might reasonably want to tune lives here and can be
overridden with environment variables, so the tool behaves well both on a
laptop and inside a scheduled CI job.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    val = os.environ.get(name)
    return val if val else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


# --------------------------------------------------------------------------
# SEC EDGAR requires a descriptive User-Agent that identifies the requester
# and includes a contact email. Requests without one are rejected (HTTP 403).
# See https://www.sec.gov/os/webmaster-faq#developers
# --------------------------------------------------------------------------
DEFAULT_USER_AGENT = "EDGARpull/0.1 (contact: set-EDGAR_USER_AGENT@example.com)"


@dataclass
class Config:
    # Identity ------------------------------------------------------------
    user_agent: str = field(default_factory=lambda: _env("EDGAR_USER_AGENT", DEFAULT_USER_AGENT))

    # Hosts ---------------------------------------------------------------
    sec_base: str = "https://www.sec.gov"
    data_base: str = "https://data.sec.gov"
    efts_base: str = "https://efts.sec.gov"

    # Politeness ----------------------------------------------------------
    # SEC's published ceiling is 10 requests/second; we stay comfortably under.
    max_requests_per_second: float = field(default_factory=lambda: float(_env("EDGAR_RPS", "7")))
    request_timeout: int = field(default_factory=lambda: _env_int("EDGAR_TIMEOUT", 60))
    max_retries: int = field(default_factory=lambda: _env_int("EDGAR_RETRIES", 5))

    # Storage -------------------------------------------------------------
    data_dir: Path = field(default_factory=lambda: Path(_env("EDGAR_DATA_DIR", "data")))

    # Discovery scope -----------------------------------------------------
    # Form type that carries asset-level exhibits under Regulation AB II.
    form_type: str = "ABS-EE"
    # Standard Industrial Classification code SEC assigns to asset-backed
    # securities issuers. CMBS shelf registrants file under 6189.
    abs_sic_code: str = "6189"
    # Default history window (years) when running a fresh full backfill.
    # CMBS asset-level data only exists from Reg AB II compliance (late 2016).
    history_start_year: int = field(default_factory=lambda: _env_int("EDGAR_START_YEAR", 2017))

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def db_path(self) -> Path:
        return Path(_env("EDGAR_DB_PATH", str(self.data_dir / "edgar_cmbs.duckdb")))

    @property
    def catalog_path(self) -> Path:
        """JSON catalog of discovered filings (lightweight, git-friendly)."""
        return self.data_dir / "filing_catalog.jsonl"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)

    def validate_user_agent(self) -> None:
        if "@" not in self.user_agent or "example.com" in self.user_agent:
            raise RuntimeError(
                "SEC EDGAR requires a real contact email in the User-Agent.\n"
                "Set it before pulling, e.g.:\n"
                "  export EDGAR_USER_AGENT='YourName/yourapp (you@example.org)'"
            )


# A module-level default instance for convenience; callers may build their own.
CONFIG = Config()
