# Deployment & Operations

BradBot typically runs on an EC2 instance under `systemd`. This page captures the key steps.

## 1. Environment Setup

1. Install system packages: Python 3.10, ffmpeg, git, Postgres client, build tools.
2. Clone the repo to `/home/ubuntu/bradbot` (or similar) and create a virtualenv.
3. Copy `.env.example` to `.env` for non-sensitive defaults (DB host, region, etc.).
4. **Secrets Manager:** store sensitive values—`DISCORD_TOKEN`, `GITHUB_TOKEN`, etc.—in AWS Secrets Manager secret `BradBot/creds` as JSON. BradBot automatically loads `.env` first, then overlays secrets from this secret (override via `SECRETS_MANAGER_ID`).
5. Attach or update the EC2 IAM role to grant `secretsmanager:GetSecretValue` on `BradBot/creds`.

## 1.1 Private Repository Access (Git Pull)

If the GitHub repository is private, the deployment host must authenticate for `git pull`.

Recommended approach (read-only deploy key):

1. Generate a key on the deployment host:
	- `ssh-keygen -t ed25519 -C "bradbot-deploy" -f ~/.ssh/bradbot_deploy -N ""`
2. Add `~/.ssh/bradbot_deploy.pub` as a Deploy Key in GitHub repo settings.
3. Configure SSH client:
	- Add an entry in `~/.ssh/config` for `github.com` with `IdentityFile ~/.ssh/bradbot_deploy` and `IdentitiesOnly yes`.
4. Ensure `origin` uses SSH URL:
	- `git remote set-url origin git@github.com:zachnorman02/BradBot.git`
5. Validate access:
	- `ssh -T git@github.com`

Without this, deployment may fail at `git pull` after the repo is made private.

## 2. systemd Service

`/etc/systemd/system/bradbot.service` example:

```
[Unit]
Description=BradBot Discord Bot
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/bradbot
Environment=PATH=/home/ubuntu/bradbot/venv/bin:/usr/bin
Environment=SECRETS_MANAGER_ID=BradBot/creds
Environment=AWS_REGION=us-east-1
Environment=GITHUB_REPO=zachnorman02/BradBot
ExecStart=/home/ubuntu/bradbot/venv/bin/python main.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Reload + enable:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now bradbot
journalctl -u bradbot -f
```

## 2.5 Branch Deploys, Staging Data, and Carry-Over

The bot's tables live in one database schema, chosen by `DB_SCHEMA`:

| Schema | Used by |
| --- | --- |
| `app` | Production: `main` deploys (and the default when `DB_SCHEMA` is unset) |
| `app_staging` | Branch deploys: a copy of `app` that the branch's migrations run against |
| `app_backup` | A copy of `app`, taken right before staging data is carried over |

**Deploying a branch:** GitHub → **Actions** → **Deploy to Lightsail** → **Run workflow**, then pick the branch under **Use workflow from**. It's still the real bot (same token, same servers), but it runs on `app_staging`, so the branch's migrations and anything it writes stay out of production.

- If the bot was on production, or on a different branch, `app_staging` is refreshed first as a fresh copy of `app`.
- Redeploying the *same* branch keeps `app_staging` as is, so a fix can be redeployed without losing what you set up. To start over from production data instead, tick **start staging over from a fresh copy of production**.
- If preparing staging fails (a missing schema, a broken migration), production isn't touched: the deploy puts `main` back on `app` and the run fails.

**Going back to production:** deploy `main`, by merging or by a manual run with `main` picked. If the bot was on staging, the deploy *carries the staging data over* into `app`:

1. It migrates `app`, then checks that `app_staging` and `app` have the same table layouts and the same applied migrations. If they don't (say, the branch had a migration that wasn't merged), it skips the carry-over with a warning and leaves `app` unchanged.
2. It posts a per-table diff (rows added, changed, removed) to the run summary.
3. It backs up `app` into `app_backup`, then changes only the rows that differ, in batches that stay under DSQL's per-transaction limit, and verifies the result.
4. If anything fails partway, it restores `app` from `app_backup`, verifies that, and finishes the deploy with a warning. Only if the restore also fails does it leave the bot stopped and fail the run.

To turn carry-over off by default, set the repository variable `CARRY_OVER_STAGING` to `false` (Settings → Secrets and variables → Actions → Variables); unset means on. Manual runs of `main` can override it with the **carry staging data over** choice.

