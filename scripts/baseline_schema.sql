-- BradBot database baseline
-- baseline-version: 044
--
-- The structure of production's `app` schema as of migration 044, captured
-- from the live catalog (scripts/schema_tools.py dump-ddl), not replayed
-- from migration history. scripts/migrate.py builds any brand-new, empty
-- schema from this file and records the baseline version as applied, so
-- new databases (local dev, CI) match production exactly. Existing
-- databases ignore it and apply pending migrations as usual.
--
-- Moving it forward, once newer migrations are live in production:
--   1. Copy production somewhere (schema_tools.py copy app app_staging)
--      and confirm it's fully migrated.
--   2. python scripts/schema_tools.py dump-ddl app_staging > body.sql,
--      replace everything below this header with it, bump baseline-version.
--   3. Delete the migrations it now covers from scripts/migrate.py.
--
-- Written against schema `app`; the bot retargets it to DB_SCHEMA, and on
-- plain Postgres CREATE INDEX ASYNC becomes CREATE INDEX.

CREATE TABLE app.alarms (
    id TEXT,
    guild_id BIGINT NOT NULL,
    creator_id BIGINT,
    channel_id BIGINT,
    message TEXT,
    tts BOOLEAN DEFAULT false,
    tone BOOLEAN DEFAULT false,
    alternate BOOLEAN DEFAULT false,
    repeat INTEGER DEFAULT 1,
    interval_seconds INTEGER,
    fire_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    fired BOOLEAN DEFAULT false,
    PRIMARY KEY (id)
);

CREATE TABLE app.birthdays (
    guild_id BIGINT,
    user_id BIGINT,
    year INTEGER,
    month INTEGER NOT NULL,
    day INTEGER,
    last_announced DATE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE app.booster_roles (
    user_id BIGINT,
    guild_id BIGINT,
    role_id BIGINT NOT NULL,
    role_name TEXT NOT NULL,
    color_hex TEXT NOT NULL,
    color_type TEXT DEFAULT 'solid'::text NOT NULL,
    icon_hash TEXT,
    icon_data BYTEA,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    secondary_color_hex TEXT,
    tertiary_color_hex TEXT,
    PRIMARY KEY (user_id, guild_id)
);

CREATE TABLE app.channel_restrictions (
    guild_id BIGINT,
    channel_id BIGINT,
    blocking_role_id BIGINT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    mode VARCHAR(16),
    PRIMARY KEY (guild_id, channel_id, blocking_role_id)
);

CREATE TABLE app.command_bans (
    guild_id BIGINT,
    user_id BIGINT,
    command TEXT,
    reason TEXT DEFAULT ''::text,
    banned_by BIGINT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id, user_id, command)
);

CREATE TABLE app.command_toggles (
    guild_id BIGINT,
    command TEXT,
    enabled BOOLEAN DEFAULT true,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id, command)
);

CREATE TABLE app.conditional_role_configs (
    guild_id BIGINT,
    role_id BIGINT,
    role_name VARCHAR(100),
    blocking_role_ids TEXT,
    deferral_role_ids TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id, role_id)
);

CREATE TABLE app.conditional_role_eligibility (
    guild_id BIGINT,
    user_id BIGINT,
    role_id BIGINT,
    marked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    marked_by_user_id BIGINT,
    notes TEXT,
    PRIMARY KEY (guild_id, user_id, role_id)
);

CREATE TABLE app.counting_configs (
    guild_id BIGINT,
    channel_id BIGINT NOT NULL,
    idiot_role_id BIGINT,
    next_number BIGINT DEFAULT 1,
    last_user_id BIGINT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id)
);

CREATE TABLE app.echo_logs (
    id BIGINT,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    message_id BIGINT,
    message TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    username TEXT,
    PRIMARY KEY (id)
);

CREATE TABLE app.guild_settings (
    guild_id BIGINT,
    setting_name VARCHAR,
    setting_value TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (guild_id, setting_name)
);

CREATE TABLE app.member_activity (
    guild_id BIGINT,
    user_id BIGINT,
    last_message_at TIMESTAMP NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE app.member_departure_roles (
    guild_id BIGINT,
    user_id BIGINT,
    role_id BIGINT,
    role_name TEXT,
    left_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id, user_id, role_id)
);

CREATE TABLE app.message_mirrors (
    guild_id BIGINT,
    source_channel_id BIGINT,
    target_channel_id BIGINT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id, source_channel_id, target_channel_id)
);

