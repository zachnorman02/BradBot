"""
Database migration manager for BradBot
Tracks and applies database schema changes automatically
"""
import os
import sys
from datetime import datetime

# Add parent directory to path so we can import database module
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import db

class Migration:
    """Base class for database migrations"""

    def __init__(self, version: str, description: str):
        self.version = version
        self.description = description
        self.timestamp = datetime.now()

    def up(self):
        """Apply the migration"""
        raise NotImplementedError

    def down(self):
        """Rollback the migration (optional)"""
        pass


def _column_exists(table: str, column: str) -> bool:
    """Check live schema state rather than assume it matches this file's
    migration history -- some tables have drifted from what's recorded here
    (columns added/renamed out-of-band), so a plain RENAME COLUMN could
    error on a database that's already been patched a different way."""
    result = db.execute_query(
        """
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'app' AND table_name = %s AND column_name = %s
        """,
        (table, column),
    )
    return bool(result)


# Migration: Initial Schema
class Migration001(Migration):
    def __init__(self):
        super().__init__("001", "Initial schema - migration tracking and settings table")
    
    def up(self):
        # Aurora DSQL doesn't support multiple DDL statements in one transaction
        # Execute each CREATE statement separately
        
        # Migration tracking table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.schema_migrations (
                version VARCHAR(10) PRIMARY KEY,
                description TEXT,
                applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        
        # Settings table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.settings (
                entity_type CHARACTER VARYING NOT NULL,
                entity_id BIGINT NOT NULL,
                guild_id BIGINT NOT NULL,
                setting_name CHARACTER VARYING NOT NULL,
                setting_value TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (entity_type, entity_id, guild_id, setting_name)
            )
        """, fetch=False)
        
        # Index for faster lookups
        db.execute_query("""
            CREATE INDEX ASYNC IF NOT EXISTS idx_settings_name ON app.settings(setting_name)
        """, fetch=False)
        
        # Additional core tables (these were originally created via init methods)
        # Adding them here so new local setups get all tables from migrations
        
        # Birthdays table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.birthdays (
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                year INTEGER,
                month INTEGER NOT NULL,
                day INTEGER,
                last_announced DATE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, user_id)
            )
        """, fetch=False)
        
        # Starboard boards table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.starboard_boards (
                id INTEGER PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                emoji TEXT NOT NULL,
                threshold INTEGER NOT NULL,
                allow_nsfw BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        
        # Starboard posts table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.starboard_posts (
                message_id BIGINT NOT NULL,
                board_id INTEGER NOT NULL,
                star_message_id BIGINT,
                guild_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                author_id BIGINT NOT NULL,
                current_count INTEGER DEFAULT 0,
                forced BOOLEAN DEFAULT FALSE,
                blocked BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (message_id, board_id)
            )
        """, fetch=False)
        
        # Counting configs table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.counting_configs (
                guild_id BIGINT PRIMARY KEY,
                channel_id BIGINT NOT NULL,
                idiot_role_id BIGINT,
                next_number INTEGER DEFAULT 1,
                last_user_id BIGINT
            )
        """, fetch=False)
        
        # Counting penalties table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.counting_penalties (
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                penalty_end_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, user_id)
            )
        """, fetch=False)
        
        # Echo logs table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.echo_logs (
                id BIGINT PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                username TEXT NOT NULL,
                channel_id BIGINT NOT NULL,
                message_id BIGINT,
                message TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        
        # TTS logs table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.tts_logs (
                id BIGINT PRIMARY KEY,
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
                provider TEXT DEFAULT 'polly',
                announce_author BOOLEAN DEFAULT FALSE,
                post_text BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        
        # Command toggles table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.command_toggles (
                guild_id BIGINT NOT NULL,
                command TEXT NOT NULL,
                enabled BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, command)
            )
        """, fetch=False)
        
        # Command bans table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.command_bans (
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                command TEXT NOT NULL,
                reason TEXT,
                banned_by BIGINT,
                banned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, user_id, command)
            )
        """, fetch=False)
        
        # Persistent panels table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.persistent_panels (
                message_id BIGINT PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                panel_type TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        
        # Message audit logs table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.message_audit_logs (
                id BIGINT PRIMARY KEY,
                guild_id BIGINT,
                channel_id BIGINT,
                message_id BIGINT,
                user_id BIGINT,
                action TEXT,
                old_content TEXT,
                new_content TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        
        # Alarms table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.alarms (
                id TEXT PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                channel_id BIGINT,
                user_id BIGINT NOT NULL,
                message TEXT,
                alarm_time TIMESTAMP NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        
        # Scheduled roles table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.scheduled_roles (
                id BIGINT PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                role_ids_to_add TEXT,
                role_ids_to_remove TEXT,
                run_at TIMESTAMP NOT NULL,
                completed BOOLEAN DEFAULT FALSE,
                created_by BIGINT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        
        # Member activity table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.member_activity (
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                last_active_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, user_id)
            )
        """, fetch=False)
        
        print(f"✅ Applied migration {self.version}: {self.description}")

# Migration: Message Tracking
class Migration002(Migration):
    def __init__(self):
        super().__init__("002", "Add message tracking for reply notifications")
    
    def up(self):
        # Create message tracking table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.message_tracking (
                message_id BIGINT PRIMARY KEY,
                user_id BIGINT NOT NULL,
                guild_id BIGINT NOT NULL,
                original_url TEXT,
                fixed_url TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        
        # Create indexes separately
        db.execute_query("""
            CREATE INDEX ASYNC IF NOT EXISTS idx_message_tracking_user ON app.message_tracking(user_id)
        """, fetch=False)
        
        db.execute_query("""
            CREATE INDEX ASYNC IF NOT EXISTS idx_message_tracking_guild ON app.message_tracking(guild_id)
        """, fetch=False)
        
        print(f"✅ Applied migration {self.version}: {self.description}")

# Migration: Grant admin read access (legacy)
class Migration003(Migration):
    def __init__(self):
        super().__init__("003", "Grant admin user read access to tables")
    
    def up(self):
        print(f"✅ Applied migration {self.version}: {self.description}")

# Migration: Clean up duplicate settings
class Migration004(Migration):
    def __init__(self):
        super().__init__("004", "Clean up duplicate settings entries")
    
    def up(self):
        # Delete older duplicate entries, keeping only the most recent for each user
        db.execute_query("""
            DELETE FROM app.settings
            WHERE entity_type = 'user' 
            AND setting_name = 'reply_notifications'
            AND (entity_type, entity_id, guild_id, setting_name, updated_at) NOT IN (
                SELECT entity_type, entity_id, guild_id, setting_name, MAX(updated_at)
                FROM app.settings
                WHERE entity_type = 'user' AND setting_name = 'reply_notifications'
                GROUP BY entity_type, entity_id, guild_id, setting_name
            )
        """, fetch=False)
        
        print(f"✅ Applied migration {self.version}: {self.description}")

# Add new migrations here as you need them
# Example:
class Migration005(Migration):
    def __init__(self):
        super().__init__("005", "Create booster_roles table for persistent booster role configurations")
    
    def up(self):
        # Create booster_roles table
        sql = """
        CREATE TABLE IF NOT EXISTS app.booster_roles (
            user_id BIGINT NOT NULL,
            guild_id BIGINT NOT NULL,
            role_id BIGINT NOT NULL,
            role_name TEXT NOT NULL,
            color_hex TEXT NOT NULL,
            color_type TEXT NOT NULL DEFAULT 'solid',
            icon_hash TEXT,
            icon_data BYTEA,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (user_id, guild_id)
        );
        """
        db.execute_query(sql, fetch=False)
        
        # Create index on guild_id for faster lookups (Aurora DSQL requires ASYNC)
        index_sql = """
        CREATE INDEX ASYNC idx_booster_roles_guild 
        ON app.booster_roles(guild_id);
        """
        try:
            db.execute_query(index_sql, fetch=False)
            print(f"   ℹ️  Index creation started asynchronously (may take a few moments to complete)")
        except Exception as e:
            # Index might already exist or be in progress
            if "already exists" in str(e).lower() or "duplicate" in str(e).lower():
                print(f"   ℹ️  Index already exists")
            else:
                print(f"   ⚠️  Could not create index: {e}")

