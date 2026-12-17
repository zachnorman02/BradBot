# Local Development

BradBot targets Python 3.10+ and PostgreSQL. You can run Postgres in Docker (recommended) or locally.

## 1. Prerequisites

- Python 3.10 or newer
- Discord bot token (dev bot)
- PostgreSQL 13+ (Docker or local install)
- `ffmpeg` (for voice/TTS)

## 2. Clone & Install

```bash
git clone https://github.com/<owner>/BradBot.git
cd BradBot
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
```

## 3. Configure Environment

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

The defaults in `.env.example` are already configured for local Docker development. You only need to edit:

```env
DISCORD_TOKEN=your_dev_bot_token_here
```

> **Note**: AWS credentials (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`) are optional. Without them, TTS and S3 features won't work locally, but everything else will. GitHub token is also optional unless testing issue commands.
>
> `.env.example` already sets `DB_DIALECT=postgres` (translates the DSQL-only `CREATE INDEX ASYNC` for plain Postgres and creates the `app` schema during migrations) and `SKIP_SECRETS_MANAGER=1`. Keep both for local runs.
>
> A new, empty database is created from `scripts/baseline_schema.sql`, a snapshot of production's actual structure, so your local schema matches production exactly; later migrations then apply as usual. A local database made before the baseline existed still works but keeps some old drift. To rebuild it exactly (this deletes local data): `docker compose exec postgres psql -U bradbot -d bradbot -c 'DROP SCHEMA app CASCADE'`, then `python scripts/migrate.py migrate`.
>
> To run the database tests (migrations, every SQL statement checked against the schema, and the staging/carry-over tools) against your local Postgres: `BRADBOT_PG_TESTS=1 pytest tests/test_sql_against_schema.py tests/test_schema_tools.py tests/test_baseline.py`. They create and drop their own scratch schemas and leave `app` alone.
>
> **Careful with AWS credentials**: if you have AWS credentials configured on your machine (e.g. via `aws configure` or an existing `AWS_PROFILE`), BradBot will use them to pull the production secret (`BradBot/creds`) and overlay it onto your `.env` values — including `DISCORD_TOKEN`. That means your dev bot can silently connect as the *production* bot. Set `SKIP_SECRETS_MANAGER=1` in your `.env` (or the environment) to make local runs use only `.env`, no Secrets Manager lookup.

## 4. Start PostgreSQL

### Docker
```bash
docker compose up -d
```

### Local install
- macOS: `brew install postgresql@16 && brew services start postgresql@16`
- Ubuntu: `sudo apt install postgresql postgresql-contrib`

Create the database/user if necessary.

## 5. Run Migrations

```bash
python scripts/migrate.py migrate
```

## 6. Run BradBot

```bash
python main.py
```

Invite your dev bot to a test guild and run `/admin ops sync` (or `:resync`) after you change slash commands.

## 7. Troubleshooting

| Issue | Fix |
| --- | --- |
| `psycopg2.OperationalError` | Ensure Postgres is running; verify host/port/user/password in `.env`. |
| Slash command changes not showing | Run `/admin ops sync` or `:resync` in your dev guild. |
| Missing env vars | Double-check `.env` lives next to `main.py`. |
| Voice/TTS errors | Confirm `ffmpeg` is installed and on your `PATH`. Add AWS credentials to `.env` to test Polly TTS. |
| GitHub commands not working | Add `GITHUB_TOKEN` to `.env` for issue/discussion commands. |

## 8. Useful Commands

```bash
# Inspect DB tables (Docker example)
docker compose exec postgres psql -U bradbot -d bradbot
\dt main.*

# Drop & recreate DB
docker compose down -v && docker compose up -d
python scripts/migrate.py migrate
```
