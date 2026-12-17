# Deploying FareWatch on one public server

This runs the whole FareWatch stack 24/7 on one small cloud server, the same `docker compose` setup as
on your laptop, with one addition: **Caddy**, a web server that puts the dashboard on the internet over
HTTPS and renews its certificate by itself.

```
                    internet
                       │  only ports 80 and 443 are open
                       ▼
             ┌──────────────────┐
             │ Caddy (HTTPS)    │  https://<your domain>  →  dashboard only
             └────────┬─────────┘
                      ▼
   ┌───────────── server (127.0.0.1 only) ────────────────────────────┐
   │ Streamlit dashboard :8501  (read-only DB login)                   │
   │ n8n :5678 · Redpanda Console :8080 · Postgres :5432 · Kafka :19092│  ← you, through an SSH tunnel
   │ Redpanda · dbt runner                                             │
   └───────────────────────────────────────────────────────────────────┘
```

**What is public:** only the dashboard. It reads the database with the `dashboard` login, which only has
the read-only `farewatch_reader` role (see `db/migrations/V001__init.sql` and `db/migrate.sh`), and visitors get Streamlit's viewer menu without
rerun / clear-cache buttons or tracebacks.

**What stays private:** n8n (it holds your API keys), the Redpanda Console, Postgres and Kafka. Their
ports are bound to `127.0.0.1` in `docker-compose.yml`, so they cannot be reached from the internet
even if a firewall rule is wrong. You open them from your own computer with an SSH tunnel (step 9).

Files involved: `docker-compose.prod.yml` (the production overlay), `deploy/Caddyfile`,
`deploy/bootstrap-server.sh` (one-time server setup), `deploy/backup.sh`, and the `prod-*` targets in the
`Makefile`.

---

## Choosing a server

The stack needs about **3 GB of RAM** at rest (Redpanda is capped at 1 GB in the production overlay),
2 CPUs and ~20 GB of disk. A server with **4 GB of RAM or more** is the minimum.

| Option | Cost | Notes |
|---|---|---|
| **Oracle Cloud Always Free, Ampere A1 (recommended)** | $0 | ARM server, up to 2 OCPU + 12 GB RAM in total (Oracle cut this from 4/24 in June 2026). Has a **São Paulo** region, close to you and your users. Sign-up needs a credit card for identity checks; free resources are not charged. A1 capacity is sometimes "out of capacity" in a region: retry later or at another time of day. |
| Any VPS with ≥ 4 GB RAM (fallback) | about US$6–25 / month | Hetzner's cheapest CX/CAX plans (from €5.99/month incl. IPv4) are EU-only and have been showing "currently unavailable" since September 2026. DigitalOcean, Vultr, Linode, Contabo and Magalu Cloud all work the same way: pick Ubuntu 24.04 and ≥ 4 GB RAM. |

**Oracle idle rule.** Oracle may reclaim an Always Free instance that is idle for 7 days, meaning all
three of: 95th-percentile CPU < 20 %, network < 20 % and (A1 only) memory < 20 %. FareWatch's memory use
keeps it above the memory line if the instance is not oversized, so create it with **2 OCPU and 8 GB**,
not 12 GB (20 % of 8 GB is 1.6 GB; the stack uses more than that). Check with `free -h` after a day.

All images used are published for both `amd64` and `arm64` (Caddy's official image lists `arm64v8`;
TimescaleDB, Redpanda, Redpanda Console and n8n publish multi-arch images; the dashboard and dbt images are
built locally from `python:3.12-slim`). If `make prod-up` ever fails with `no matching manifest for
linux/arm64`, use an x86 (amd64) server instead.

## Choosing a domain (HTTPS needs one)

Let's Encrypt only issues certificates for a hostname, not a bare IP, so the dashboard needs a name.

- **Free, to start: DuckDNS** (`yourname.duckdns.org`). Sign in at duckdns.org, create a subdomain, and
  set its IP to the server's public IP. DuckDNS has had outages in the past; if it is down when the
  certificate renews, Caddy retries on its own.
- **Recommended once people use it: your own domain** (about US$10 / year for a `.com`; `.com.br` at
  registro.br is similar). Buy it from any registrar (Cloudflare Registrar, Porkbun, Namecheap,
  registro.br) and add one **A record**: `farewatch` → server IP (or `@` for the bare domain). If you use
  Cloudflare DNS, set the record to **DNS only (grey cloud)** at first, so Caddy can get its certificate.