class Migration006(Migration):
    def __init__(self):
        super().__init__("006", "Rename settings to user_settings and create guild_settings table")
    
    def up(self):
        # Rename settings table to user_settings
        rename_sql = """
        ALTER TABLE app.settings RENAME TO user_settings;
        """
        db.execute_query(rename_sql, fetch=False)
        print(f"   ✅ Renamed settings table to user_settings")
        
        # Create guild_settings table
        create_table_sql = """
        CREATE TABLE IF NOT EXISTS app.guild_settings (
            guild_id BIGINT NOT NULL,
            setting_name CHARACTER VARYING NOT NULL,
            setting_value TEXT,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (guild_id, setting_name)
        );
        """
        db.execute_query(create_table_sql, fetch=False)
        print(f"   ✅ Created guild_settings table")
        
        # Create index on guild_id for faster lookups
        index_sql = """
        CREATE INDEX ASYNC idx_guild_settings_guild 
        ON app.guild_settings(guild_id);
        """
        try:
            db.execute_query(index_sql, fetch=False)
            print(f"   ℹ️  Index creation started asynchronously")
        except Exception as e:
            if "already exists" in str(e).lower() or "duplicate" in str(e).lower():
                print(f"   ℹ️  Index already exists")
            else:
                print(f"   ⚠️  Could not create index: {e}")
        
        # Set default link_replacement setting to enabled for all existing guilds
        # We'll do this via the bot's on_guild_join or on first use
        print(f"   ℹ️  Guild setting 'link_replacement' defaults to enabled")

class Migration007(Migration):
    def __init__(self):
        super().__init__("007", "Add secondary and tertiary color columns to booster_roles")
    
    def up(self):
        # Add secondary_color_hex column
        alter_secondary_sql = """
        ALTER TABLE app.booster_roles 
        ADD COLUMN IF NOT EXISTS secondary_color_hex TEXT;
        """
        db.execute_query(alter_secondary_sql, fetch=False)
        print(f"   ✅ Added secondary_color_hex column")
        
        # Add tertiary_color_hex column
        alter_tertiary_sql = """
        ALTER TABLE app.booster_roles 
        ADD COLUMN IF NOT EXISTS tertiary_color_hex TEXT;
        """
        db.execute_query(alter_tertiary_sql, fetch=False)
        print(f"   ✅ Added tertiary_color_hex column")

# Migration: Update color types based on actual color data
class Migration008(Migration):
    def __init__(self):
        super().__init__("008", "Update color_type to gradient/holographic based on secondary/tertiary colors")
    
    def up(self):
        # Update to 'gradient' if secondary_color_hex exists but not tertiary
        update_gradient_sql = """
        UPDATE app.booster_roles 
        SET color_type = 'gradient'
        WHERE secondary_color_hex IS NOT NULL 
        AND (tertiary_color_hex IS NULL OR tertiary_color_hex = '')
        AND color_type = 'solid';
        """
        db.execute_query(update_gradient_sql, fetch=False)
        print(f"   ✅ Updated rows with secondary color to 'gradient'")
        
        # Update to 'holographic' if both secondary and tertiary exist
        update_holographic_sql = """
        UPDATE app.booster_roles 
        SET color_type = 'holographic'
        WHERE secondary_color_hex IS NOT NULL 
        AND tertiary_color_hex IS NOT NULL 
        AND tertiary_color_hex != ''
        AND color_type != 'holographic';
        """
        db.execute_query(update_holographic_sql, fetch=False)
        print(f"   ✅ Updated rows with tertiary color to 'holographic'")

# Migration: Grant admin access to all tables (legacy)
class Migration009(Migration):
    def __init__(self):
        super().__init__("009", "Grant admin SELECT access to all tables")
    
    def up(self):
        print(f"   ✅ Granted admin SELECT access to all tables")

# Migration: Create poll tables
class Migration010(Migration):
    def __init__(self):
        super().__init__("010", "Create polls and poll_responses tables for text-response polls")
    
    def up(self):
        # Create polls table (ID will be generated by application using MAX(id) + 1)
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.polls (
                id INTEGER PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                creator_id BIGINT NOT NULL,
                question TEXT NOT NULL,
                message_id BIGINT,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        print(f"   ✅ Created polls table")
        
        # Create poll_responses table (ID will be generated by application using MAX(id) + 1)
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.poll_responses (
                id INTEGER PRIMARY KEY,
                poll_id INTEGER NOT NULL,
                user_id BIGINT NOT NULL,
                username TEXT NOT NULL,
                response_text TEXT NOT NULL,
                submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(poll_id, user_id)
            )
        """, fetch=False)
        print(f"   ✅ Created poll_responses table")
        
        # Create indexes for better query performance
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_polls_guild_active 
                ON app.polls(guild_id, is_active)
            """, fetch=False)
            print(f"   ℹ️  Index creation started asynchronously for polls table")
        except Exception as e:
            if "already exists" in str(e).lower():
                print(f"   ℹ️  Polls index already exists")
            else:
                print(f"   ⚠️  Could not create polls index: {e}")
        
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_poll_responses_poll_id 
                ON app.poll_responses(poll_id)
            """, fetch=False)
            print(f"   ℹ️  Index creation started asynchronously for poll_responses table")
        except Exception as e:
            if "already exists" in str(e).lower():
                print(f"   ℹ️  Poll responses index already exists")
            else:
                print(f"   ⚠️  Could not create poll_responses index: {e}")
        
        print(f"   ✅ Created poll_responses table")

# Migration: Add auto-close functionality to polls
class Migration011(Migration):
    def __init__(self):
        super().__init__("011", "Add max_responses, close_at, show_responses, and public_results columns to polls")
    
    def up(self):
        # Add max_responses column
        db.execute_query("""
            ALTER TABLE app.polls 
            ADD COLUMN IF NOT EXISTS max_responses INTEGER
        """, fetch=False)
        print(f"   ✅ Added max_responses column to polls")
        
        # Add close_at column
        db.execute_query("""
            ALTER TABLE app.polls 
            ADD COLUMN IF NOT EXISTS close_at TIMESTAMP
        """, fetch=False)
        print(f"   ✅ Added close_at column to polls")
        
        # Add show_responses column (whether to display responses in the poll embed)
        db.execute_query("""
            ALTER TABLE app.polls 
            ADD COLUMN IF NOT EXISTS show_responses BOOLEAN
        """, fetch=False)
        print(f"   ✅ Added show_responses column to polls")
        
        # Set default value for existing rows
        db.execute_query("""
            UPDATE app.polls 
            SET show_responses = FALSE 
            WHERE show_responses IS NULL
        """, fetch=False)
        
        # Add public_results column (whether anyone can view results or just creator+admins)
        db.execute_query("""
            ALTER TABLE app.polls 
            ADD COLUMN IF NOT EXISTS public_results BOOLEAN
        """, fetch=False)
        print(f"   ✅ Added public_results column to polls")
        
        # Set default value for existing rows
        db.execute_query("""
            UPDATE app.polls 
            SET public_results = TRUE 
            WHERE public_results IS NULL
        """, fetch=False)

class Migration012(Migration):
    def __init__(self):
        super().__init__("012", "Add allow_multiple_responses column to polls")
    
    def up(self):
        # Add allow_multiple_responses column
        db.execute_query("""
            ALTER TABLE app.polls 
            ADD COLUMN IF NOT EXISTS allow_multiple_responses BOOLEAN
        """, fetch=False)
        print(f"   ✅ Added allow_multiple_responses column to polls")
        
        # Set default value for existing rows (allow multiple by default for backwards compatibility)
        db.execute_query("""
            UPDATE app.polls 
            SET allow_multiple_responses = TRUE 
            WHERE allow_multiple_responses IS NULL
        """, fetch=False)

class Migration013(Migration):
    def __init__(self):
        super().__init__("013", "Add reminders table")
    
    def up(self):
        # Create reminders table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.reminders (
                id INTEGER PRIMARY KEY,
                user_id BIGINT NOT NULL,
                guild_id BIGINT,
                channel_id BIGINT,
                message TEXT NOT NULL,
                remind_at TIMESTAMP NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_sent BOOLEAN DEFAULT FALSE
            )
        """, fetch=False)
        print(f"   ✅ Created reminders table")
        
        # Create index for efficient querying of pending reminders
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_reminders_pending 
                ON app.reminders(remind_at, is_sent) 
                WHERE is_sent = FALSE
            """, fetch=False)
            print(f"   ✅ Created index on reminders(remind_at, is_sent)")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")

class Migration014(Migration):
    def __init__(self):
        super().__init__("014", "Add timers table")
    
    def up(self):
        # Create timers table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.timers (
                id INTEGER PRIMARY KEY,
                user_id BIGINT NOT NULL,
                guild_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                message_id BIGINT,
                label TEXT,
                end_time TIMESTAMP NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_complete BOOLEAN DEFAULT FALSE
            )
        """, fetch=False)
        print(f"   ✅ Created timers table")
        
        # Create index for efficient querying of active timers
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_timers_active 
                ON app.timers(is_complete, end_time) 
                WHERE is_complete = FALSE
            """, fetch=False)
            print(f"   ✅ Created index on timers(is_complete, end_time)")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")

# Migration: Clean up non-booster roles
class Migration015(Migration):
    def __init__(self):
        super().__init__("015", "Delete booster roles without icon hash (likely not real booster roles)")
    
    def up(self):
        print(f"   🗑️  Deleting booster roles without icon hash...")
        
        # Delete roles that don't have an icon hash (likely permission roles, not booster roles)
        db.execute_query("""
            DELETE FROM app.booster_roles
            WHERE icon_hash IS NULL
        """, fetch=False)
        
        print(f"   ✅ Deleted non-booster roles from database")

# Migration: Task execution log table
class Migration016(Migration):
    def __init__(self):
        super().__init__("016", "Create task_logs table for tracking automated task execution")
    
    def up(self):
        print(f"   📋 Creating task_logs table...")
        
        # Create task_logs table (no auto-increment, IDs generated in code)
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.task_logs (
                id BIGINT PRIMARY KEY,
                task_name VARCHAR(100) NOT NULL,
                guild_id BIGINT,
                started_at TIMESTAMP NOT NULL,
                completed_at TIMESTAMP,
                status VARCHAR(20) NOT NULL,
                details TEXT,
                error_message TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        print(f"   ✅ Created task_logs table")
        
        # Create indexes for efficient querying (without sort order - not supported)
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_task_logs_task_name 
                ON app.task_logs(task_name, started_at)
            """, fetch=False)
            print(f"   ✅ Created index on task_logs(task_name, started_at)")
            
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_task_logs_guild 
                ON app.task_logs(guild_id, started_at)
            """, fetch=False)
            print(f"   ✅ Created index on task_logs(guild_id, started_at)")
            
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_task_logs_status 
                ON app.task_logs(status, started_at)
            """, fetch=False)
            print(f"   ✅ Created index on task_logs(status, started_at)")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")

