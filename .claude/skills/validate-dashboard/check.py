#!/usr/bin/env python3
"""validate-dashboard: load the Streamlit app and its 6 pages in headless Chromium (Playwright for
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

# docs/PLAN.md section 1 names the 6 pages. The app may declare them as dashboard/pages/N_Name.py files
# or with st.navigation([st.Page("views/x.py", title="Name"), ...]) in dashboard/app.py; both are found.
PAGES = ["1_Overview", "2_Best_prices", "3_Best_times", "4_Based_on_history", "5_Trends", "6_Pipeline_health"]
PAGES_DIR = REPO / "dashboard" / "pages"
APP = REPO / "dashboard" / "app.py"
CACHE: dict = {}


def base() -> str:
    return os.environ.get("FW_DASHBOARD_URL", "http://127.0.0.1:8501").rstrip("/")


def _title(stem: str) -> str:
    return re.sub(r"^[0-9]+_", "", stem).replace("_", " ").lower()


def _st_pages() -> dict[str, tuple[str, bool]]:
    """title (lower) -> (url path, is default) from st.Page(...) calls in dashboard/app.py."""
    if not APP.exists():
        return {}
    out = {}
    for m in re.finditer(r"st\.Page\(\s*[\"']([^\"']+)[\"']([^)]*)\)", APP.read_text()):
        path, rest = m.group(1), m.group(2)
        t = re.search(r"title\s*=\s*[\"']([^\"']+)", rest)
        u = re.search(r"url_path\s*=\s*[\"']([^\"']+)", rest)
        title = (t.group(1) if t else pathlib.Path(path).stem.replace("_", " ")).lower()
        url = u.group(1) if u else re.sub(r"^[0-9]+_", "", pathlib.Path(path).stem)
        out[title] = (url, bool(re.search(r"default\s*=\s*True", rest)))
    return out


def page_url(stem: str) -> str:
    sp = _st_pages().get(_title(stem))
    if sp:
        return f"{base()}/" if sp[1] else f"{base()}/{sp[0]}"
    return f"{base()}/{re.sub(r'^[0-9]+_', '', stem)}"


def built_pages() -> list[str]:
    sp = _st_pages()
    return [p for p in PAGES if (PAGES_DIR / f"{p}.py").exists() or _title(p) in sp]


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
    r = probe([base() + "/"])[base() + "/"]
    prob = render_problem(r)
    return check("dashboard.app_shell", prob is None, f"playwright goto {base()}/",
                 prob or f"HTTP 200, title={r['title']!r}, no exception")


@named("dashboard.pages_render")
def pages_render():
    out = [SKIP(f"dashboard.page.{p}", NOT_BUILT.format(5), f"ls dashboard/pages/{p}.py; st.Page in dashboard/app.py")
           for p in PAGES if p not in built_pages()]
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
    out = []
    for p in pages:
        r, n, cmd = res[page_url(p)], f"dashboard.data_as_of.{p}", f"playwright {page_url(p)} text"
        if r.get("dataAsOf"):
            out.append(PASS(n, cmd, r["dataAsOf"]))
        elif r.get("chartsWithData", 0) == 0 and r.get("emptyStates"):
            # Nothing to stamp: the page shows only its empty state. validate-pipeline re-runs these
            # checks on its disposable stack, where every page has data.
            out.append(SKIP(n, f"page shows only its empty state ({r['emptyStates'][0][:60]}…); no data on this stack to stamp", cmd))
        else:
            out.append(FAIL(n, cmd, f"charts with data={r.get('chartsWithData')} but no 'as of' timestamp on the page"))
    return out


def _number_forms(x) -> set[str]:
    """Ways a number may be printed on a card: 1234.5 -> 1234.5, 1234.50, 1,234.50, 1.234,50, 1235, 1,235."""
    f = float(x)
    forms = {f"{f:g}", f"{f:.2f}", f"{f:,.2f}", f"{f:,.0f}", f"{round(f)}",
             f"{f:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
             f"{f:,.0f}".replace(",", "."), f"{f:.2f}".replace(".", ",")}
    if -1 <= f <= 1:
        forms |= {f"{f * 100:.0f}%", f"{f * 100:.1f}%", f"{f * 100:+.0f}%", f"{f * 100:+.1f}%", f"{f:.2f}", f"{f:.3f}"}
    return forms


CARD_FIELDS = ("current_min_price", "typical_low", "typical_high")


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
        return SKIP("dashboard.insight_cards", "core.insights is empty on this stack (validate-pipeline checks the cards on its disposable stack, which has insights)")
    text = "\n".join(r.get("text", "") for r in probe([page_url(p) for p in pages]).values())
    out = []
    for iid, rec, conf, ev in rows:
        # The numbers a card prints as text. The full evidence table sits in a collapsed expander drawn
        # by st.dataframe on a canvas, so it is not readable as page text and is not compared here.
        nums = {"confidence": conf, **{k: v for k, v in (ev or {}).items() if v is not None and k in CARD_FIELDS}}
        missing = [k for k, v in nums.items() if not any(f in text for f in _number_forms(v))]
        ok = rec in text and not missing
        out.append(check(f"dashboard.insight.{str(iid)[:8]}", ok, "core.insights vs page text (as farewatch_reader)",
                         f"{rec} + {len(nums)} numbers" + (f"; not shown: {missing}" if missing else " all shown")))
    return out


CHECKS = [app_shell, pages_render, charts, data_as_of, insight_cards]
SUITE = Suite("validate-dashboard", CHECKS)

if __name__ == "__main__":
    sys.exit(SUITE.main())