Caddy handles HTTPS automatically: it gets the certificate on first start, renews it before it expires,
and redirects `http://` to `https://`. Nothing to install or schedule.

---

## Step by step

Everything below is done by you: creating accounts, servers and domains, and anything that costs money.
Commands marked **(server)** run on the server over SSH; **(laptop)** on your computer.

### 1. Create the server (Oracle Cloud)

1. Sign up at <https://www.oracle.com/cloud/free/>. Choose **Brazil East (São Paulo)** as the home
   region; it cannot be changed later, and Always Free resources only exist in the home region.
2. Console → **Compute → Instances → Create instance**.
   - **Image:** Canonical Ubuntu 24.04.
   - **Shape:** Ampere → `VM.Standard.A1.Flex`, **2 OCPU, 8 GB** memory.
   - **Networking:** keep "Create new virtual cloud network" and **Assign a public IPv4 address**.
   - **SSH keys:** upload your public key (`~/.ssh/id_ed25519.pub`; create one with
     `ssh-keygen -t ed25519` if you have none).
   - **Boot volume:** 50 GB is fine.
3. Click **Create**. If it says *Out of capacity*, try again later; it usually clears within hours to days.
4. Open the cloud firewall: instance page → **Primary VNIC → Subnet → Security list → Add ingress rules**:
   - Source `0.0.0.0/0`, TCP, destination port `80`
   - Source `0.0.0.0/0`, TCP, destination port `443`
   - (optional, for HTTP/3) Source `0.0.0.0/0`, UDP, destination port `443`

   Do **not** add 5678, 8080, 5432 or 19092.
5. Copy the instance's **public IP address**.

*Other provider:* create an Ubuntu 24.04 server with ≥ 4 GB RAM and your SSH key, open ports 22, 80 and
443 in its firewall panel if it has one, and note the public IP.

### 2. Point the domain at the server

Create the DuckDNS subdomain or the A record from the section above, with the server's public IP.
Check it from your laptop before going on:

```bash
# (laptop)
nslookup farewatch.duckdns.org      # must print the server's IP
```

### 3. Log in and get the code

```bash
# (laptop)
ssh ubuntu@<server-ip>              # Oracle's user is "ubuntu"; most VPS use "root"

# (server)
git clone https://github.com/Gustafranca/FareWatch.git
cd FareWatch
```

If the repository is private, create a read-only deploy key or a fine-grained token on GitHub first.

### 4. Install Docker and lock down the firewall

```bash
# (server)
sudo bash deploy/bootstrap-server.sh
exit                                 # log out and back in so docker works without sudo
ssh ubuntu@<server-ip>
cd FareWatch && docker compose version
```

The script installs Docker from Docker's own repository, allows only SSH, HTTP and HTTPS (it handles
Oracle's own iptables rules), adds a 2 GB swap file on small servers and turns on automatic security
updates.

### 5. Write `.env`

```bash
# (server)
cp .env.example .env
nano .env
```

Fill it in like your local `.env`, with these production values:

| Variable | Value |
|---|---|
| `POSTGRES_PASSWORD`, `DASHBOARD_DB_PASSWORD`, `N8N_ENCRYPTION_KEY` | **new** long random values: `openssl rand -hex 24` for each. Do not reuse your laptop's. |
| `POSTGRES_USER` / `POSTGRES_DB` | e.g. `farewatch` / `farewatch` |
| `SERPAPI_API_KEY`, `TRAVELPAYOUTS_TOKEN`, `GEMINI_API_KEY` (or `ANTHROPIC_API_KEY`) | your real keys |
| `LLM_PROVIDER`, `LLM_MODEL` | as on your laptop, e.g. `gemini` / `gemini-3.8-flash` |
| `ADVISOR_MODE` | `live` |
| `COLLECTOR_DRY_RUN` | `false` |
| `BASE_CURRENCY` | `BRL` |
| `FAREWATCH_DOMAIN` | the hostname from step 2, e.g. `farewatch.duckdns.org` |
| `ACME_EMAIL` | your email, for Let's Encrypt expiry notices |

Then `chmod 600 .env`. Keep the `N8N_ENCRYPTION_KEY` somewhere safe (a password manager): without it the
credentials stored in n8n cannot be decrypted, even from a backup.

### 6. Start everything