# Admin access (legacy)
class Migration017(Migration):
    def __init__(self):
        super().__init__("017", "Grant admin all privileges on all tables")
    
    def up(self):
        print(f"   📋 Granting admin full access to all tables...")

class Migration018(Migration):
    def __init__(self):
        super().__init__("018", "Create saved_emojis table for storing emojis and stickers")
    
    def up(self):
        print(f"   📋 Creating saved_emojis table...")
        
        # Create saved_emojis table (supports both emojis and stickers)
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.saved_emojis (
                id BIGINT PRIMARY KEY,
                name VARCHAR(100) NOT NULL,
                image_data BYTEA NOT NULL,
                animated BOOLEAN DEFAULT FALSE,
                is_sticker BOOLEAN DEFAULT FALSE,
                sticker_description TEXT,
                saved_by_user_id BIGINT NOT NULL,
                saved_from_guild_id BIGINT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                notes TEXT
            )
        """, fetch=False)
        print(f"   ✅ Created saved_emojis table")
        
        # Create index on name for searching
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_saved_emojis_name 
                ON app.saved_emojis(name)
            """, fetch=False)
            print(f"   ✅ Created index on saved_emojis(name)")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")

class Migration019(Migration):
    def __init__(self):
        super().__init__("019", "Create conditional role assignment tables")
    
    def up(self):
        print(f"   📋 Creating conditional role assignment tables...")
        
        # Create role configurations table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.conditional_role_configs (
                guild_id BIGINT NOT NULL,
                role_id BIGINT NOT NULL,
                role_name VARCHAR(100),
                blocking_role_ids TEXT,
                deferral_role_ids TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(guild_id, role_id)
            )
        """, fetch=False)
        print(f"   ✅ Created conditional_role_configs table")
        
        # Create eligibility tracking table
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.conditional_role_eligibility (
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                role_id BIGINT NOT NULL,
                eligible BOOLEAN DEFAULT TRUE,
                marked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                marked_by_user_id BIGINT,
                notes TEXT,
                PRIMARY KEY (guild_id, user_id, role_id)
            )
        """, fetch=False)
        print(f"   ✅ Created conditional_role_eligibility table")


class Migration020(Migration):
    """Add users who had roles removed to conditional_role_eligibility"""
    
    def __init__(self):
        super().__init__("020", "Add manually removed users to eligibility and remove users who shouldn't be tracked")
    
    def up(self):
        """Add users to conditional_role_eligibility and remove others"""
        add_user_ids = [
            1365353222973296741,
            1070813316026478723,
            894271255014940673,
            657952912793927680
        ]
        delete_user_ids = [
            512086807085711372
        ]
        guild_id = 1285083698500472853
        role_id = 1383620483013935285
        
        for user_id in add_user_ids:
            try:
                query = """
                INSERT INTO app.conditional_role_eligibility (guild_id, user_id, role_id, eligible, marked_at, notes)
                VALUES (%s, %s, %s, TRUE, CURRENT_TIMESTAMP, 'Manually added - role was removed during deferral')
                ON CONFLICT (guild_id, user_id, role_id) DO NOTHING
                """
                db.execute_query(query, (guild_id, user_id, role_id), fetch=False)
                print(f"   ✅ Added user {user_id} to conditional_role_eligibility")
            except Exception as e:
                print(f"   ⚠️  Failed to add user {user_id}: {e}")
        
        for user_id in delete_user_ids:
            try:
                query = """
                DELETE FROM app.conditional_role_eligibility
                WHERE guild_id = %s AND user_id = %s AND role_id = %s
                """
                db.execute_query(query, (guild_id, user_id, role_id), fetch=False)
                print(f"   ✅ Deleted user {user_id} from conditional_role_eligibility")
            except Exception as e:
                print(f"   ⚠️  Failed to delete user {user_id}: {e}")


class Migration021(Migration):
    """Delete the eligible column from conditional_role_eligibility"""
    
    def __init__(self):
        super().__init__("021", "Remove eligible column from conditional_role_eligibility table")
    
    def up(self):
        """Delete the eligible column since we track eligibility by presence in the table"""
        try:
            query = """
            ALTER TABLE app.conditional_role_eligibility
            DROP COLUMN eligible
            """
            db.execute_query(query, fetch=False)
            print(f"   ✅ Deleted eligible column from conditional_role_eligibility")
        except Exception as e:
            print(f"   ⚠️  Failed to delete eligible column: {e}")


