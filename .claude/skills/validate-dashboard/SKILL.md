---
name: validate-dashboard
description: Use to check the FareWatch Streamlit dashboard in a real browser — all 6 pages render without exceptions, charts show data or an empty state, "data as of" is shown, insight cards match core.insights.
---

# validate-dashboard

Run from the repository root after `make up`:

```bash
python3 .claude/skills/validate-dashboard/check.py        # FW_DASHBOARD_URL overrides http://127.0.0.1:8501
FW_SCREENSHOT_DIR=/tmp/shots python3 .claude/skills/validate-dashboard/check.py   # also save a PNG per page
```

`probe.cjs` drives headless Chromium with Playwright for Node, which is pre-installed here. It opens each page, waits for Streamlit to finish running, and returns what it found as JSON.

Checks:

- `dashboard.app_shell`: the root page returns 200 with no `stException`, no traceback and no `st.error`.
- `dashboard.page.<page>`: the same for each page in docs/PLAN.md §1 (Overview, Best prices, Best times, Based on history, Trends, Pipeline health). Pages are found either as `dashboard/pages/N_Name.py` or as `st.Page(...)` entries in `dashboard/app.py`, and the URL comes from there. A missing page is SKIP "not built yet (Phase 5)".
- `dashboard.charts.<page>`: the page has charts with drawn data, or shows an empty-state message ("no data", "nothing yet", …).
- `dashboard.data_as_of.<page>`: an "… as of: <time>" stamp, or the `fw.ui.as_of` timestamp shape "dd Mon YYYY, HH:MM (São Paulo)", is present. On a stack with no data, a page that shows only its empty state is SKIP. validate-pipeline re-runs these checks on its disposable stack, where every page has data.
- `dashboard.insight_cards`: for the latest insight per watch in `core.insights` (read as `farewatch_reader`), the recommendation, confidence and the card's printed numbers (current price, typical low and high) appear in the page text. Common formats are accepted (1234.50, 1,234.50, 1.234, 85%). The full evidence table is drawn on a canvas inside a collapsed expander, so it can't be read as text and isn't compared. Evidence correctness is checked against `core.fare_signal` in validate-pipeline.

Read-only. A failing check is a finding: report it.