CREATE TABLE app.message_tracking (
    message_id BIGINT,
    user_id BIGINT NOT NULL,
    guild_id BIGINT NOT NULL,
    original_url TEXT,
    fixed_url TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (message_id)
);

CREATE TABLE app.mirrored_messages (
    original_message_id BIGINT,
    original_channel_id BIGINT NOT NULL,
    mirror_message_id BIGINT NOT NULL,
    mirror_channel_id BIGINT,
    guild_id BIGINT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (original_message_id, mirror_channel_id)
);

CREATE TABLE app.persistent_panels (
    message_id BIGINT,
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    panel_type VARCHAR(100) NOT NULL,
    metadata TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (message_id)
);

CREATE TABLE app.poll_responses (
    id INTEGER,
    poll_id INTEGER NOT NULL,
    user_id BIGINT NOT NULL,
    username TEXT NOT NULL,
    response_text TEXT NOT NULL,
    submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE (poll_id, user_id)
);

CREATE TABLE app.polls (
    id INTEGER,
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    creator_id BIGINT NOT NULL,
    question TEXT NOT NULL,
    message_id BIGINT,
    is_active BOOLEAN DEFAULT true,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    max_responses INTEGER,
    close_at TIMESTAMP,
    show_responses BOOLEAN,
    public_results BOOLEAN,
    allow_multiple_responses BOOLEAN,
    PRIMARY KEY (id)
);

CREATE TABLE app.reminders (
    id INTEGER,
    user_id BIGINT NOT NULL,
    guild_id BIGINT,
    channel_id BIGINT,
    message TEXT NOT NULL,
    remind_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_sent BOOLEAN DEFAULT false,
    PRIMARY KEY (id)
);

CREATE TABLE app.role_denies (
    guild_id BIGINT,
    user_id BIGINT,
    role_id BIGINT,
    created_by_user_id BIGINT,
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    log_channel_id BIGINT,
    PRIMARY KEY (guild_id, user_id, role_id)
);

CREATE TABLE app.role_deny_attempt_logs (
    id BIGINT,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    role_id BIGINT NOT NULL,
    source VARCHAR(64) NOT NULL,
    actor_user_id BIGINT,
    notes TEXT,
    attempted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
);

CREATE TABLE app.role_rules (
    id BIGINT,
    guild_id BIGINT NOT NULL,
    rule_name VARCHAR(100) NOT NULL,
    trigger_role_id BIGINT NOT NULL,
    roles_to_add TEXT,
    roles_to_remove TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    enabled BOOLEAN,
    trigger_role_ids TEXT,
    match_all BOOLEAN,
    undo_when_unmatched BOOLEAN,
    PRIMARY KEY (id),
    UNIQUE (guild_id, rule_name)
);

CREATE TABLE app.rules_agreement (
    guild_id BIGINT,
    message_data TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id)
);

CREATE TABLE app.rules_agreement_log (
    guild_id BIGINT,
    user_id BIGINT,
    message_id BIGINT,
    reacted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    left_at TIMESTAMP,
    PRIMARY KEY (guild_id, user_id, message_id)
);

CREATE TABLE app.saved_emojis (
    id BIGINT,
    name VARCHAR(100) NOT NULL,
    image_data BYTEA NOT NULL,
    animated BOOLEAN DEFAULT false,
    is_sticker BOOLEAN DEFAULT false,
    sticker_description TEXT,
    saved_by_user_id BIGINT NOT NULL,
    saved_from_guild_id BIGINT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    notes TEXT,
    PRIMARY KEY (id)
);

CREATE TABLE app.scheduled_roles (
    id BIGINT,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    role_ids_to_add TEXT,
    role_ids_to_remove TEXT,
    run_at TIMESTAMP NOT NULL,
    created_by BIGINT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status VARCHAR(16) DEFAULT 'pending'::character varying,
    last_error TEXT,
    PRIMARY KEY (id)
);

CREATE TABLE app.schema_migrations (
    version VARCHAR(10),
    description TEXT,
    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (version)
);

CREATE TABLE app.task_logs (
    id BIGINT,
    task_name VARCHAR(100) NOT NULL,
    guild_id BIGINT,
    started_at TIMESTAMP NOT NULL,
    completed_at TIMESTAMP,
    status VARCHAR(20) NOT NULL,
    details TEXT,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
);

CREATE TABLE app.timers (
    id INTEGER,
    user_id BIGINT NOT NULL,
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    message_id BIGINT,
    label TEXT,
    end_time TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_complete BOOLEAN DEFAULT false,
    PRIMARY KEY (id)
);