class Migration022(Migration):
    """Remove eligible column from conditional_role_eligibility (Aurora DSQL compatible)"""
    
    def __init__(self):
        super().__init__("022", "Remove eligible column from conditional_role_eligibility table (table recreation)")
    
    def up(self):
        """Delete the eligible column since we track eligibility by presence in the table"""
        try:
            # Aurora DSQL doesn't support DROP COLUMN, so we need to recreate the table
            # Create new table without eligible column
            db.execute_query("""
                CREATE TABLE IF NOT EXISTS app.conditional_role_eligibility_new (
                    guild_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    role_id BIGINT NOT NULL,
                    marked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    marked_by_user_id BIGINT,
                    notes TEXT,
                    PRIMARY KEY (guild_id, user_id, role_id)
                )
            """, fetch=False)
            print(f"   ✅ Created new conditional_role_eligibility table structure")
            
            # Copy data from old table to new table
            db.execute_query("""
                INSERT INTO app.conditional_role_eligibility_new 
                (guild_id, user_id, role_id, marked_at, marked_by_user_id, notes)
                SELECT guild_id, user_id, role_id, marked_at, marked_by_user_id, notes
                FROM app.conditional_role_eligibility
            """, fetch=False)
            print(f"   ✅ Migrated data to new table")
            
            # Drop old table
            db.execute_query("""
                DROP TABLE app.conditional_role_eligibility
            """, fetch=False)
            print(f"   ✅ Dropped old table")
            
            # Rename new table to original name
            db.execute_query("""
                ALTER TABLE app.conditional_role_eligibility_new 
                RENAME TO conditional_role_eligibility
            """, fetch=False)
            print(f"   ✅ Renamed table - eligible column removed")
            
        except Exception as e:
                print(f"   ⚠️  Failed to migrate table structure: {e}")


class Migration023(Migration):
    """Create role_rules table for verified role automation"""
    
    def __init__(self):
        super().__init__("023", "Create role_rules table for verified role automation")
    
    def up(self):
        """Create the role_rules table"""
        print(f"   📋 Creating role_rules table...")
        
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.role_rules (
                id BIGINT PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                rule_name VARCHAR(100) NOT NULL,
                trigger_role_id BIGINT NOT NULL,
                roles_to_add TEXT,
                roles_to_remove TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(guild_id, rule_name)
            )
        """, fetch=False)
        print(f"   ✅ Created role_rules table")
        
        # Create index for guild lookups
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_role_rules_guild 
                ON app.role_rules(guild_id)
            """, fetch=False)
            print(f"   ✅ Created index on role_rules(guild_id)")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")


class Migration024(Migration):
    """Create channel_restrictions table for role-based channel access control"""
    
    def __init__(self):
        super().__init__("024", "Create channel_restrictions table for role-based channel access control")
    
    def up(self):
        """Create the channel_restrictions table"""
        print(f"   📋 Creating channel_restrictions table...")
        
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.channel_restrictions (
                guild_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                blocking_role_id BIGINT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, channel_id, blocking_role_id)
            )
        """, fetch=False)
        print(f"   ✅ Created channel_restrictions table")
        
        # Create index for guild lookups
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_channel_restrictions_guild 
                ON app.channel_restrictions(guild_id)
            """, fetch=False)
            print(f"   ✅ Created index on channel_restrictions(guild_id)")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")


class Migration025(Migration):
    """Create message_mirrors and mirrored_messages tables for message mirroring"""
    
    def __init__(self):
        super().__init__("025", "Create message_mirrors and mirrored_messages tables for message mirroring")
    
    def up(self):
        """Create the message mirroring tables"""
        print(f"   📋 Creating message_mirrors table...")
        
        # Message mirror configurations
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.message_mirrors (
                guild_id BIGINT NOT NULL,
                source_channel_id BIGINT NOT NULL,
                target_channel_id BIGINT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, source_channel_id, target_channel_id)
            )
        """, fetch=False)
        print(f"   ✅ Created message_mirrors table")
        
        # Create indexes for guild and source channel lookups
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_message_mirrors_guild 
                ON app.message_mirrors(guild_id)
            """, fetch=False)
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_message_mirrors_source 
                ON app.message_mirrors(source_channel_id)
            """, fetch=False)
            print(f"   ✅ Created indexes on message_mirrors")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")


class Migration026(Migration):
    """Add mode column to channel_restrictions and backfill as 'block'."""

    def __init__(self):
        super().__init__("026", "Add mode column to channel_restrictions with default 'block'")

    def up(self):
        print("   📋 Adding mode column to channel_restrictions...")
        # Some Aurora DSQL configs reject defaults in ALTER ADD; add without default, then normalize.
        db.execute_query("""
            ALTER TABLE app.channel_restrictions
            ADD COLUMN IF NOT EXISTS mode VARCHAR(16)
        """, fetch=False)
        db.execute_query("""
            UPDATE app.channel_restrictions
            SET mode = 'block'
            WHERE mode IS NULL OR mode = ''
        """, fetch=False)
        print("   ✅ Added/normalized mode column on channel_restrictions")
        
        print(f"   📋 Creating mirrored_messages table...")
        
        # Track individual mirrored messages
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.mirrored_messages (
                original_message_id BIGINT NOT NULL,
                original_channel_id BIGINT NOT NULL,
                mirror_message_id BIGINT NOT NULL,
                mirror_channel_id BIGINT NOT NULL,
                guild_id BIGINT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (original_message_id, mirror_channel_id)
            )
        """, fetch=False)
        print(f"   ✅ Created mirrored_messages table")
        
        # Create indexes for message lookups
        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_mirrored_messages_original 
                ON app.mirrored_messages(original_message_id)
            """, fetch=False)
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_mirrored_messages_mirror 
                ON app.mirrored_messages(mirror_message_id)
            """, fetch=False)
            print(f"   ✅ Created indexes on mirrored_messages")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")


class Migration027(Migration):
    """Add rules_agreement table for tracking user agreement to rules messages"""

    def __init__(self):
        super().__init__("027", "Add rules_agreement table for reaction-based rules tracking")

    def up(self):
        print("   📋 Creating rules_agreement table...")
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.rules_agreement (
                guild_id BIGINT PRIMARY KEY,
                message_data TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        print("   ✅ Created rules_agreement table")


class Migration028(Migration):
    """Create role_denies table for per-user role assignment blocks."""

    def __init__(self):
        super().__init__("028", "Create role_denies table for per-user role denies")

    def up(self):
        print("   📋 Creating role_denies table...")
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.role_denies (
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                role_id BIGINT NOT NULL,
                created_by_user_id BIGINT,
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, user_id, role_id)
            )
        """, fetch=False)
        print("   ✅ Created role_denies table")

        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_role_denies_guild_user
                ON app.role_denies(guild_id, user_id)
            """, fetch=False)
            print("   ✅ Created index on role_denies(guild_id, user_id)")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")


