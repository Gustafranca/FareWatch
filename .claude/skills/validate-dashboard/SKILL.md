---
name: validate-dashboard
description: Use to check the FareWatch Streamlit dashboard in a real browser — all 5 pages render without exceptions, charts show data or an empty state, "data as of" is shown, insight cards match core.insights.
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
- `dashboard.page.<page>`: the same for each page in docs/PLAN.md §1 (`1_Overview` … `5_Pipeline_health`). A missing page file is SKIP "not built yet (Phase 5)".
- `dashboard.charts.<page>`: the page has charts with drawn data, or shows an empty-state message ("no data", "nothing yet", …).
- `dashboard.data_as_of.<page>`: the text "data as of …" is present.
- `dashboard.insight_cards`: for the latest insight per watch and date in `core.insights` (read as `farewatch_reader`), the recommendation, confidence and every evidence number appear in the page text. Common number formats are accepted (1234.50, 1,234.50, 1.234,50, 85%).

Read-only. A failing check is a finding: report it.