Which schema the bot is on is recorded on the server in `.env.schema` (git-ignored; loaded by `bradbot.service` after `.env`). It survives restarts and reboots, and the bot logs it on connect (`Database connected successfully (schema: …)`).

### One-time setup (schemas)

On Aurora DSQL the bot's role can't create schemas, so an admin creates them once (AWS console → Aurora DSQL → the cluster → Query editor, connected as `admin`):

```sql
CREATE SCHEMA app_staging;
GRANT USAGE, CREATE ON SCHEMA app_staging TO "BradBotUser";
CREATE SCHEMA app_backup;
GRANT USAGE, CREATE ON SCHEMA app_backup TO "BradBotUser";
```

If one is missing, the deploy fails early and prints exactly these statements. (DSQL allows 10 schemas per database; this uses 3.)

### Migrations and the baseline

- An empty schema is created from `scripts/baseline_schema.sql`: production's structure, captured from its catalog, as of the version in the file's header.
- An existing schema (production, staging, local) applies whatever in `scripts/migrate.py`'s `MIGRATIONS` it hasn't recorded. That list only holds steps some live database still needs: today just `044`, which brings production from 035 up to the baseline. New migrations go after it (`045`, ...); write them to check before changing and to use one DDL statement per call.
- Once production has applied them, move the baseline forward (steps in the file's header) and delete the migrations it covers, so the list stays short. The old 001-043 live in git history.

### Schema tools

`scripts/schema_tools.py` does the copying and comparing. Run it on the server from `/home/ubuntu/bradbot` with the venv active and `.env` loaded (`set -a; source .env; set +a`). Every command that writes needs `--yes`, and `--dry-run` previews.

```bash
python scripts/schema_tools.py diff app_staging app --data --show-rows 3   # read-only
python scripts/schema_tools.py inspect app                                # read-only
python scripts/schema_tools.py dump-ddl app                               # read-only: CREATE statements
python scripts/schema_tools.py copy app app_staging --yes                 # refresh staging (never writes to app)
python scripts/schema_tools.py carry-over --dry-run                       # what a carry-over would change
python scripts/schema_tools.py restore --yes                              # make app match app_backup again
```

Exit codes: `0` ok, `1` differences found (`diff`), `2` refused by a safety check, `3` carry-over skipped, `4` carry-over failed and `app` was restored, `5` the restore failed too.

## 3. Syncing Commands

When you change slash commands, run `/admin ops sync` (global or guild scope) or the text command `:resync [global|guild]`. Always watch logs for `Failed to upload commands` errors.

## 4. Updating Secrets

1. Edit the JSON secret in Secrets Manager.
2. Restart the service: `sudo systemctl restart bradbot`.
3. (Optional) `/admin ops sync` if command signatures changed.

## 5. Troubleshooting

| Problem | Action |
| --- | --- |
| Service won’t start | `journalctl -u bradbot -n 200` for stack traces; verify IAM permissions for Secrets Manager. |
| Slash commands missing | `/admin ops sync` or `:resync`. Remember Discord caches global commands for up to an hour. |
| “Unknown interaction” errors | Ensure interactions are deferred/responded to within 3 seconds; look for blockers in logs. |
| Database auth failures | Confirm `DB_HOST`, `DB_USER`, and IAM auth vs password (`USE_IAM_AUTH`). |
| Bot sees the wrong data after a branch test | Check `cat .env.schema` on the server; deploy `main` to get back to `app`. |
| Carry-over skipped or failed | See the run summary and annotations; `app` is unchanged or restored. Compare with `schema_tools.py diff app_staging app --data`. |
| Voice/TTS issues | Ensure `ffmpeg` is installed and the `BRADBOT_TTS_PROVIDER`/voice defaults are set. |

## 6. Background Tasks

- Poll auto-refresh/close, reminders, timers, conditional roles, booster checks are in `core/tasks.py`.
- Use `/admin ops tasklogs` (bot owner only) to inspect the last N runs.

## 7. Useful Commands

```bash
# Detect running service
systemctl status bradbot

# Tail logs
journalctl -u bradbot -f

# Manual sync fallback
:resync guild
```

Need to update docs? Edit the wiki or `/docs` in the repo and link them here.