class Migration029(Migration):
    """Create role_deny_attempt_logs table for auditing denied role opt-in attempts."""

    def __init__(self):
        super().__init__("029", "Create role_deny_attempt_logs table")

    def up(self):
        print("   📋 Creating role_deny_attempt_logs table...")
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.role_deny_attempt_logs (
                id BIGINT PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                role_id BIGINT NOT NULL,
                source VARCHAR(64) NOT NULL,
                actor_user_id BIGINT,
                notes TEXT,
                attempted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        print("   ✅ Created role_deny_attempt_logs table")

        try:
            db.execute_query("""
                CREATE INDEX ASYNC IF NOT EXISTS idx_role_deny_attempts_guild_time
                ON app.role_deny_attempt_logs(guild_id, attempted_at)
            """, fetch=False)
            print("   ✅ Created index on role_deny_attempt_logs(guild_id, attempted_at)")
        except Exception as e:
            print(f"   ⚠️  Could not create index: {e}")


class Migration030(Migration):
    """Add log_channel_id column to role_denies for per-deny channel logging."""

    def __init__(self):
        super().__init__("030", "Add log_channel_id to role_denies")

    def up(self):
        print("   📋 Adding log_channel_id to role_denies...")
        db.execute_query("""
            ALTER TABLE app.role_denies
            ADD COLUMN IF NOT EXISTS log_channel_id BIGINT
        """, fetch=False)
        print("   ✅ Added log_channel_id column to role_denies")


class Migration031(Migration):
    """Add status/last_error columns to scheduled_roles, drop the dead
    `completed` boolean once its data is folded into `status`.

    database.py's scheduled-role methods (create_scheduled_role_change,
    list_scheduled_role_changes, get_due_scheduled_role_changes,
    mark_scheduled_role_status) read/write a `status` ('pending'/'completed'/
    'failed') and `last_error` column that were never part of the original
    scheduled_roles table definition -- it only ever had a `completed`
    boolean. Without this, every one of those calls fails against a table
    created from scratch. And once that boolean's one piece of information
    (done or not) has been folded into `status`, nothing in the codebase
    reads or writes `completed` ever again, so it comes out too.

    Aurora DSQL doesn't support ALTER TABLE ... DROP COLUMN (see
    Migration022, which hit exactly this and had to recreate
    conditional_role_eligibility instead of dropping a column from it) --
    so dropping `completed` uses that same recreate-the-table approach
    rather than DROP COLUMN directly.
    """

    def __init__(self):
        super().__init__("031", "Add status/last_error to scheduled_roles, drop completed (table recreation)")

    def up(self):
        if _column_exists("scheduled_roles", "status") and not _column_exists("scheduled_roles", "completed"):
            print("   ℹ️ app.scheduled_roles already migrated, skipping")
            return

        print("   📋 Adding status/last_error columns to scheduled_roles...")
        db.execute_query("""
            ALTER TABLE app.scheduled_roles
            ADD COLUMN IF NOT EXISTS status VARCHAR(20)
        """, fetch=False)
        db.execute_query("""
            ALTER TABLE app.scheduled_roles
            ADD COLUMN IF NOT EXISTS last_error TEXT
        """, fetch=False)
        db.execute_query("""
            UPDATE app.scheduled_roles
            SET status = CASE WHEN completed THEN 'completed' ELSE 'pending' END
            WHERE status IS NULL
        """, fetch=False)
        print("   ✅ Added and backfilled status/last_error")

        print("   📋 Recreating scheduled_roles without the completed column...")
        db.execute_query("DROP TABLE IF EXISTS app.scheduled_roles_new", fetch=False)
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.scheduled_roles_new (
                id BIGINT PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                role_ids_to_add TEXT,
                role_ids_to_remove TEXT,
                run_at TIMESTAMP NOT NULL,
                created_by BIGINT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status VARCHAR(20),
                last_error TEXT
            )
        """, fetch=False)
        db.execute_query("""
            INSERT INTO app.scheduled_roles_new
                (id, guild_id, user_id, role_ids_to_add, role_ids_to_remove, run_at, created_by, created_at, status, last_error)
            SELECT id, guild_id, user_id, role_ids_to_add, role_ids_to_remove, run_at, created_by, created_at, status, last_error
            FROM app.scheduled_roles
        """, fetch=False)
        db.execute_query("DROP TABLE app.scheduled_roles", fetch=False)
        db.execute_query("ALTER TABLE app.scheduled_roles_new RENAME TO scheduled_roles", fetch=False)
        print("   ✅ Recreated scheduled_roles without the completed column")


class Migration032(Migration):
    """Rename command_bans.banned_at to created_at (table recreation).

    ban_user_for_command's INSERT writes a `created_at` column that was
    never part of this table -- it was created as `banned_at`. Neither name
    is ever read back (only `reason` is selected), so this is a pure rename
    to match what the code already expects, not a behavior change.

    No RENAME COLUMN anywhere in this file ever worked against Aurora
    DSQL either (every prior rename in this history used the recreate-table
    approach), so this uses the same pattern as Migration031/022 rather
    than ALTER TABLE ... RENAME COLUMN.
    """

    def __init__(self):
        super().__init__("032", "Rename command_bans.banned_at to created_at (table recreation)")

    def up(self):
        if _column_exists("command_bans", "created_at") and not _column_exists("command_bans", "banned_at"):
            print("   ℹ️ app.command_bans already migrated, skipping")
            return
        if not _column_exists("command_bans", "banned_at"):
            print("   ℹ️ app.command_bans.banned_at doesn't exist, nothing to rename")
            return

        print("   📋 Recreating command_bans with created_at instead of banned_at...")
        db.execute_query("DROP TABLE IF EXISTS app.command_bans_new", fetch=False)
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.command_bans_new (
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                command TEXT NOT NULL,
                reason TEXT,
                banned_by BIGINT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, user_id, command)
            )
        """, fetch=False)
        db.execute_query("""
            INSERT INTO app.command_bans_new (guild_id, user_id, command, reason, banned_by, created_at)
            SELECT guild_id, user_id, command, reason, banned_by, banned_at
            FROM app.command_bans
        """, fetch=False)
        db.execute_query("DROP TABLE app.command_bans", fetch=False)
        db.execute_query("ALTER TABLE app.command_bans_new RENAME TO command_bans", fetch=False)
        print("   ✅ Recreated command_bans with created_at column")


class Migration033(Migration):
    """Add missing updated_at column to counting_configs.

    update_counting_state and set_counting_number both SET updated_at on
    every write, but the table was never given that column at all -- every
    successful or failed count submission has been failing this call.

    Some Aurora DSQL configs reject a DEFAULT in ALTER TABLE ADD COLUMN
    (see Migration026) -- add it bare, then backfill with an UPDATE.
    """

    def __init__(self):
        super().__init__("033", "Add updated_at to counting_configs")

    def up(self):
        print("   📋 Adding updated_at to counting_configs...")
        db.execute_query("""
            ALTER TABLE app.counting_configs
            ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP
        """, fetch=False)
        db.execute_query("""
            UPDATE app.counting_configs
            SET updated_at = CURRENT_TIMESTAMP
            WHERE updated_at IS NULL
        """, fetch=False)
        print("   ✅ Added and backfilled updated_at column on counting_configs")


