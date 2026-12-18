"""python -m scraper run | status"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg

from . import config, runner
from .db import Database
from .sites import DEFAULT_SITES, SITES


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scraper")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="search the sites and store the fares")
    run.add_argument("--sites", nargs="+", choices=sorted(SITES), default=list(DEFAULT_SITES))
    run.add_argument("--headed", action="store_true", help="show the browser window")
    run.add_argument("--max-searches", type=int, help="searches per site (never above the limit in config.toml)")
    run.add_argument("--dry-run", action="store_true", help="search and print, but write nothing to the database")
    run.add_argument("--screenshots", type=Path, metavar="DIR", help="save the first page of each site to DIR")
    commands.add_parser("status", help="last runs, rows per site and last errors")
    return parser


def print_status(db: Database) -> None:
    for title, rows in db.status().items():
        print(f"== {title}")
        for row in rows:
            print("  " + " | ".join("" if v is None else f"{v:%Y-%m-%d %H:%M %z}" if hasattr(v, "hour") else str(v)
                                    for v in row))
        if not rows:
            print("  (none)")


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    cfg = config.load()
    dry_run = args.command == "run" and args.dry_run
    try:
        db = None if dry_run else Database(config.database_settings())
    except (RuntimeError, psycopg.OperationalError) as e:
        print(f"database not available: {e}", file=sys.stderr)
        return 2
    try:
        if args.command == "status":
            print_status(db)
            return 0
        count = cfg.max_searches if args.max_searches is None else max(1, min(args.max_searches, cfg.max_searches))
        status = runner.run(cfg, db, args.sites, count, args.headed, args.screenshots)
        return 1 if status == "failed" else 0
    finally:
        if db:
            db.close()