CREATE TABLE app.tts_logs (
    id BIGINT,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    username TEXT NOT NULL,
    channel_id BIGINT NOT NULL,
    voice_channel_id BIGINT,
    message_id BIGINT,
    text TEXT NOT NULL,
    voice TEXT,
    engine TEXT,
    language TEXT,
    announce_author BOOLEAN DEFAULT false,
    post_text BOOLEAN DEFAULT true,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    provider TEXT,
    PRIMARY KEY (id)
);

CREATE TABLE app.user_settings (
    entity_type VARCHAR,
    entity_id BIGINT,
    guild_id BIGINT,
    setting_name VARCHAR,
    setting_value TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (entity_type, entity_id, guild_id, setting_name)
);

CREATE TABLE app.verify_sticky_roles (
    guild_id BIGINT,
    role_id BIGINT,
    PRIMARY KEY (guild_id, role_id)
);

CREATE INDEX ASYNC IF NOT EXISTS alarms_fire_at_idx ON app.alarms (fire_at);

CREATE INDEX ASYNC IF NOT EXISTS alarms_guild_id_idx ON app.alarms (guild_id);

CREATE INDEX ASYNC IF NOT EXISTS booster_roles_guild_id_idx ON app.booster_roles (guild_id);

CREATE INDEX ASYNC IF NOT EXISTS channel_restrictions_guild_id_idx ON app.channel_restrictions (guild_id);

CREATE INDEX ASYNC IF NOT EXISTS guild_settings_guild_id_idx ON app.guild_settings (guild_id);

CREATE INDEX ASYNC IF NOT EXISTS message_mirrors_guild_id_idx ON app.message_mirrors (guild_id);

CREATE INDEX ASYNC IF NOT EXISTS message_mirrors_source_channel_id_idx ON app.message_mirrors (source_channel_id);

CREATE INDEX ASYNC IF NOT EXISTS message_tracking_guild_id_idx ON app.message_tracking (guild_id);

CREATE INDEX ASYNC IF NOT EXISTS message_tracking_user_id_idx ON app.message_tracking (user_id);

CREATE INDEX ASYNC IF NOT EXISTS mirrored_messages_mirror_message_id_idx ON app.mirrored_messages (mirror_message_id);

CREATE INDEX ASYNC IF NOT EXISTS mirrored_messages_original_message_id_idx ON app.mirrored_messages (original_message_id);

CREATE INDEX ASYNC IF NOT EXISTS poll_responses_poll_id_idx ON app.poll_responses (poll_id);

CREATE INDEX ASYNC IF NOT EXISTS idx_polls_due ON app.polls (is_active, close_at);

CREATE INDEX ASYNC IF NOT EXISTS polls_guild_id_is_active_idx ON app.polls (guild_id, is_active);

CREATE INDEX ASYNC IF NOT EXISTS idx_reminders_due ON app.reminders (is_sent, remind_at);

CREATE INDEX ASYNC IF NOT EXISTS role_denies_guild_id_user_id_idx ON app.role_denies (guild_id, user_id);

CREATE INDEX ASYNC IF NOT EXISTS role_deny_attempt_logs_guild_id_attempted_at_idx ON app.role_deny_attempt_logs (guild_id, attempted_at);

CREATE INDEX ASYNC IF NOT EXISTS role_rules_guild_id_idx ON app.role_rules (guild_id);

CREATE INDEX ASYNC IF NOT EXISTS saved_emojis_name_idx ON app.saved_emojis (name);

CREATE INDEX ASYNC IF NOT EXISTS idx_scheduled_roles_due ON app.scheduled_roles (status, run_at);

CREATE INDEX ASYNC IF NOT EXISTS idx_task_logs_guild ON app.task_logs (guild_id, started_at);

CREATE INDEX ASYNC IF NOT EXISTS idx_task_logs_started ON app.task_logs (started_at);

CREATE INDEX ASYNC IF NOT EXISTS idx_task_logs_status ON app.task_logs (status, started_at);

CREATE INDEX ASYNC IF NOT EXISTS idx_task_logs_task_name ON app.task_logs (task_name, started_at);

CREATE INDEX ASYNC IF NOT EXISTS idx_timers_due ON app.timers (is_complete, end_time);

CREATE INDEX ASYNC IF NOT EXISTS user_settings_setting_name_idx ON app.user_settings (setting_name);