class Migration035(Migration):
    """Rename message_audit_logs.action to event_type (table recreation).

    log_message_edit/log_message_delete both insert into `event_type`, but
    the table was created with `action`. `action` is never referenced
    anywhere, so this is a pure rename -- via the same recreate-table
    approach as Migration032, not ALTER TABLE ... RENAME COLUMN.
    """

    def __init__(self):
        super().__init__("035", "Rename message_audit_logs.action to event_type (table recreation)")

    def up(self):
        if _column_exists("message_audit_logs", "event_type") and not _column_exists("message_audit_logs", "action"):
            print("   ℹ️ app.message_audit_logs already migrated, skipping")
            return
        if not _column_exists("message_audit_logs", "action"):
            print("   ℹ️ app.message_audit_logs.action doesn't exist, nothing to rename")
            return

        print("   📋 Recreating message_audit_logs with event_type instead of action...")
        db.execute_query("DROP TABLE IF EXISTS app.message_audit_logs_new", fetch=False)
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.message_audit_logs_new (
                id BIGINT PRIMARY KEY,
                guild_id BIGINT,
                channel_id BIGINT,
                message_id BIGINT,
                user_id BIGINT,
                event_type TEXT,
                old_content TEXT,
                new_content TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """, fetch=False)
        db.execute_query("""
            INSERT INTO app.message_audit_logs_new
                (id, guild_id, channel_id, message_id, user_id, event_type, old_content, new_content, created_at)
            SELECT id, guild_id, channel_id, message_id, user_id, action, old_content, new_content, created_at
            FROM app.message_audit_logs
        """, fetch=False)
        db.execute_query("DROP TABLE app.message_audit_logs", fetch=False)
        db.execute_query("ALTER TABLE app.message_audit_logs_new RENAME TO message_audit_logs", fetch=False)
        print("   ✅ Recreated message_audit_logs with event_type column")


class Migration036(Migration):
    """Retire counting_penalties -- folded into the generic scheduled_roles
    system. Counting penalties were always just "add a role now, remove it
    later", the exact thing /permissions role temp already does generically
    via scheduled_roles; core/counting.py's _apply_penalty now creates a
    scheduled_roles row the same way instead of its own table, and
    core/tasks.py's scheduled_role_check sweep (plus an on-demand check on
    the penalized member's next message) handles the removal. This folds
    any existing counting_penalties rows into equivalent scheduled_roles
    entries before dropping the table, so an in-progress penalty isn't lost.
    """

    def __init__(self):
        super().__init__("036", "Fold counting_penalties into scheduled_roles, then drop it")

    def up(self):
        import time

        exists = db.execute_query("""
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'app' AND table_name = 'counting_penalties'
        """)
        if not exists:
            print("   ℹ️ app.counting_penalties doesn't exist, nothing to migrate")
            return

        if _column_exists("counting_penalties", "expires_at"):
            expiry_col = "expires_at"
        elif _column_exists("counting_penalties", "penalty_end_at"):
            expiry_col = "penalty_end_at"
        else:
            expiry_col = None

        if expiry_col is None:
            print("   ⚠️ app.counting_penalties has neither expires_at nor penalty_end_at, skipping data migration")
        else:
            rows = db.execute_query(f"SELECT guild_id, user_id, {expiry_col} FROM app.counting_penalties") or []
            print(f"   📋 Migrating {len(rows)} counting_penalties row(s) to scheduled_roles...")
            for guild_id, user_id, expires_at in rows:
                config_row = db.execute_query(
                    "SELECT idiot_role_id FROM app.counting_configs WHERE guild_id = %s",
                    (guild_id,),
                )
                role_id = config_row[0][0] if config_row and config_row[0][0] else None
                if not role_id:
                    print(f"   ⚠️ No idiot_role_id configured for guild {guild_id}, skipping penalty for user {user_id}")
                    continue
                sched_id = int(time.time() * 1_000_000)
                db.execute_query(
                    """
                    INSERT INTO app.scheduled_roles
                    (id, guild_id, user_id, role_ids_to_add, role_ids_to_remove, run_at, created_by, status)
                    VALUES (%s, %s, %s, '', %s, %s, NULL, 'pending')
                    """,
                    (sched_id, guild_id, user_id, str(role_id), expires_at),
                    fetch=False,
                )
            print("   ✅ Migrated counting_penalties rows to scheduled_roles")

        print("   📋 Dropping counting_penalties table...")
        db.execute_query("DROP TABLE IF EXISTS app.counting_penalties", fetch=False)
        print("   ✅ Dropped counting_penalties table")


class Migration037(Migration):
    """Add enabled column to role_rules.

    /permissions automation configure now names a rule after its trigger +
    add/remove roles, so changing those roles produces a different name --
    rather than overwrite the old row, configure disables it and inserts a
    new one (reenabling instead of duplicating if that exact combo already
    exists). The trigger-matching logic in core/tasks.py only acts on
    enabled rows. Bare ADD COLUMN + backfill, same as Migration033 -- some
    Aurora DSQL configs reject a DEFAULT in ALTER TABLE ADD COLUMN.
    """

    def __init__(self):
        super().__init__("037", "Add enabled column to role_rules")

    def up(self):
        print("   📋 Adding enabled to role_rules...")
        db.execute_query("""
            ALTER TABLE app.role_rules
            ADD COLUMN IF NOT EXISTS enabled BOOLEAN
        """, fetch=False)
        db.execute_query("""
            UPDATE app.role_rules
            SET enabled = TRUE
            WHERE enabled IS NULL
        """, fetch=False)
        print("   ✅ Added and backfilled enabled column on role_rules")


class Migration038(Migration):
    """Drop message_audit_logs -- the message edit/delete logging feature
    was removed entirely (core/message_logging.py, database.py's
    log_message_edit/log_message_delete, and the on_message_edit/delete
    wiring in main.py). Nothing reads from this table (no admin command
    ever queried it -- /admin ops auditlog is Discord's own native guild
    audit log, a separate thing), so there's no data worth preserving.
    """

    def __init__(self):
        super().__init__("038", "Drop message_audit_logs (feature removed)")

    def up(self):
        print("   📋 Dropping message_audit_logs...")
        db.execute_query("DROP TABLE IF EXISTS app.message_audit_logs", fetch=False)
        print("   ✅ Dropped message_audit_logs")


class Migration039(Migration):
    """Add rules_agreement_log table.

    /verify check only ever looked at the live reaction, but
    rules_reaction_cleanup_on_verify removes that reaction the moment
    someone is verified -- so checking (or refreshing) afterward showed
    them as having never agreed. This table persists the fact that a user
    reacted to a tracked rules message at the moment they do it, so
    /verify check can still show them as agreed after the reaction itself
    is gone.
    """

    def __init__(self):
        super().__init__("039", "Add rules_agreement_log table for persisted per-user agreement")

    def up(self):
        print("   📋 Creating rules_agreement_log table...")
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.rules_agreement_log (
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                message_id BIGINT NOT NULL,
                reacted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, user_id, message_id)
            )
        """, fetch=False)
        print("   ✅ Created rules_agreement_log table")


class Migration040(Migration):
    """Add left_at to rules_agreement_log.

    /verify check now needs three states, not two: agreed, never agreed,
    and "agreed, then left the server" (which shouldn't count as agreed
    if they rejoin without re-reacting). Bare ADD COLUMN, no default --
    some Aurora DSQL configs reject a DEFAULT in ALTER TABLE ADD COLUMN,
    and NULL (still agreed) is the correct value for every existing row
    anyway.
    """

    def __init__(self):
        super().__init__("040", "Add left_at to rules_agreement_log")

    def up(self):
        print("   📋 Adding left_at to rules_agreement_log...")
        db.execute_query("""
            ALTER TABLE app.rules_agreement_log
            ADD COLUMN IF NOT EXISTS left_at TIMESTAMP
        """, fetch=False)
        print("   ✅ Added left_at column to rules_agreement_log")


