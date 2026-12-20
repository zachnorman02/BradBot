#!/usr/bin/env bash
# Runs ON the Lightsail server (piped over ssh by .github/workflows/deploy.yml).
#
# Branch deploys run against the staging schema (app_staging); main runs
# against production (app). Which schema the bot is on is recorded in
# .env.schema (DB_SCHEMA=..., read by bradbot.service after .env), which
# doubles as the deploy state.
#
#   BRANCH          branch to deploy (validated by the workflow)
#   CARRY_OVER      true/false: on a main deploy, carry staging data over
#                   into production if the bot was on staging
#   REFRESH_STAGING true/false: force a fresh copy of production into
#                   staging on a branch deploy (otherwise it's refreshed only
#                   when switching from production or from another branch)
#
# A summary for the GitHub run page is written to $SUMMARY_FILE.
set -uo pipefail

APP_DIR="${APP_DIR:-/home/ubuntu/bradbot}"
STATE_FILE="$APP_DIR/.env.schema"
SUMMARY_FILE="${SUMMARY_FILE:-/tmp/bradbot-deploy-summary.md}"
PROD=app
STAGING=app_staging
BACKUP=app_backup
CARRY_OVER="${CARRY_OVER:-true}"
REFRESH_STAGING="${REFRESH_STAGING:-false}"

: > "$SUMMARY_FILE"
summary() { echo "$*" >> "$SUMMARY_FILE"; }
warn() { echo "::warning::$*"; summary "> ⚠️ $*"; summary ""; }
err() { echo "::error::$*"; summary "> ❌ $*"; summary ""; }
step() { echo; echo "==> $*"; }

# --- helpers --------------------------------------------------------------

state_get() {  # state_get KEY -> value from .env.schema (empty if none)
  [ -f "$STATE_FILE" ] && sed -n "s/^$1=//p" "$STATE_FILE" | tail -1
}

state_set() {  # state_set SCHEMA BRANCH
  cat > "$STATE_FILE" <<EOS
# Written by scripts/deploy_server.sh -- which database schema the bot uses.
DB_SCHEMA=$1
DEPLOYED_BRANCH=$2
DEPLOYED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
EOS
}

py() {  # py SCHEMA args... : run python with .env loaded and DB_SCHEMA set
  local schema="$1"; shift
  ( cd "$APP_DIR" && source venv/bin/activate && set -a && source .env && set +a &&
    DB_SCHEMA="$schema" python "$@" )
}

update_code() {  # update_code BRANCH
  if [ ! -d "$APP_DIR" ]; then
    git clone -b "$1" "${REPO_URL:-https://github.com/zachnorman02/BradBot.git}" "$APP_DIR" || return 1
  fi
  cd "$APP_DIR" &&
  git fetch origin &&
  git checkout -B "$1" "origin/$1" &&
  git submodule update --init --recursive
}

install_deps() {
  echo "Waiting for apt/dpkg lock if held..." &&
  timeout 300 bash -c 'while sudo fuser /var/lib/dpkg/lock-frontend /var/lib/apt/lists/lock /var/cache/apt/archives/lock >/dev/null 2>&1; do echo "  still locked, waiting..."; sleep 5; done' &&
  sudo apt-get update && sudo apt-get install -y ffmpeg python3-venv python3-pip virtualenv jq curl unzip postgresql-client &&
  if ! command -v deno &> /dev/null; then
    curl -fsSL https://deno.land/install.sh | sh
  fi &&
  cd "$APP_DIR" &&
  # Always recreate the venv so it matches the system Python (e.g. after an
  # Ubuntu upgrade) and this branch's requirements.
  rm -rf venv && virtualenv venv && source venv/bin/activate &&
  pip install -r requirements.txt &&
  sudo cp bradbot.service /etc/systemd/system/bradbot.service &&
  sudo systemctl daemon-reload &&
  sudo systemctl enable bradbot
}

start_bot() {
  sudo systemctl start bradbot
}

# Put production back the way it was: main's code on the app schema.
fall_back_to_main() {
  step "Falling back to main on $PROD"
  if update_code main && install_deps && py "$PROD" scripts/migrate.py migrate; then
    state_set "$PROD" main
    start_bot && warn "The bot is running main on $PROD again."
  else
    err "Fallback to main failed too; the bot is stopped. Re-run the workflow on main."
  fi
}

# --- deploy ---------------------------------------------------------------