```bash
# (server)
make prod-up       # builds, migrates, creates topics, starts all services + Caddy, waits for healthchecks
make prod-seed     # reference data, your watchlist, n8n credentials and workflows (safe to re-run)
make prod-ps       # every service should be "healthy"
```

The first start takes a few minutes (image downloads and builds). Caddy requests the certificate as soon
as it starts; follow it with `docker compose -f docker-compose.yml -f docker-compose.prod.yml logs caddy`.

### 7. Check it

- Open `https://<your domain>` in a browser: the dashboard loads with a padlock.
- From your laptop, confirm the private ports are closed (each must fail or time out):

  ```bash
  # (laptop)
  curl -m 5 http://<server-ip>:5678    # n8n
  curl -m 5 http://<server-ip>:8080    # Redpanda Console
  nc -vz -w 5 <server-ip> 5432          # Postgres
  ```

- Data appears as the Collector runs (hourly). To check the whole system on the server, the validation
  suite works there too: `make validate` (needs `pip install -r requirements-validation.txt`).

### 8. Nightly backups

```bash
# (server)
make backup                          # try it once; files go to ~/farewatch-backups
crontab -e                           # add this line:
30 3 * * * cd $HOME/FareWatch && bash deploy/backup.sh >> $HOME/farewatch-backup.log 2>&1
```

Backups are kept 14 days. Copy them off the server now and then, e.g.
`scp -r ubuntu@<server-ip>:farewatch-backups ./` from your laptop. Restore one with:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T timescaledb \
  sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < ~/farewatch-backups/farewatch-<stamp>.dump
```

On Oracle you can also schedule boot-volume backups (5 are free) under the instance's **Boot volume →
Backup policies**.

### 9. Reach n8n and the Redpanda Console privately

They are never exposed. Open an SSH tunnel from your laptop and use them as if they were local:

```bash
# (laptop)
ssh -N -L 5678:127.0.0.1:5678 -L 8080:127.0.0.1:8080 ubuntu@<server-ip>
```

Then open <http://localhost:5678> (n8n) and <http://localhost:8080> (Redpanda Console). Close them with
Ctrl+C. Use the same trick for `psql` (`-L 5432:127.0.0.1:5432`), or run `make psql` on the server.

### 10. Updating

```bash
# (server)
cd ~/FareWatch
git pull
make prod-up        # rebuilds what changed and restarts it; data volumes are kept
make prod-seed      # only if migrations, the watchlist or n8n workflows changed
```

---

## Sharing it with other people: the SerpApi limit

The dashboard is read-only and shows **your** watchlist (`db/seed/02_watchlist.sql`). Visitors can look
at every route you watch, but they cannot add their own.

Adding routes for other people is where the free plans run out. SerpApi's free plan gives **250 searches
a month**, and FareWatch keeps 25 in reserve, so about **225** are usable. Each watched route costs
roughly 4 calendar searches a month plus 15–60 tracking searches (2 candidate days, every 1–3 days), so
**the current 5 routes already use most of the budget**. The Collector never goes over: its quota guard
(`ops.reserve_quota`) spreads what is left evenly over the remaining days, so extra routes don't fail,
but every route gets refreshed less often and the prices get staler.

To share with more people, you would need one of:

- a paid SerpApi plan, then raise `monthly_limit` in `ops.quota_plan` (`db/seed/01_reference.sql`) to match;
- or a small set of popular routes chosen by you, shared by everyone, rather than routes per user;
- or lean more on Travelpayouts (cached Aviasales prices) for extra routes and keep SerpApi for your own.

Letting visitors add routes themselves would also need sign-in and a per-user cap in the dashboard, which
FareWatch does not have today.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Browser shows a certificate error | DNS does not point at the server yet, or ports 80/443 are closed in the cloud security list. Check `nslookup` and step 1.4, then `docker compose ... restart caddy`. |
| `make prod-up` says `set FAREWATCH_DOMAIN in .env` | Fill in `FAREWATCH_DOMAIN` and `ACME_EMAIL` (step 5). |
| Dashboard loads but stays "Connecting" | A proxy in front (e.g. Cloudflare orange cloud) is blocking websockets. Switch the record to DNS only, or enable WebSockets in Cloudflare. |
| Server is slow or services restart | `free -h` and `docker stats`; a 4 GB server needs the swap file from step 4. |
| Instance disappeared on Oracle | It was reclaimed as idle or over the free limits; see "Oracle idle rule" above and restore from backup. |
