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
| **Contabo Cloud VPS 10 (recommended)** | about €4.50–5.40 / month (≈ R$30–35) | 4 vCPU, **8 GB RAM**, 75 GB NVMe, x86. International sign-up as an individual (no CNPJ), paid by credit card in euros (your bank adds IOF). Monthly billing, cancel any time. No Brazil region: pick **US East**, which is fine for a dashboard. |
| Hostinger KVM 2 (if you prefer paying in reais) | R$43.99 / month on a 24-month plan, paid up front (≈ R$1,056); renews at R$77.99 | 2 vCPU, 8 GB RAM, 100 GB NVMe. Pix, boleto or card in up to 12 instalments; has a Brazil location. The 4 GB KVM 1 (R$29.99, 1 vCPU) also runs the stack, with less headroom. |
| Oracle Cloud Always Free | $0 | Since about November 2026 the Brazil sign-up only offers the **Corporate** customer type, which requires a CNPJ; a CPF is rejected. Only an option if you have a CNPJ or Oracle brings back individual sign-ups. Its free ARM server (2 OCPU, 12 GB) would run FareWatch. |

Hetzner's cheapest plans would also fit but have shown "currently unavailable" since September 2026.
Any other provider works the same way: Ubuntu 24.04, at least 4 GB RAM (8 GB is comfortable), your SSH key.

All images used are published for `amd64` (Contabo, Hostinger) and `arm64` (Oracle A1). The dashboard and
dbt images are built locally from `python:3.12-slim`.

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

### 1. Create the server (Contabo)

1. If you have no SSH key yet, create one on your laptop: `ssh-keygen -t ed25519` (press Enter for the
   defaults). The public key is `~/.ssh/id_ed25519.pub`.
2. Go to <https://contabo.com/en/vps/> and choose **Cloud VPS 10**.
   - **Term:** 1 month (no commitment) or 12 months (a bit cheaper).
   - **Region:** United States (East).
   - **Storage:** NVMe.
   - **Image:** Ubuntu 24.04.
   - **Login:** paste your public key (the content of `id_ed25519.pub`) under SSH key, and set a root
     password you keep in a password manager.
   - Leave add-ons (backup space, extra IPs, private networking, panels) off.
3. Create the account as an individual, pay, and wait for the "your VPS is ready" email (minutes to a
   few hours). It contains the server's **public IP address**.
4. Contabo has no firewall panel to configure by default; `deploy/bootstrap-server.sh` (step 4) turns on
   the server's own firewall with only ports 22, 80 and 443 open.

*Hostinger:* buy the KVM plan, choose Ubuntu 24.04 and the Brazil location in the setup wizard, add your
SSH key, and note the IP. If Hostinger's panel has a firewall, allow 22, 80 and 443 only.

*Oracle (only with a CNPJ):* create a `VM.Standard.A1.Flex` instance with Ubuntu 24.04, 2 OCPU and 8 GB
(8 rather than 12 so normal memory use stays above Oracle's 20 % idle-reclaim line), then add ingress
rules for TCP 80 and 443 in the subnet's security list. Do **not** open 5678, 8080, 5432 or 19092.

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
ssh root@<server-ip>                # Contabo and Hostinger log in as root; Oracle uses "ubuntu"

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
ssh root@<server-ip>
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
`scp -r root@<server-ip>:farewatch-backups ./` from your laptop. Restore one with:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T timescaledb \
  sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < ~/farewatch-backups/farewatch-<stamp>.dump
```

Contabo also sells snapshots and automatic backups as paid add-ons, if you want a whole-server copy.

### 9. Reach n8n and the Redpanda Console privately

They are never exposed. Open an SSH tunnel from your laptop and use them as if they were local:

```bash
# (laptop)
ssh -N -L 5678:127.0.0.1:5678 -L 8080:127.0.0.1:8080 root@<server-ip>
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