class Migration041(Migration):
    """Add member_departure_roles and verify_sticky_roles tables.

    member_departure_roles snapshots the roles a member held at the exact
    moment they left -- replaced wholesale on each departure, so it always
    reflects the most recent leave rather than accumulating history.
    verify_sticky_roles is the admin-configured allow-list of which roles
    get checked against that snapshot and reassigned when a member is
    (re-)verified, so nothing gets restored that wasn't explicitly opted
    in (e.g. a role a mod deliberately stripped stays gone).
    """

    def __init__(self):
        super().__init__("041", "Add member_departure_roles and verify_sticky_roles tables")

    def up(self):
        print("   📋 Creating member_departure_roles table...")
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.member_departure_roles (
                guild_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                role_id BIGINT NOT NULL,
                role_name TEXT,
                left_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, user_id, role_id)
            )
        """, fetch=False)
        print("   ✅ Created member_departure_roles table")

        print("   📋 Creating verify_sticky_roles table...")
        db.execute_query("""
            CREATE TABLE IF NOT EXISTS app.verify_sticky_roles (
                guild_id BIGINT NOT NULL,
                role_id BIGINT NOT NULL,
                PRIMARY KEY (guild_id, role_id)
            )
        """, fetch=False)
        print("   ✅ Created verify_sticky_roles table")


class Migration042(Migration):
    """Drop starboard_boards and starboard_posts -- the starboard feature
    was removed entirely (commands/starboard, core/starboard.py, the
    reaction hooks in main.py and database.py's starboard methods), so
    nothing reads or writes these tables anymore.

    Both tables were expected to be empty. Rather than trust that, this
    refuses to drop a table that still has rows, so the migration fails
    (and isn't recorded) instead of silently deleting data.
    """

    TABLES = ("starboard_posts", "starboard_boards")

    def __init__(self):
        super().__init__("042", "Drop starboard_boards and starboard_posts (feature removed)")

    def up(self):
        for table in self.TABLES:
            exists = db.execute_query(
                """
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'app' AND table_name = %s
                """,
                (table,),
            )
            if not exists:
                print(f"   ⏭️  app.{table} doesn't exist, skipping")
                continue

            row_count = db.execute_query(f"SELECT COUNT(*) FROM app.{table}")[0][0]
            if row_count:
                raise RuntimeError(
                    f"app.{table} still has {row_count} row(s); refusing to drop it. "
                    f"Export or clear it first if that data isn't needed."
                )

            print(f"   📋 Dropping app.{table}...")
            db.execute_query(f"DROP TABLE IF EXISTS app.{table}", fetch=False)
            print(f"   ✅ Dropped app.{table}")


class Migration043(Migration):
    """Reconcile schema drift between the migrations and database.py.

    database.py (on main too) reads and writes columns that no migration
    ever creates -- production got them out-of-band, so only a freshly
    migrated database (local dev, a new deployment) breaks:

      - persistent_panels: metadata, updated_at   (panels never re-register)
      - member_activity:   last_message_at        (activity tracking fails)
      - alarms: the code uses creator_id/tts/tone/alternate/repeat/
        interval_seconds/fire_at/fired, but migration 001 created
        user_id/alarm_time (both NOT NULL), so no alarm can be saved.

    Column types match production's alarms table (tts/tone/alternate
    BOOLEAN, fire_at TIMESTAMP): the alarm worker tests them with `if tone:`,
    so storing 'false' as TEXT would read back as truthy.

    Every step checks the live schema first, so on a database that already
    has these columns (production) this is a no-op. A legacy-shaped alarms
    table is only rebuilt if it's empty; otherwise this fails instead of
    discarding rows.
    """

    ALARM_COLUMNS = """
        id TEXT PRIMARY KEY,
        guild_id BIGINT NOT NULL,
        creator_id BIGINT,
        channel_id BIGINT,
        message TEXT,
        tts BOOLEAN,
        tone BOOLEAN,
        alternate BOOLEAN,
        repeat INTEGER,
        interval_seconds INTEGER,
        fire_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        fired BOOLEAN DEFAULT FALSE
    """

    def __init__(self):
        super().__init__("043", "Reconcile alarms/persistent_panels/member_activity with database.py")

    @staticmethod
    def _add_column_if_missing(table: str, column: str, col_type: str):
        if _column_exists(table, column):
            return
        print(f"   📋 Adding app.{table}.{column}...")
        # No DEFAULT: some Aurora DSQL configs reject one in ALTER ADD COLUMN.
        db.execute_query(f"ALTER TABLE app.{table} ADD COLUMN {column} {col_type}", fetch=False)

    def up(self):
        self._add_column_if_missing("persistent_panels", "metadata", "TEXT")
        self._add_column_if_missing("persistent_panels", "updated_at", "TIMESTAMP")
        self._add_column_if_missing("member_activity", "last_message_at", "TIMESTAMP")

        if not _column_exists("alarms", "creator_id"):
            # Legacy shape from migration 001 (or no table at all).
            if _column_exists("alarms", "id"):
                row_count = db.execute_query("SELECT COUNT(*) FROM app.alarms")[0][0]
                if row_count:
                    raise RuntimeError(
                        f"app.alarms has the legacy schema and {row_count} row(s); "
                        f"refusing to rebuild it. Migrate or clear those rows first."
                    )
                print("   📋 Rebuilding empty legacy app.alarms with the current schema...")
                db.execute_query("DROP TABLE app.alarms", fetch=False)
            db.execute_query(f"CREATE TABLE IF NOT EXISTS app.alarms ({self.ALARM_COLUMNS})", fetch=False)
        else:
            for column, col_type in [
                ("tts", "BOOLEAN"), ("tone", "BOOLEAN"), ("alternate", "BOOLEAN"),
                ("repeat", "INTEGER"), ("interval_seconds", "INTEGER"),
                ("fire_at", "TIMESTAMP"), ("fired", "BOOLEAN"),
            ]:
                self._add_column_if_missing("alarms", column, col_type)
        print("   ✅ Schema reconciled")



class Migration044(Migration):
    """Finish the indexes that never made it to production.

    - reminders/timers: migrations 013/014 created *partial* indexes
      (WHERE is_sent/is_complete = FALSE). Aurora DSQL doesn't support
      partial indexes, so production never got them (the failure was
      printed as "queued"). Replace them with plain indexes on the same
      columns, which DSQL does support and which still serve the
      "pending, ordered by time" queries.
    - task_logs: production is missing all three indexes migration 016
      defines (the per-task log lookups scan the table).

    Creates use IF NOT EXISTS, so databases that already have an index
    are unchanged. A failure here is a real error (raised), not a warning.
    """

    INDEXES = [
        ("idx_reminders_due", "reminders", "is_sent, remind_at"),
        ("idx_timers_due", "timers", "is_complete, end_time"),
        ("idx_task_logs_task_name", "task_logs", "task_name, started_at"),
        ("idx_task_logs_guild", "task_logs", "guild_id, started_at"),
        ("idx_task_logs_status", "task_logs", "status, started_at"),
    ]
    PARTIAL = ["idx_reminders_pending", "idx_timers_active"]

    def __init__(self):
        super().__init__("044", "Replace partial reminder/timer indexes; add missing task_logs indexes")

    def up(self):
        for name in self.PARTIAL:
            existing = db.execute_query(
                "SELECT 1 FROM pg_indexes WHERE schemaname = 'app' AND indexname = %s", (name,))
            if existing:
                print(f"   📋 Dropping partial index app.{name}...")
                db.execute_query(f"DROP INDEX app.{name}", fetch=False)
        for name, table, columns in self.INDEXES:
            db.execute_query(
                f"CREATE INDEX ASYNC IF NOT EXISTS {name} ON app.{table} ({columns})", fetch=False)
            print(f"   ✅ Index {name} on {table}({columns})")

# List of all migrations in order
MIGRATIONS = [
    Migration001(),
    Migration002(),
    Migration004(),  # Clean up duplicate settings
    Migration005(),  # Booster roles table
    Migration006(),  # Rename to user_settings and add guild_settings
    Migration007(),  # Add secondary and tertiary color columns
    Migration008(),  # Update color_type based on color data
    Migration010(),  # Poll tables
    Migration011(),  # Add auto-close functionality to polls
    Migration012(),  # Add allow_multiple_responses to polls
    Migration013(),  # Add reminders table
    Migration014(),  # Add timers table
    Migration015(),  # Clean up non-booster roles
    Migration016(),  # Task execution log
    Migration017(),  # Role assignment rules
    Migration018(),  # Saved emojis table
    Migration019(),  # Conditional role assignment tables
    Migration020(),  # Add manually removed users to eligibility
    Migration021(),  # Attempt to remove eligible column
    Migration022(),  # Remove eligible column from conditional_role_eligibility
    Migration023(),  # Create role_rules table
    Migration024(),  # Create channel_restrictions table
    Migration025(),  # Create message_mirrors and mirrored_messages tables
    Migration026(),  # Add mode column to channel_restrictions
    Migration027(),  # Add rules_agreement table
    Migration028(),  # Add role_denies table
    Migration029(),  # Add role_deny_attempt_logs table
    Migration030(),  # Add per-deny log channel target
    Migration031(),  # Add status/last_error columns to scheduled_roles
    Migration032(),  # Rename command_bans.banned_at to created_at
    Migration033(),  # Add updated_at to counting_configs
    # 034 (rename counting_penalties.penalty_end_at -> expires_at) was
    # dropped: it's redundant now that 036 checks both column names itself
    # before folding and dropping the whole table anyway.
    Migration035(),  # Rename message_audit_logs.action to event_type
    Migration036(),  # Fold counting_penalties into scheduled_roles, then drop it
                     # (production no longer has the table: a no-op there)
    Migration037(),  # Add enabled column to role_rules
    Migration038(),  # Drop message_audit_logs (feature removed)
    Migration039(),  # Add rules_agreement_log table
    Migration040(),  # Add left_at to rules_agreement_log
    Migration041(),  # Add member_departure_roles and verify_sticky_roles tables
    Migration042(),  # Drop starboard_boards and starboard_posts (feature removed)
    Migration043(),  # Reconcile alarms/persistent_panels/member_activity with database.py
    Migration044(),  # Replace partial reminder/timer indexes; add task_logs indexes
]

BASELINE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'baseline_schema.sql')


def load_baseline():
    """(version, [statements]) from baseline_schema.sql."""
    text = open(BASELINE_FILE).read()
    version = None
    body = []
    for line in text.splitlines():
        if line.startswith('-- baseline-version:'):
            version = line.split(':', 1)[1].strip()
        elif not line.startswith('--'):
            body.append(line)
    statements = [st.strip() for st in '\n'.join(body).split(';') if st.strip()]
    if not version:
        raise RuntimeError(f"{BASELINE_FILE} has no '-- baseline-version:' line")
    return version, statements


def _schema_is_empty():
    rows = db.execute_query(
        "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'app'")
    return not rows or rows[0][0] == 0


def apply_baseline():
    """Build an empty schema straight from the baseline and mark every
    migration up to the baseline version as applied."""
    version, statements = load_baseline()
    print(f"📦 Empty schema: creating it from the baseline (production as of migration {version})...")
    for statement in statements:
        db.execute_query(statement, fetch=False)
    covered = [m for m in MIGRATIONS if m.version <= version]
    db.execute_many(
        "INSERT INTO app.schema_migrations (version, description) VALUES (%s, %s)",
        [(m.version, f"{m.description} (baseline)") for m in covered])
    print(f"   ✅ Created {sum(1 for s in statements if s.upper().startswith('CREATE TABLE'))} tables; "
          f"marked {len(covered)} migrations through {version} as applied")
    return len(covered)


def get_applied_migrations():
    """Get list of already applied migration versions"""
    try:
        result = db.execute_query(
            "SELECT version FROM app.schema_migrations ORDER BY version"
        )
        return [row[0] for row in result]
    except Exception:
        # Table doesn't exist yet, return empty list
        return []

def _ensure_table_ownership():
    """Make sure the connecting role owns every table in schema app before
    attempting any migration.

    app.py's on_ready does `GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA
    app TO admin` on every bot startup, but a GRANT only covers row-level
    operations (SELECT/INSERT/UPDATE/DELETE) -- it does not make the
    grantee the table's *owner*, which is specifically what ALTER TABLE /
    DROP TABLE require. Tables created under a different connection/role
    than whichever one runs migrations (e.g. counting_configs, created
    well before this became a concern) never got that ownership, so a
    migration touching them fails with "must be owner of table X" even
    though normal bot queries against them work fine. GRANT's own
    "ON ALL TABLES IN SCHEMA" has no OWNER TO equivalent, so this walks
    every table individually -- run every migration pass so any
    newly-created table is covered automatically next time too, not just
    whatever happened to exist when this was written.

    Targets CURRENT_USER (whoever this connection actually is), not a
    hardcoded role name -- a guessed name is pointless anyway, since
    reassigning a table's ownership requires the executing role to already
    own it (or be superuser) regardless of what the new owner is called.
    If that's not true for this connection, this can only report which
    tables are still misowned, not fix them -- see the printed message.
    """
    current_user_row = db.execute_query("SELECT current_user")
    current_user = current_user_row[0][0] if current_user_row else None
    print(f"   Connected as: {current_user!r}")

    # Only tables some other role owns. On Aurora DSQL (which has no
    # ALTER ... OWNER) the bot's role owns every table already, so this is
    # a no-op there instead of 30-odd failed ALTERs per deploy.
    try:
        tables = db.execute_query(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'app' AND tableowner <> current_user"
        ) or []
    except Exception as e:
        print(f"   ⚠️ Could not check table ownership ({e}); continuing")
        return
    if not tables:
        print("   ✅ Already owns every table")
        return
    failed = []
    for (table_name,) in tables:
        try:
            # Target whoever is actually connected, not a guessed/hardcoded
            # role name -- "ourselves", not "admin" specifically.
            db.execute_query(f"ALTER TABLE app.{table_name} OWNER TO {current_user}", fetch=False)
        except Exception as e:
            failed.append(table_name)
            print(f"   ⚠️ Could not claim ownership of app.{table_name}: {e}")

    if failed:
        print(
            f"   ⚠️ {len(failed)} table(s) still not owned by {current_user!r}: {', '.join(failed)}. "
            f"This means {current_user!r} isn't a superuser/doesn't already own them, so it can't "
            f"reassign ownership to itself -- that has to be done once by whichever role *does* "
            f"currently own them (or a true DB admin), e.g.: "
            f"ALTER TABLE app.<table> OWNER TO {current_user};"
        )


def apply_migrations():
    """Apply all pending migrations"""
    print("🔄 Checking for pending migrations...")

    # Initialize database connection
    db.init_pool()

    if db.dialect == 'postgres':
        # Production DSQL had the app schema created once by hand
        # (scripts/migrate_schema_data.py); a fresh local database needs it
        # before migration 001 can create app.schema_migrations.
        db.execute_query("CREATE SCHEMA IF NOT EXISTS app", fetch=False)

    if _schema_is_empty() and os.getenv('MIGRATE_FROM_SCRATCH') != '1':
        # New database: start from production's real structure instead of
        # replaying the whole history (MIGRATE_FROM_SCRATCH=1 replays it).
        apply_baseline()
    else:
        print("🔑 Ensuring table ownership before migrating...")
        _ensure_table_ownership()

    # Get applied migrations
    applied = get_applied_migrations()
    print(f"   Already applied: {len(applied)} migration(s)")
    
    # Apply pending migrations
    pending_count = 0
    for migration in MIGRATIONS:
        if migration.version not in applied:
            print(f"   Applying migration {migration.version}: {migration.description}")
            try:
                # Apply migration
                migration.up()
                
                # Record migration
                db.execute_query(
                    "INSERT INTO app.schema_migrations (version, description) VALUES (%s, %s)",
                    (migration.version, migration.description),
                    fetch=False
                )
                pending_count += 1
            except Exception as e:
                print(f"   ❌ Error applying migration {migration.version}: {e}")
                raise
    
    if pending_count == 0:
        print("✅ Database is up to date")
    else:
        print(f"✅ Applied {pending_count} migration(s) successfully")
    
    return pending_count

def rollback_migration(version: str):
    """Rollback a specific migration (if down() is implemented)"""
    for migration in MIGRATIONS:
        if migration.version == version:
            print(f"Rolling back migration {version}...")
            migration.down()
            db.execute_query(
                "DELETE FROM app.schema_migrations WHERE version = %s",
                (version,),
                fetch=False
            )
            print(f"✅ Rolled back migration {version}")
            return
    print(f"❌ Migration {version} not found")

def list_migrations():
    """List all migrations and their status"""
    db.init_pool()
    applied = get_applied_migrations()
    
    print("\n📋 Migration Status:")
    print("-" * 70)
    print(f"{'Version':<10} {'Status':<15} {'Description'}")
    print("-" * 70)
    
    for migration in MIGRATIONS:
        status = "✅ Applied" if migration.version in applied else "⏳ Pending"
        print(f"{migration.version:<10} {status:<15} {migration.description}")
    
    print("-" * 70)
    print(f"Total: {len(MIGRATIONS)} migrations, {len(applied)} applied, {len(MIGRATIONS) - len(applied)} pending\n")

if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1:
        command = sys.argv[1]
        
        if command == "list":
            list_migrations()
        elif command == "migrate":
            apply_migrations()
        elif command == "rollback" and len(sys.argv) > 2:
            version = sys.argv[2]
            rollback_migration(version)
        else:
            print("Usage:")
            print("  python migrate.py list       - List all migrations")
            print("  python migrate.py migrate    - Apply pending migrations")
            print("  python migrate.py rollback <version> - Rollback a migration")
    else:
        # Default: apply migrations
        apply_migrations()
