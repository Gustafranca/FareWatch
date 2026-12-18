"""Loads config.toml and the database settings."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
FAILED_DIR = PACKAGE / "data" / "failed"
SCREENSHOT_DIR = PACKAGE / "docs" / "screenshots"


@dataclass(frozen=True)
class Config:
    origins: tuple[str, ...]
    destinations: dict[str, tuple[str, ...]]  # country (ISO 2) -> candidate airports
    months_ahead: int
    max_searches: int
    pause: tuple[float, float]
    page_timeout_ms: int
    max_bad_pages: int
    slot_hours: int

    def country_of(self, iata: str) -> str:
        return next(c for c, airports in self.destinations.items() if iata in airports)


def load(path: Path = PACKAGE / "config.toml") -> Config:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    limits = raw["limits"]
    return Config(
        origins=tuple(raw["origins"]),
        destinations={c: tuple(a) for c, a in raw["destinations"].items()},
        months_ahead=raw["months_ahead"],
        max_searches=limits["max_searches_per_site"],
        pause=(limits["pause_min_seconds"], limits["pause_max_seconds"]),
        page_timeout_ms=limits["page_timeout_seconds"] * 1000,
        max_bad_pages=limits["max_bad_pages_in_a_row"],
        slot_hours=raw["schedule"]["slot_hours"],
    )


def read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines()
             if "=" in line and not line.lstrip().startswith("#"))
    return {k.strip(): v.strip().strip("\"'") for k, v in pairs}


def database_settings() -> dict[str, str]:
    """POSTGRES_* from the environment, else from the repository's .env (read only)."""
    env = {**read_env_file(PACKAGE.parent / ".env"), **os.environ}
    missing = [k for k in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB") if not env.get(k)]
    if missing:
        raise RuntimeError(f"missing in .env: {', '.join(missing)}")
    return {
        "host": env.get("POSTGRES_HOST") or "localhost",
        "port": env.get("POSTGRES_PORT") or "5432",
        "user": env["POSTGRES_USER"],
        "password": env["POSTGRES_PASSWORD"],
        "dbname": env["POSTGRES_DB"],
    }
