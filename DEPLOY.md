# Deploying TAX MIRROR on a Hostinger VPS

One server runs everything with Docker Compose (`docker-compose.prod.yml`):

| Service | What it is | Reachable from |
|---|---|---|
| `web` | Caddy: the built React app + reverse proxy, automatic HTTPS (Let's Encrypt) | the internet, ports 80/443 |
| `backend` | FastAPI on Gunicorn with Uvicorn workers (no reload) | `web` only |
| `db` | PostgreSQL 16 + pgvector, on an internal-only network | `backend` only — never published |

Secrets live only in `.env` on the server. `.env` is git-ignored; never commit it, paste it in chat or send it
in a ticket. After the one-time setup below, every update is `./deploy.sh`.

Commands are for **Ubuntu 24.04** (the Hostinger "Ubuntu 24.04" VPS template). Replace:

- `203.0.113.10` with your VPS IP (hPanel → VPS → Overview),
- `taxmirror.yourdomain.com` with your sub-domain.

---

## 0. What you need

- A Hostinger VPS: **KVM 2 or larger (2 vCPU, 8 GB RAM, 100 GB disk)**. The embedding model (bge-m3) uses about
  2.5 GB of RAM per Gunicorn worker; KVM 1 (4 GB) works only with `GUNICORN_WORKERS=1` and the swap file below.
- A domain you control (at Hostinger or elsewhere).
- An SSH key on your own computer (`ssh-keygen -t ed25519` if you have none).

## 1. DNS

Create an **A record** for the sub-domain pointing at the VPS. At Hostinger: hPanel → Domains → your domain →
DNS / Nameservers → Add record:

| Type | Name | Points to | TTL |
|---|---|---|---|
| A | `taxmirror` | `203.0.113.10` | 300 |

Check it from your computer before step 5 (Caddy needs it to get the certificate):

```bash
dig +short taxmirror.yourdomain.com
```

It must print the VPS IP.

## 2. Prepare the server (once, as root)

```bash
ssh root@203.0.113.10
```

Updates, a firewall, automatic security updates, and swap (headroom for the embedding model):

```bash
apt-get update && apt-get -y upgrade
apt-get install -y ca-certificates curl git ufw unattended-upgrades
dpkg-reconfigure -f noninteractive unattended-upgrades
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw allow 443/udp && ufw --force enable
fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
timedatectl set-timezone UTC
```

Docker Engine and the Compose plugin, from Docker's own repository:

```bash
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" > /etc/apt/sources.list.d/docker.list
apt-get update && apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

A `deploy` user that runs the app (your SSH key copied from root):

```bash
adduser --disabled-password --gecos "" deploy
usermod -aG docker deploy
mkdir -p /home/deploy/.ssh && cp /root/.ssh/authorized_keys /home/deploy/.ssh/
chown -R deploy:deploy /home/deploy/.ssh && chmod 700 /home/deploy/.ssh && chmod 600 /home/deploy/.ssh/authorized_keys
```

Turn off password logins (check first that `ssh deploy@203.0.113.10` works from another terminal):

```bash
sed -i 's/^#\?PasswordAuthentication .*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl restart ssh
```

> Docker publishes only ports 80 and 443 (Caddy). The database has no published port and sits on an
> `internal: true` network, so neither ufw nor Docker exposes it.

## 3. Get the code (as deploy)

```bash
ssh deploy@203.0.113.10
```

```bash
git clone https://github.com/iMohamedMamdouh/TAX-MIRROR.git ~/TAX-MIRROR
```

```bash
cd ~/TAX-MIRROR && git checkout main
```

(Use the branch you deploy from; `deploy.sh` keeps pulling the branch that is checked out.)

## 4. Configure `.env` (on the server only)

```bash
cd ~/TAX-MIRROR && cp .env.example .env && chmod 600 .env
```

Generate the secrets **on the server** and paste each into `.env`:

```bash
openssl rand -hex 24   # → POSTGRES_PASSWORD
```

```bash
openssl rand -hex 32   # → JWT_SECRET
```

```bash
nano .env
```

Set at least:

| Variable | Production value |
|---|---|
| `APP_DOMAIN` | `taxmirror.yourdomain.com` |
| `CORS_ORIGINS` | `https://taxmirror.yourdomain.com` |
| `POSTGRES_PASSWORD` | the first `openssl` value (letters and digits only) |
| `JWT_SECRET` | the second `openssl` value |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | the first staff admin (created at the first start; change the password after logging in) |
| `LLM_API_KEY`, `STT_API_KEY` | your keys (typed in `.env` yourself; empty = template-only answers) |
| `GUNICORN_WORKERS` | `2` on 8 GB RAM, `1` on 4 GB |
| `SENTRY_DSN` | optional, see step 8 |
| `EMBED_ALLOWED_ORIGINS` | optional: sites allowed to embed the chat widget, space-separated |
| `LOAD_SAMPLE_RULES` | `false` (default). The real rules drafted from the official texts are in `rules_data/`; `true` only for tests/demos of the SAMPLE fixtures |

`DATABASE_URL`, `APP_ENV`, `CORPUS_DIR` and `TRUST_PROXY_HEADERS` are set by `docker-compose.prod.yml`;
leave them as they are in `.env`.

## 5. First deploy

```bash
cd ~/TAX-MIRROR && ./deploy.sh
```

`deploy.sh` checks `.env` (refuses example values and short secrets, never prints them), then:
git pull → build the images → start the database → back up (when a previous version is running) →
`alembic upgrade head` → merge the shipped corpus into the corpus volume and index new or changed sources →
restart the app → wait until `/ready` answers. Any failure stops it and leaves the running version in place.

The first run takes 15–30 minutes: it builds the images and downloads the embedding model (~2.3 GB, kept in
the `models` volume). Later runs take a few minutes.

Check from your computer:

```bash
curl -s https://taxmirror.yourdomain.com/health
```

```bash
curl -s https://taxmirror.yourdomain.com/ready
```

Expected: `{"status":"ok",...}` and `{"status":"ready",...,"checks":{"database":"ok","rules":"ok"}}`.
Then open `https://taxmirror.yourdomain.com` (chat) and `https://taxmirror.yourdomain.com/staff` (staff
console; log in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`).

## 6. Nightly backups

The organizers state that teams are responsible for their own backups. `deploy/backup.sh` writes to
`/home/deploy/backups` (or `BACKUP_DIR`):

- `db-<UTC time>.dump` — `pg_dump` of the whole database (custom format; checked with `pg_restore --list`):
  approved rule/bracket versions, audit log, handoff cases, staff accounts, ratings, knowledge chunks;
- `data-<UTC time>.tar.gz` — `rules_data/`, the corpus manifest `sources.json` and reviewed transcripts
  from the production corpus volume, and `registry-export.json` (every version approved in the workflow, as
  plain JSON).

Files older than 7 days (`BACKUP_KEEP_DAYS`) are deleted. No backup contains `.env`.

Install the nightly job (00:15 UTC = 02:15 Cairo) and run it once now:

```bash
mkdir -p /home/deploy/backups && crontab ~/TAX-MIRROR/deploy/crontab.example
```

```bash
~/TAX-MIRROR/deploy/backup.sh && ls -lh /home/deploy/backups
```

The same crontab also runs the official-update watcher every 6 hours. It checks the ETA pages in `WATCH_URLS`,
stores and indexes any new or changed law, and opens a draft in «تحديث القواعد» → «تحديثات رسمية جديدة». Nothing
changes in the chat until a reviewer approves the draft. Run it once by hand to check it works:

```bash
cd ~/TAX-MIRROR && docker compose -f docker-compose.prod.yml --env-file .env exec -T backend python -m app.updates.watch
```

Keep a copy off the server too. From your own computer:

```bash
rsync -av deploy@203.0.113.10:/home/deploy/backups/ ./taxmirror-backups/
```

Keep a copy of `.env` somewhere safe (a password manager), separately from the backups.

### Restore

Database (stops the app, replaces the database with the dump, starts the app):

```bash
cd ~/TAX-MIRROR && docker compose -f docker-compose.prod.yml stop backend web
```

```bash
docker compose -f docker-compose.prod.yml exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < /home/deploy/backups/db-YYYYMMDDTHHMMSSZ.dump
```

```bash
docker compose -f docker-compose.prod.yml up -d --wait
```

Corpus manifest (after restoring the database, if the corpus volume was lost):

```bash
mkdir -p /tmp/restore && tar -xzf /home/deploy/backups/data-YYYYMMDDTHHMMSSZ.tar.gz -C /tmp/restore
```

```bash
docker compose -f docker-compose.prod.yml cp /tmp/restore/corpus/sources.json backend:/data/corpus/sources.json
```

```bash
SKIP_PULL=1 ./deploy.sh
```

(Source files that were uploaded on the server must be uploaded again; files shipped in the repository are
copied back by `deploy.sh`.)

## 7. Updating

Code changes (after they are pushed to the deployed branch):

```bash
cd ~/TAX-MIRROR && ./deploy.sh
```

Rule or bracket changes published by ETA do **not** need a deploy: a reviewer imports, checks and approves
them in the staff console (Updates); every worker picks the approved version up within
`RULES_REFRESH_SECONDS`. To make an approved version permanent in the repository, export it
(`GET /api/staff/updates/export`, or `registry-export.json` in any backup) and commit it to `rules_data/`.

Roll back to an earlier commit:

```bash
cd ~/TAX-MIRROR && git log --oneline -5
```

```bash
git checkout <commit> && SKIP_PULL=1 ./deploy.sh
```

Return to the branch afterwards with `git checkout main`. If the newer version ran a database migration,
restore the backup taken just before it (`deploy.sh` makes one) as in step 6.

## 8. Monitoring

**Uptime (UptimeRobot, free plan).** Add two "HTTP(s)" monitors, interval 5 minutes:

| Monitor | URL | Alert when |
|---|---|---|
| Liveness | `https://taxmirror.yourdomain.com/health` | not 200 — the app process is down |
| Readiness | `https://taxmirror.yourdomain.com/ready` | not 200 (503) — the database is down or no rules are loaded |

Both accept GET and HEAD, need no login, are never cached, and return no user data.

**Errors (Sentry).** Create a Python project at sentry.io, copy its DSN into `SENTRY_DSN` in `.env`, then
`SKIP_PULL=1 ./deploy.sh`. The SDK runs with `send_default_pii=False`, no request bodies and no local
variables; a `before_send` hook removes request data, cookies, headers, query strings and user/server identity,
and passes every remaining string (messages, exception values, breadcrumbs) through the PII shield
(`backend/app/core/monitoring.py`). Releases are tagged with the git commit.

**Logs** (container logs rotate at 5 × 10 MB per service; user text is never logged):

```bash
cd ~/TAX-MIRROR && docker compose -f docker-compose.prod.yml logs -f --tail=100 backend
```

```bash
docker compose -f docker-compose.prod.yml ps
```

## 9. Everyday operations

Restart one service:

```bash
cd ~/TAX-MIRROR && docker compose -f docker-compose.prod.yml restart backend
```

Database shell (read the data; do not change rules here — use the staff console):

```bash
docker compose -f docker-compose.prod.yml exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Check that the configured LLM model ids exist on the host:

```bash
docker compose -f docker-compose.prod.yml exec backend python -m app.llm.check_models
```

Re-index all official sources (after changing the embedding model):

```bash
docker compose -f docker-compose.prod.yml exec backend python -m app.knowledge.ingest --force
```

Disk use (images, volumes, backups):

```bash
docker system df && du -sh /home/deploy/backups
```

## 10. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Browser shows a certificate error; `web` logs mention ACME / challenge | The A record does not point at the VPS yet, or ports 80/443 are closed. Check `dig +short` (step 1) and `ufw status`; Caddy retries by itself. |
| `deploy.sh` waits and then fails on `backend` | `docker compose -f docker-compose.prod.yml logs backend`. Out of memory while loading the model → lower `GUNICORN_WORKERS` or add swap. |
| `/ready` → `"rules":"empty"` | No published rules loaded: check that `rules_data/rules/` (real rules) is in the image and `RULES_DIR` points to it. |
| `/ready` → `"database":"fail"` | `docker compose -f docker-compose.prod.yml ps db`; check `POSTGRES_*` in `.env` were not changed after the first start (the password is fixed when the volume is created). |
| Answers say the assistant runs in limited mode | The LLM host is unreachable or `LLM_API_KEY` is empty/wrong; answers come from templates meanwhile. `check_models` (step 9) tells which. |
| Chat widget does not open on another site | Add that site's origin to `EMBED_ALLOWED_ORIGINS`, then `SKIP_PULL=1 ./deploy.sh`. |

## Security checklist

- [ ] `.env` is `chmod 600`, owned by `deploy`, and exists only on the server (plus a password-manager copy).
- [ ] `POSTGRES_PASSWORD` and `JWT_SECRET` are fresh random values; the admin changed the seeded password.
- [ ] Only ports 22, 80 and 443 are open (`ufw status`); SSH password login is off.
- [ ] `curl -sI https://taxmirror.yourdomain.com` shows `strict-transport-security` and `content-security-policy`.
- [ ] Backups run nightly (`ls /home/deploy/backups`) and a copy is kept off the server.
- [ ] UptimeRobot monitors and (optionally) Sentry are set up.
- [ ] Any API key that was ever shared outside `.env` has been rotated at its provider.
