"""Runs the searches: one site after the other, one tab, with pauses, in a fresh browser context per site."""
from __future__ import annotations

import random
import re
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import Browser, Error as PlaywrightError, sync_playwright

from .config import FAILED_DIR, Config
from .db import Database
from .models import SearchFailed
from .planner import Search, plan
from .sites import SITES


def save_failed(site: str, search: Search, raw: str, folder: Path = FAILED_DIR) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    suffix = "html" if re.match(r"\s*<", raw) else "json"
    path = folder / f"{stamp}_{site}_{search.origin}-{search.destination}_{search.month:%Y-%m}.{suffix}"
    path.write_text(raw, encoding="utf-8")
    return path


def run_status(searches: int, ok: int) -> str:
    if ok == 0:
        return "failed"
    return "success" if ok == searches else "partial"


def run_site(browser: Browser, name: str, searches: list[Search], cfg: Config, db: Database | None, run_id,
             screenshot_dir: Path | None) -> dict:
    """Searches one site. Returns its counters and note for scrape.run."""
    done = ok = saved = bad_in_a_row = 0
    errors: list[str] = []
    # A new context is an incognito window: no profile, no cookies, no storage.
    context = browser.new_context(locale="pt-BR", timezone_id="America/Sao_Paulo",
                                  viewport={"width": 1366, "height": 900})
    try:
        site = SITES[name](context.new_page(), cfg.page_timeout_ms)
        for i, s in enumerate(searches):
            if i:
                time.sleep(random.uniform(*cfg.pause))
            label = f"{name} {s.origin}-{s.destination} {s.month:%Y-%m}"
            fares, outcome, detail = [], "ok", None
            try:
                fares = site.search(s.origin, s.destination, s.month)
            except SearchFailed as e:
                outcome, detail = e.outcome, e.detail
                if e.raw:
                    detail += f" (raw page: {save_failed(name, s, e.raw).name})"
            except PlaywrightError as e:
                first_line = str(e).splitlines()[0]
                outcome, detail = "parse_error", f"{type(e).__name__}: {first_line}"
            moment = datetime.now(timezone.utc)
            done += 1
            new_rows = 0
            if db:
                db.save_search(run_id, name, s, site.url, site.http_status, outcome, detail, moment)
                if fares:
                    new_rows = db.save_fares(run_id, s.country, fares, moment)
            saved += new_rows
            if outcome == "ok":
                ok += 1
                bad_in_a_row = 0
                low = min(fares, key=lambda f: f.price)
                print(f"{label}: {len(fares)} fares, {new_rows} new rows, "
                      f"lowest {low.currency} {low.price} on {low.departure_date}", flush=True)
            else:
                bad_in_a_row += 1
                errors.append(f"{s.origin}-{s.destination}: {outcome}: {detail}")
                print(f"{label}: {outcome}: {detail}", flush=True)
            if screenshot_dir and i == 0:
                screenshot_dir.mkdir(parents=True, exist_ok=True)
                site.page.screenshot(path=screenshot_dir / f"{name}.png")
            site.page.goto("about:blank")  # some pages keep reloading themselves: never leave one open
            if bad_in_a_row >= cfg.max_bad_pages:
                errors.append(f"stopped after {bad_in_a_row} bad pages in a row")
                print(f"{name}: {errors[-1]}", flush=True)
                break
    finally:
        context.close()
    return {"searches": done, "ok": ok, "saved": saved, "errors": errors}


def run(cfg: Config, db: Database | None, sites: list[str], max_searches: int, headed: bool,
        screenshot_dir: Path | None = None) -> str:
    run_id = uuid4()
    searches = plan(cfg, datetime.now(timezone.utc), max_searches)
    if db:
        db.start_run(run_id, socket.gethostname(), headed, sites)
    notes: dict[str, dict] = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=not headed)
            try:
                for name in sites:
                    notes[name] = {"searches": 0, "ok": 0, "saved": 0, "errors": ["interrupted"]}
                    notes[name] = run_site(browser, name, searches, cfg, db, run_id, screenshot_dir)
            finally:
                browser.close()
    finally:
        total = {k: sum(n[k] for n in notes.values()) for k in ("searches", "ok", "saved")}
        status = run_status(total["searches"], total["ok"])
        if db:
            db.finish_run(run_id, total["searches"], total["saved"], status, notes)
    print(f"run {run_id}: {status}, {total['searches']} searches, {total['ok']} ok, {total['saved']} new rows", flush=True)
    return status
