#!/usr/bin/env python3
"""validate-dashboard: load the Streamlit app and its 5 pages in headless Chromium (Playwright for
Node, probe.cjs) and check: no Streamlit exception, every chart shows data or an empty state, a
"data as of" timestamp is present, and insight cards show the numbers stored in core.insights.
Read-only: it only reads the pages and SELECTs from core.insights."""
import json
import os
import pathlib
import re
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts" / "validation"))
from fwcheck import FAIL, NOT_BUILT, PASS, REPO, SKIP, Suite, check, env, named, pg_connect, sh  # noqa: E402

BASE = os.environ.get("FW_DASHBOARD_URL", "http://127.0.0.1:8501").rstrip("/")
# docs/PLAN.md section 1: dashboard/pages/
PAGES = ["1_Overview", "2_Best_prices", "3_Best_times", "4_Trends", "5_Pipeline_health"]
PAGES_DIR = REPO / "dashboard" / "pages"
CACHE: dict = {}


def page_url(stem: str) -> str:
    return f"{BASE}/{re.sub(r'^[0-9]+_', '', stem)}"


def built_pages() -> list[str]:
    return [p for p in PAGES if (PAGES_DIR / f"{p}.py").exists()]


def probe(urls: list[str]) -> dict[str, dict]:
    todo = [u for u in urls if u not in CACHE]
    if todo:
        node = shutil.which("node")
        if not node:
            raise RuntimeError("node not found (Playwright for Node is required)")
        p = sh([node, str(HERE / "probe.cjs"), *todo], timeout=60 + 60 * len(todo), cwd=HERE)
        for line in p.stdout.splitlines():
            if line.startswith("{"):
                r = json.loads(line)
                CACHE[r["url"]] = r
        missing = [u for u in todo if u not in CACHE]
        if missing:
            raise RuntimeError(f"probe.cjs returned nothing for {missing}: {p.stderr.strip()[-300:]}")
    return {u: CACHE[u] for u in urls}


def render_problem(r: dict) -> str | None:
    if r.get("fatal"):
        return r["fatal"]
    if r.get("status") != 200:
        return f"HTTP {r.get('status')}"
    if r["exceptions"] or r["traceback"]:
        return "Streamlit exception: " + (r["exceptions"][0] if r["exceptions"] else "Traceback in page text")
    if r["errors"]:
        return "st.error shown: " + r["errors"][0]
    return None


@named("dashboard.app_shell")
def app_shell():
    r = probe([BASE + "/"])[BASE + "/"]
    prob = render_problem(r)
    return check("dashboard.app_shell", prob is None, f"playwright goto {BASE}/",
                 prob or f"HTTP 200, title={r['title']!r}, no exception")


@named("dashboard.pages_render")
def pages_render():
    out = [SKIP(f"dashboard.page.{p}", NOT_BUILT.format(5), f"ls dashboard/pages/{p}.py") for p in PAGES if p not in built_pages()]
    urls = {p: page_url(p) for p in built_pages()}
    res = probe(list(urls.values())) if urls else {}
    for p, u in urls.items():
        prob = render_problem(res[u])
        out.append(check(f"dashboard.page.{p}", prob is None, f"playwright goto {u}", prob or "rendered, no exception"))
    return out


@named("dashboard.charts")
def charts():
    pages = built_pages()
    if not pages:
        return SKIP("dashboard.charts", NOT_BUILT.format(5))
    res = probe([page_url(p) for p in pages])
    out = []
    for p in pages:
        r = res[page_url(p)]
        if r.get("fatal"):
            out.append(FAIL(f"dashboard.charts.{p}", f"playwright {page_url(p)}", r["fatal"]))
            continue
        empty_chart_slots = r["charts"] - r["chartsWithData"]
        ok = (r["charts"] > 0 or r["emptyStates"]) and (empty_chart_slots == 0 or len(r["emptyStates"]) >= 1)
        out.append(check(f"dashboard.charts.{p}", bool(ok), f"playwright {page_url(p)} (chart DOM)",
                         f"charts={r['charts']} with_data={r['chartsWithData']} empty_states={len(r['emptyStates'])}"))
    return out


@named("dashboard.data_as_of")
def data_as_of():
    pages = built_pages()
    if not pages:
        return SKIP("dashboard.data_as_of", NOT_BUILT.format(5))
    res = probe([page_url(p) for p in pages])
    return [check(f"dashboard.data_as_of.{p}", bool(res[page_url(p)].get("dataAsOf")), f"playwright {page_url(p)} text",
                  res[page_url(p)].get("dataAsOf") or "no 'data as of' text on the page") for p in pages]


def _number_forms(x) -> set[str]:
    """Ways a number may be printed on a card: 1234.5 -> 1234.5, 1234.50, 1,234.50, 1.234,50, 1235, 1,235."""
    f = float(x)
    forms = {f"{f:g}", f"{f:.2f}", f"{f:,.2f}", f"{f:,.0f}", f"{round(f)}",
             f"{f:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")}
    if 0 <= f <= 1:
        forms |= {f"{f * 100:.0f}%", f"{f * 100:.1f}%"}
    return forms


@named("dashboard.insight_cards")
def insight_cards():
    pages = built_pages()
    if not pages:
        return SKIP("dashboard.insight_cards", NOT_BUILT.format(5))
    with pg_connect("reader", autocommit=True) as c, c.cursor() as cur:
        cur.execute("""SELECT DISTINCT ON (watch_id, departure_date) insight_id, recommendation, confidence, evidence
                         FROM core.insights ORDER BY watch_id, departure_date, generated_at DESC""")
        rows = cur.fetchall()
    if not rows:
        return SKIP("dashboard.insight_cards", "core.insights is empty (insights arrive in Phase 4)")
    text = "\n".join(r.get("text", "") for r in probe([page_url(p) for p in pages]).values())
    out = []
    for iid, rec, conf, ev in rows:
        nums = {"confidence": conf, **{k: v for k, v in (ev or {}).items() if v is not None}}
        missing = [k for k, v in nums.items() if not any(f in text for f in _number_forms(v))]
        ok = rec in text and not missing
        out.append(check(f"dashboard.insight.{str(iid)[:8]}", ok, "core.insights vs page text (as farewatch_reader)",
                         f"{rec} + {len(nums)} numbers" + (f"; not shown: {missing}" if missing else " all shown")))
    return out


CHECKS = [app_shell, pages_render, charts, data_as_of, insight_cards]
SUITE = Suite("validate-dashboard", CHECKS)

if __name__ == "__main__":
    sys.exit(SUITE.main())