PREV_SCHEMA="$(state_get DB_SCHEMA)"; PREV_SCHEMA="${PREV_SCHEMA:-$PROD}"
PREV_BRANCH="$(state_get DEPLOYED_BRANCH)"
echo "Deploying branch: $BRANCH (bot currently on schema $PREV_SCHEMA${PREV_BRANCH:+, branch $PREV_BRANCH})"
summary "### Deploy: \`$BRANCH\`"
summary ""

step "Updating code and dependencies"
if ! { update_code "$BRANCH" && install_deps; }; then
  err "Updating code or dependencies failed (bot not stopped yet)."
  # Code on disk may be half-updated; get main back in place for the next restart.
  [ "$BRANCH" != main ] && fall_back_to_main
  exit 1
fi

step "Stopping bot"
sudo systemctl stop bradbot

if [ "$BRANCH" != "main" ]; then
  # ---------------- branch deploy -> staging ----------------
  summary "Target schema: \`$STAGING\` (staging)"
  summary ""
  refresh=false
  if [ "$REFRESH_STAGING" = "true" ]; then
    refresh=true; reason="requested"
  elif [ "$PREV_SCHEMA" != "$STAGING" ]; then
    refresh=true; reason="switching from $PREV_SCHEMA"
  elif [ "$PREV_BRANCH" != "$BRANCH" ]; then
    refresh=true; reason="staging was last used by $PREV_BRANCH"
  fi

  ok=true
  if [ "$refresh" = true ]; then
    step "Refreshing $STAGING from $PROD ($reason)"
    summary "Staging refreshed from production ($reason)."
    py "$PROD" scripts/schema_tools.py --github copy "$PROD" "$STAGING" --yes || ok=false
  else
    step "Keeping existing $STAGING data (same branch redeployed)"
    summary "Staging kept as is (redeploy of the same branch). Use *refresh staging* to start over from production."
  fi
  summary ""

  if [ "$ok" = true ]; then
    step "Migrating $STAGING"
    py "$STAGING" scripts/migrate.py migrate || ok=false
  fi

  if [ "$ok" != true ]; then
    err "Preparing $STAGING failed; production was not touched."
    fall_back_to_main
    exit 1
  fi

  state_set "$STAGING" "$BRANCH"
  step "Starting bot on $STAGING"
  start_bot || { err "Bot failed to start"; exit 1; }
  summary "✅ \`$BRANCH\` is running on \`$STAGING\`. Deploy main to go back to production data."
  exit 0
fi

# ---------------- main deploy -> production ----------------
summary "Target schema: \`$PROD\` (production)"
summary ""

step "Migrating $PROD"
if ! py "$PROD" scripts/migrate.py migrate; then
  err "Migrating $PROD failed. The bot is stopped; check the log above."
  exit 1
fi

start_ok=true
if [ "$PREV_SCHEMA" = "$STAGING" ]; then
  if [ "$CARRY_OVER" = "true" ]; then
    step "Carrying $STAGING data over into $PROD (was running ${PREV_BRANCH:-a branch})"
    summary "Bot was on staging (\`${PREV_BRANCH:-unknown branch}\`); carrying its data over."
    summary ""
    py "$PROD" scripts/schema_tools.py diff "$STAGING" "$PROD" --data --markdown >> "$SUMMARY_FILE" 2>&1
    py "$PROD" scripts/schema_tools.py --github carry-over --staging "$STAGING" --prod "$PROD" --backup "$BACKUP" --yes
    rc=$?
    case $rc in
      0) summary "✅ Staging data carried over into production and verified. Pre-carry-over copy kept in \`$BACKUP\`." ;;
      3) warn "Carry-over skipped (see log); production data is unchanged. Staging data was not carried over." ;;
      4) warn "Carry-over failed partway and production was restored from $BACKUP (verified). Staging data was not carried over." ;;
      *) err "Carry-over failed and restoring production from $BACKUP also failed (exit $rc). Bot left stopped; run scripts/schema_tools.py restore --yes on the server once the cause is fixed."
         start_ok=false ;;
    esac
  else
    warn "Carry-over is off: staging data from ${PREV_BRANCH:-the branch} was not copied into production."
  fi
fi

if [ "$start_ok" != true ]; then
  exit 1
fi
state_set "$PROD" main
step "Starting bot on $PROD"
start_bot || { err "Bot failed to start"; exit 1; }
summary "✅ main is running on \`$PROD\`."
