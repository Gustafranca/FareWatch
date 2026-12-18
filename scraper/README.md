# FareWatch Scraper

Opens a clean private browser window, reads the cheapest one-way fares from Brazil to Portugal, Spain, France, Italy and China on public flight search sites, and stores them in the `scrape` schema of the FareWatch database. It is separate from the API pipeline: n8n, dbt and the dashboard do not use it.

Design choices, live results and risks are in [docs/REPORT.md](docs/REPORT.md) (Portuguese).

## Setup

You need Python 3.12 and the FareWatch stack running (`make up`, which also applies `V006__scrape.sql`). Run everything from the repository root.

Windows (PowerShell):

```powershell
py -V:3.12 -m venv "$HOME\farewatch-venv"
& "$HOME\farewatch-venv\Scripts\pip.exe" install -r scraper\requirements.txt
& "$HOME\farewatch-venv\Scripts\playwright.exe" install chromium
```

Linux or macOS:

```bash
python3.12 -m venv ~/farewatch-venv
~/farewatch-venv/bin/pip install -r scraper/requirements.txt
~/farewatch-venv/bin/playwright install chromium
```

The database settings are the `POSTGRES_*` values of the repository's `.env`, which is only read.

## Use

With the virtual environment active:

```
python -m scraper run --headed                  # Skyscanner, then Kayak
python -m scraper run --sites kayak             # one site, no window
python -m scraper run --max-searches 3          # at most 3 searches per site
python -m scraper run --dry-run                 # opens the sites and prints, writes nothing to the database
python -m scraper status                        # last runs, rows per site, last errors
python -m pytest scraper/tests                  # the database tests are skipped when the stack is down
```

Origins, airports, pauses and limits are in [config.toml](config.toml).

| Site | Default | What one search gives | Notes |
|---|---|---|---|
| `skyscanner` | yes | lowest price of each day, up to about 12 months | needs `--headed`; shows a CAPTCHA after one or two searches |
| `kayak` | yes | up to 10 cheapest one-way fares found by its users in the last days | works without a window; small routes may have no page |
| `google_flights` | no | price calendar | has not returned a price yet, see the report |

When a site shows a CAPTCHA, a block, an empty result or an unreadable page twice in a row, the run leaves that site and records why in `scrape.run.site_notes`. The scraper never tries to solve or get around a CAPTCHA.

## Schedule

Every 4 hours, with a random delay of 0 to 30 minutes. Each run searches the next slice of the routes, so a route comes back at different hours of the day. Nothing is installed for you.

**Windows Task Scheduler.** In PowerShell, from the repository root:

```powershell
$python = "$HOME\farewatch-venv\Scripts\python.exe"
$action = New-ScheduledTaskAction -Execute $python -Argument "-m scraper run --headed" -WorkingDirectory (Get-Location).Path
$trigger = New-ScheduledTaskTrigger -Once -At "00:00" -RepetitionInterval (New-TimeSpan -Hours 4) -RandomDelay (New-TimeSpan -Minutes 30)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "FareWatch Scraper" -Action $action -Trigger $trigger -Settings $settings
```

The task runs while you are signed in to Windows, because `--headed` needs a desktop. Docker Desktop must be running too. To remove it: `Unregister-ScheduledTask -TaskName "FareWatch Scraper"`.

**cron** (`crontab -e`). Without a desktop, only Kayak works:

```cron
SHELL=/bin/bash
0 */4 * * * sleep $((RANDOM \% 1800)); cd /path/to/FareWatch && ~/farewatch-venv/bin/python -m scraper run --sites kayak >> ~/farewatch-scraper.log 2>&1
```

## Data

| Table or view (`scrape.`) | Content |
|---|---|
| `run` | one row per run, with the notes of each site |
| `search` | one row per page opened, with its outcome |
| `fare_observation` | hypertable of fares |
| `v_latest_fare` | latest price per site, route and departure date |
| `v_cheapest_city_per_country` | cheapest city of each country per departure date |
| `v_cheapest_pairs` | cheapest origin-destination pairs |
| `v_price_by_purchase_weekday`, `v_price_by_purchase_hour` | minimum price, and average index against the same flight at other moments |
| `v_price_by_lead_time` | price by how far ahead the ticket is bought |

Three times matter in `fare_observation`:

- `captured_at`: when the scraper read the page.
- `observed_at`: `captured_at` cut to the start of the hour. It is part of the unique key, which is how the database refuses a second row in the same hour.
- `quoted_at`: when the site itself last saw the price. Kayak fares can be several days old. The purchase-time views use this time when it exists, and count each quote once.

## When a parser breaks

1. `python -m scraper status` shows `parse_error` and the name of the saved page.
2. Open that file in `scraper/data/failed/` (never committed) and look for where the prices moved.
3. Fix `parse` in `scraper/sites/<site>.py`, put a cut-down copy of the page in `scraper/tests/fixtures/`, and run the tests.

To add a site, write a class with `name` and `search` in `scraper/sites/` and register it in `scraper/sites/__init__.py`.
