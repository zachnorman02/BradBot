"""
Database connection and utilities for BradBot
Supports Aurora DSQL with IAM authentication
"""
import os
import re
import json
import time
import boto3
import psycopg2
from psycopg2 import pool
from dotenv import load_dotenv
from typing import Optional

from utils.logger import logger

load_dotenv()

# Every execute_query/execute_many call runs synchronously on whatever
# thread calls it -- when that's the bot's event loop thread (most
# callers), a slow call blocks Discord gateway heartbeats right along with
# it. This doesn't fix that; it just makes a slow call visible in the logs
# instead of showing up only as an unexplained gateway RESUME later.
SLOW_QUERY_THRESHOLD_SECONDS = 1.0


class Database:
    """Database connection manager for BradBot"""

    def __init__(self):
        self.host = os.getenv('DB_HOST')
        self.port = int(os.getenv('DB_PORT', '5432'))
        self.database = os.getenv('DB_NAME', 'postgres')
        self.user = os.getenv('DB_USER', 'bradbotrole')
        self.use_iam_auth = os.getenv('USE_IAM_AUTH', 'true').lower() == 'true'
        self.region = os.getenv('AWS_REGION', 'us-east-1')
        # "dsql" (production, Aurora DSQL) or "postgres" (local Docker /
        # plain PostgreSQL). Defaults to dsql so production is unaffected
        # unless this is explicitly set.
        self.dialect = os.getenv('DB_DIALECT', 'dsql').strip().lower()
        if self.dialect not in ('dsql', 'postgres'):
            raise ValueError(f"DB_DIALECT must be 'dsql' or 'postgres', got {self.dialect!r}")
        self.connection_pool: Optional[pool.SimpleConnectionPool] = None
        self.persistent_panel_ids = set()
        
    def _get_iam_token(self) -> str:
        """Generate IAM authentication token for Aurora DSQL"""
        session = boto3.Session(region_name=self.region)
        dsql_client = session.client('dsql', region_name=self.region)
        
        # Generate authentication token
        token = dsql_client.generate_db_connect_auth_token(
            self.host, self.region
        )
        
        return token
    
    def get_connection_params(self) -> dict:
        """Get connection parameters for database"""
        params = {
            'host': self.host,
            'port': self.port,
            'database': self.database,
            'user': self.user,
            'sslmode': 'require',  # Require SSL but don't verify certificate
            'connect_timeout': 10
        }
        
        if self.use_iam_auth:
            # Use IAM authentication
            params['password'] = self._get_iam_token()
        else:
            # Use password authentication
            password = os.getenv('DB_PASSWORD')
            if not password:
                raise ValueError("DB_PASSWORD must be set when USE_IAM_AUTH=false")
            params['password'] = password
        
        return params
    
    def init_pool(self, minconn=1, maxconn=10):
        """Initialize connection pool"""
        if self.connection_pool:
            return
        
        params = self.get_connection_params()
        self.connection_pool = pool.SimpleConnectionPool(
            minconn,
            maxconn,
            **params
        )
    
    def get_connection(self):
        """Get a connection from the pool, handling IAM token expiration"""
        if not self.connection_pool:
            self.init_pool()
        
        max_retries = 2
        for attempt in range(max_retries):
            try:
                conn = self.connection_pool.getconn()
                # Test if connection is still valid
                with conn.cursor() as cursor:
                    cursor.execute("SELECT 1")
                return conn
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
                # Connection is bad, close the pool and reinitialize with fresh IAM token
                print(f"Database connection error (attempt {attempt + 1}/{max_retries}): {e}")
                try:
                    self.close_pool()
                except Exception:
                    pass
                if attempt < max_retries - 1:
                    self.init_pool()
                else:
                    raise
    
    def release_connection(self, conn):
        """Release a connection back to the pool"""
        if self.connection_pool:
            try:
                self.connection_pool.putconn(conn)
            except Exception:
                # If we can't release, just close it
                try:
                    conn.close()
                except Exception:
                    pass
    
    def close_pool(self):
        """Close all connections in the pool"""
        if self.connection_pool:
            self.connection_pool.closeall()
            self.connection_pool = None
    
    _ASYNC_INDEX_RE = re.compile(r'\bINDEX\s+ASYNC\b', re.IGNORECASE)

    def _adapt_query(self, query: str) -> str:
        """Translate DSQL-only syntax for plain PostgreSQL.

        Queries (migrations especially) are written for Aurora DSQL. The only
        DSQL-specific syntax plain Postgres rejects is CREATE INDEX ASYNC, so
        on DB_DIALECT=postgres that becomes an ordinary CREATE INDEX.
        """
        if self.dialect == 'postgres':
            return self._ASYNC_INDEX_RE.sub('INDEX', query)
        return query

    def execute_query(self, query: str, params: tuple = None, fetch: bool = True):
        """Execute a query and return results"""
        query = self._adapt_query(query)
        conn = None
        start = time.monotonic()
        try:
            conn = self.get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query, params)
                if fetch:
                    result = cursor.fetchall()
                    conn.commit()
                    return result
                conn.commit()
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise e
        finally:
            if conn:
                self.release_connection(conn)
            self._warn_if_slow(start, query)

    def execute_many(self, query: str, params_list: list):
        """Execute a query with multiple parameter sets"""
        query = self._adapt_query(query)
        conn = None
        start = time.monotonic()
        try:
            conn = self.get_connection()
            with conn.cursor() as cursor:
                cursor.executemany(query, params_list)
                conn.commit()
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise e
        finally:
            if conn:
                self.release_connection(conn)
            self._warn_if_slow(start, query)

    def _warn_if_slow(self, start: float, query: str) -> None:
        elapsed = time.monotonic() - start
        if elapsed > SLOW_QUERY_THRESHOLD_SECONDS:
            logger.warning(f"Slow DB call ({elapsed:.2f}s): {' '.join(query.split())[:200]}")

    # User preference methods
    def get_user_reply_notifications(self, user_id: int, guild_id: Optional[int]) -> bool:
        """Get user's reply notification preference. Defaults to True if not set.
        guild_id=None checks global setting.
        """
        query = """
        SELECT setting_value FROM app.user_settings 
        WHERE entity_type = 'user' 
        AND entity_id = %s 
        AND guild_id IS NOT DISTINCT FROM %s 
        AND setting_name = 'reply_notifications'
        ORDER BY updated_at DESC
        LIMIT 1
        """
        result = self.execute_query(query, (user_id, guild_id))
        if result:
            return result[0][0].lower() == 'true'
        return True  # Default: notifications enabled
    
    def set_user_reply_notifications(self, user_id: int, guild_id: Optional[int], enabled: bool):
        """Set user's reply notification preference. guild_id=None sets global setting."""
        # Aurora DSQL doesn't support ON CONFLICT, so delete old entries first
        delete_query = """
        DELETE FROM app.user_settings 
        WHERE entity_type = 'user' 
        AND entity_id = %s 
        AND guild_id IS NOT DISTINCT FROM %s 
        AND setting_name = 'reply_notifications'
        """
        self.execute_query(delete_query, (user_id, guild_id), fetch=False)
        
        # Then insert the new value
        insert_query = """
        INSERT INTO app.user_settings (entity_type, entity_id, guild_id, setting_name, setting_value, created_at, updated_at)
        VALUES ('user', %s, %s, 'reply_notifications', %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """
        self.execute_query(insert_query, (user_id, guild_id, 'true' if enabled else 'false'), fetch=False)
    
    def get_user_setting(self, user_id: int, guild_id: Optional[int], setting_name: str, default_value: bool = True) -> bool:
        """Get a user setting. Defaults to default_value if not set.
        guild_id=None checks global setting.
        """
        query = """
        SELECT setting_value FROM app.user_settings 
        WHERE entity_type = 'user' 
        AND entity_id = %s 
        AND guild_id IS NOT DISTINCT FROM %s 
        AND setting_name = %s
        ORDER BY updated_at DESC
        LIMIT 1
        """
        result = self.execute_query(query, (user_id, guild_id, setting_name))
        if result:
            return result[0][0].lower() == 'true'
        return default_value
    
    def set_user_setting(self, user_id: int, guild_id: Optional[int], setting_name: str, enabled: bool):
        """Set a user setting. guild_id=None sets global setting."""
        # Aurora DSQL doesn't support ON CONFLICT, so delete old entries first
        delete_query = """
        DELETE FROM app.user_settings 
        WHERE entity_type = 'user' 
        AND entity_id = %s 
        AND guild_id IS NOT DISTINCT FROM %s 
        AND setting_name = %s
        """
        self.execute_query(delete_query, (user_id, guild_id, setting_name), fetch=False)
        
        # Then insert the new value
        insert_query = """
        INSERT INTO app.user_settings (entity_type, entity_id, guild_id, setting_name, setting_value, created_at, updated_at)
        VALUES ('user', %s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """
        self.execute_query(insert_query, (user_id, guild_id, setting_name, 'true' if enabled else 'false'), fetch=False)
    
    # Guild settings methods
    def get_guild_link_replacement_enabled(self, guild_id: int) -> bool:
        """Get whether link replacement is enabled for a guild. Defaults to True."""
        query = """
        SELECT setting_value FROM app.guild_settings 
        WHERE guild_id = %s 
        AND setting_name = 'link_replacement_enabled'
        ORDER BY updated_at DESC
        LIMIT 1
        """
        result = self.execute_query(query, (guild_id,))
        if result:
            return result[0][0].lower() == 'true'
        return True  # Default: link replacement enabled
    
    def set_guild_link_replacement(self, guild_id: int, enabled: bool, changed_by_user_id: int = None, changed_by_username: str = None):
        """Set guild's link replacement preference"""
        # Aurora DSQL doesn't support ON CONFLICT, so delete old entries first
        delete_query = """
        DELETE FROM app.guild_settings 
        WHERE guild_id = %s 
        AND setting_name = 'link_replacement_enabled'
        """
        self.execute_query(delete_query, (guild_id,), fetch=False)
        
        # Then insert the new value
        insert_query = """
        INSERT INTO app.guild_settings (guild_id, setting_name, setting_value, created_at, updated_at)
        VALUES (%s, 'link_replacement_enabled', %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """
        self.execute_query(insert_query, (guild_id, 'true' if enabled else 'false'), fetch=False)
        
        # Log who made the change
        if changed_by_user_id:
            status = 'enabled' if enabled else 'disabled'
            username_info = f" ({changed_by_username})" if changed_by_username else ""
            print(f"🔧 Guild {guild_id}: Link replacement {status} by user {changed_by_user_id}{username_info}")
    
    def get_guild_setting(self, guild_id: int, setting_name: str, default_value: str = 'true') -> str:
        """Get a guild setting value. Returns default_value if not set."""
        query = """
        SELECT setting_value FROM app.guild_settings 
        WHERE guild_id = %s 
        AND setting_name = %s
        ORDER BY updated_at DESC
        LIMIT 1
        """
        result = self.execute_query(query, (guild_id, setting_name))
        if result:
            return result[0][0]
        return default_value
    
    def set_guild_setting(self, guild_id: int, setting_name: str, setting_value: str):
        """Set a guild setting"""
        # Aurora DSQL doesn't support ON CONFLICT, so delete old entries first
        delete_query = """
        DELETE FROM app.guild_settings 
        WHERE guild_id = %s 
        AND setting_name = %s
        """
        self.execute_query(delete_query, (guild_id, setting_name), fetch=False)
        
        # Then insert the new value
        insert_query = """
        INSERT INTO app.guild_settings (guild_id, setting_name, setting_value, created_at, updated_at)
        VALUES (%s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """
        self.execute_query(insert_query, (guild_id, setting_name, setting_value), fetch=False)

    def get_guild_settings_by_name(self, setting_name: str) -> list[dict]:
        """Get all guild settings for a given setting name."""
        query = """
        SELECT guild_id, setting_value
        FROM app.guild_settings
        WHERE setting_name = %s
        ORDER BY guild_id
        """
        rows = self.execute_query(query, (setting_name,))
        return [
            {
                'guild_id': row[0],
                'setting_value': row[1]
            } for row in rows
        ]

    # Birthday methods
    def set_birthday(
        self,
        guild_id: int,
        user_id: int,
        year: Optional[int],
        month: int,
        day: Optional[int]
    ):
        """Set or update a user's birthday for a guild."""
        delete_query = """
        DELETE FROM app.birthdays
        WHERE guild_id = %s AND user_id = %s
        """
        self.execute_query(delete_query, (guild_id, user_id), fetch=False)
        insert_query = """
        INSERT INTO app.birthdays (guild_id, user_id, year, month, day, last_announced, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """
        self.execute_query(insert_query, (guild_id, user_id, year, month, day), fetch=False)

    def clear_birthday(self, guild_id: int, user_id: int):
        """Remove a user's birthday for a guild."""
        query = """
        DELETE FROM app.birthdays
        WHERE guild_id = %s AND user_id = %s
        """
        self.execute_query(query, (guild_id, user_id), fetch=False)

    def get_birthday(self, guild_id: int, user_id: int) -> Optional[dict]:
        """Get a user's birthday for a guild."""
        query = """
        SELECT guild_id, user_id, year, month, day, last_announced
        FROM app.birthdays
        WHERE guild_id = %s AND user_id = %s
        """
        rows = self.execute_query(query, (guild_id, user_id))
        if rows:
            row = rows[0]
            return {
                'guild_id': row[0],
                'user_id': row[1],
                'year': row[2],
                'month': row[3],
                'day': row[4],
                'last_announced': row[5]
            }
        return None

    def get_birthdays_for_date(self, guild_id: int, month: int, day: int) -> list[dict]:
        """Get all birthdays for a guild on a specific month/day."""
        query = """
        SELECT guild_id, user_id, year, month, day, last_announced
        FROM app.birthdays
        WHERE guild_id = %s AND month = %s AND day = %s
        ORDER BY user_id
        """
        rows = self.execute_query(query, (guild_id, month, day))
        return [
            {
                'guild_id': row[0],
                'user_id': row[1],
                'year': row[2],
                'month': row[3],
                'day': row[4],
                'last_announced': row[5]
            } for row in rows
        ]

    def get_birthdays_for_month(self, guild_id: int, month: int) -> list[dict]:
        """Get all birthdays for a guild in a specific month."""
        query = """
        SELECT guild_id, user_id, year, month, day, last_announced
        FROM app.birthdays
        WHERE guild_id = %s AND month = %s
        ORDER BY day NULLS LAST, user_id
        """
        rows = self.execute_query(query, (guild_id, month))
        return [
            {
                'guild_id': row[0],
                'user_id': row[1],
                'year': row[2],
                'month': row[3],
                'day': row[4],
                'last_announced': row[5]
            } for row in rows
        ]

    def get_birthdays_for_guild(self, guild_id: int) -> list[dict]:
        """Get all birthdays for a guild."""
        query = """
        SELECT guild_id, user_id, year, month, day, last_announced
        FROM app.birthdays
        WHERE guild_id = %s
        ORDER BY month ASC, day NULLS LAST, user_id
        """
        rows = self.execute_query(query, (guild_id,))
        return [
            {
                'guild_id': row[0],
                'user_id': row[1],
                'year': row[2],
                'month': row[3],
                'day': row[4],
                'last_announced': row[5]
            } for row in rows
        ]

    def get_birthdays_with_year_and_day(self, guild_id: int) -> list[dict]:
        """Get birthdays with full date (year/month/day) for a guild."""
        query = """
        SELECT guild_id, user_id, year, month, day, last_announced
        FROM app.birthdays
        WHERE guild_id = %s AND year IS NOT NULL AND day IS NOT NULL
        ORDER BY user_id
        """
        rows = self.execute_query(query, (guild_id,))
        return [
            {
                'guild_id': row[0],
                'user_id': row[1],
                'year': row[2],
                'month': row[3],
                'day': row[4],
                'last_announced': row[5]
            } for row in rows
        ]

    def mark_birthday_announced(self, guild_id: int, user_id: int, announced_date):
        """Update last_announced for a user's birthday."""
        query = """
        UPDATE app.birthdays
        SET last_announced = %s, updated_at = CURRENT_TIMESTAMP
        WHERE guild_id = %s AND user_id = %s
        """
        self.execute_query(query, (announced_date, guild_id, user_id), fetch=False)
    
    # Message tracking methods
    def store_message_tracking(self, bot_message_id: int, user_id: int, guild_id: int, 
                               original_url: str, fixed_url: str):
        """Store tracking information for a bot's replacement message"""
        # Aurora DSQL doesn't support ON CONFLICT, so check if exists first
        check_query = "SELECT 1 FROM app.message_tracking WHERE message_id = %s"
        exists = self.execute_query(check_query, (bot_message_id,))
        
        if not exists:
            query = """
            INSERT INTO app.message_tracking (message_id, user_id, guild_id, original_url, fixed_url)
            VALUES (%s, %s, %s, %s, %s)
            """
            self.execute_query(query, (bot_message_id, user_id, guild_id, original_url, fixed_url), fetch=False)
    
    def get_message_original_user(self, bot_message_id: int) -> Optional[tuple]:
        """Get original user info for a bot message. Returns (user_id, guild_id) or None"""
        query = "SELECT user_id, guild_id FROM app.message_tracking WHERE message_id = %s"
        result = self.execute_query(query, (bot_message_id,))
        if result:
            return result[0]
        return None
    
    # Booster role methods
    def store_booster_role(self, user_id: int, guild_id: int, role_id: int, 
                          role_name: str, color_hex: str, color_type: str = 'solid',
                          icon_hash: str = None, icon_data: bytes = None,
                          secondary_color_hex: str = None, tertiary_color_hex: str = None):
        """Store or update booster role configuration in database"""
        # Aurora DSQL doesn't support ON CONFLICT, so check if exists first
        check_query = "SELECT created_at FROM app.booster_roles WHERE user_id = %s AND guild_id = %s"
        existing = self.execute_query(check_query, (user_id, guild_id))
        
        if existing:
            # Get the original created_at timestamp
            original_created_at = existing[0][0]
            
            # Delete existing record
            delete_query = "DELETE FROM app.booster_roles WHERE user_id = %s AND guild_id = %s"
            self.execute_query(delete_query, (user_id, guild_id), fetch=False)
            
            # Insert with preserved created_at
            query = """
            INSERT INTO app.booster_roles 
            (user_id, guild_id, role_id, role_name, color_hex, color_type, icon_hash, icon_data, 
             secondary_color_hex, tertiary_color_hex, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
            """
            self.execute_query(query, (user_id, guild_id, role_id, role_name, color_hex, 
                                       color_type, icon_hash, icon_data, 
                                       secondary_color_hex, tertiary_color_hex, original_created_at), fetch=False)
        else:
            # Insert new record with current timestamp
            query = """
            INSERT INTO app.booster_roles 
            (user_id, guild_id, role_id, role_name, color_hex, color_type, icon_hash, icon_data, 
             secondary_color_hex, tertiary_color_hex, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """
            self.execute_query(query, (user_id, guild_id, role_id, role_name, color_hex, 
                                       color_type, icon_hash, icon_data, 
                                       secondary_color_hex, tertiary_color_hex), fetch=False)
    
    def get_booster_role(self, user_id: int, guild_id: int) -> Optional[dict]:
        """Get booster role configuration from database. Returns dict or None"""
        query = """
        SELECT role_id, role_name, color_hex, color_type, icon_hash, icon_data, 
               secondary_color_hex, tertiary_color_hex, created_at, updated_at
        FROM app.booster_roles 
        WHERE user_id = %s AND guild_id = %s
        """
        result = self.execute_query(query, (user_id, guild_id))
        if result:
            row = result[0]
            return {
                'role_id': row[0],
                'role_name': row[1],
                'color_hex': row[2],
                'color_type': row[3],
                'icon_hash': row[4],
                'icon_data': row[5],
                'secondary_color_hex': row[6],
                'tertiary_color_hex': row[7],
                'created_at': row[8],
                'updated_at': row[9]
            }
        return None
    
    def delete_booster_role(self, user_id: int, guild_id: int):
        """Delete booster role configuration from database"""
        query = "DELETE FROM app.booster_roles WHERE user_id = %s AND guild_id = %s"
        self.execute_query(query, (user_id, guild_id), fetch=False)
    
    def get_all_booster_roles(self, guild_id: int) -> list:
        """Get all booster role configurations for a guild. Returns list of dicts"""
        query = """
        SELECT user_id, role_id, role_name, color_hex, color_type, icon_hash, icon_data, 
               secondary_color_hex, tertiary_color_hex, created_at, updated_at
        FROM app.booster_roles 
        WHERE guild_id = %s
        """
        result = self.execute_query(query, (guild_id,))
        if result:
            return [{
                'user_id': row[0],
                'role_id': row[1],
                'role_name': row[2],
                'color_hex': row[3],
                'color_type': row[4],
                'icon_hash': row[5],
                'icon_data': row[6],
                'secondary_color_hex': row[7],
                'tertiary_color_hex': row[8],
                'created_at': row[9],
                'updated_at': row[10]
            } for row in result]
        return []
    
    def update_booster_role_id(self, user_id: int, guild_id: int, new_role_id: int):
        """Update the role_id for a booster role (when role is recreated)"""
        query = """
        UPDATE app.booster_roles 
        SET role_id = %s, updated_at = CURRENT_TIMESTAMP
        WHERE user_id = %s AND guild_id = %s
        """
        self.execute_query(query, (new_role_id, user_id, guild_id), fetch=False)
    
    def create_poll(self, guild_id: int, channel_id: int, creator_id: int, question: str, 
                    max_responses: int = None, close_at = None, show_responses: bool = False,
                    public_results: bool = True, allow_multiple_responses: bool = True) -> int:
        """Create a new poll and return its ID"""
        # Get next ID (Aurora DSQL doesn't support sequences)
        max_id_query = "SELECT COALESCE(MAX(id), 0) + 1 FROM app.polls"
        next_id = self.execute_query(max_id_query)[0][0]
        
        # Insert with explicit ID
        query = """
        INSERT INTO app.polls (id, guild_id, channel_id, creator_id, question, is_active, 
                               max_responses, close_at, show_responses, public_results, 
                               allow_multiple_responses, created_at)
        VALUES (%s, %s, %s, %s, %s, TRUE, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
        """
        self.execute_query(query, (next_id, guild_id, channel_id, creator_id, question, 
                                  max_responses, close_at, show_responses, public_results,
                                  allow_multiple_responses), fetch=False)
        return next_id
    
    def update_poll_message_id(self, poll_id: int, message_id: int):
        """Update the message ID for a poll"""
        query = "UPDATE app.polls SET message_id = %s WHERE id = %s"
        self.execute_query(query, (message_id, poll_id), fetch=False)
    
    def get_poll(self, poll_id: int) -> Optional[dict]:
        """Get poll information by ID"""
        query = """
        SELECT id, guild_id, channel_id, creator_id, question, message_id, is_active, 
               created_at, max_responses, close_at, show_responses, public_results,
               allow_multiple_responses
        FROM app.polls WHERE id = %s
        """
        result = self.execute_query(query, (poll_id,))
        if result:
            return {
                'id': result[0][0],
                'guild_id': result[0][1],
                'channel_id': result[0][2],
                'creator_id': result[0][3],
                'question': result[0][4],
                'message_id': result[0][5],
                'is_active': result[0][6],
                'created_at': result[0][7],
                'max_responses': result[0][8],
                'close_at': result[0][9],
                'show_responses': result[0][10],
                'public_results': result[0][11],
                'allow_multiple_responses': result[0][12]
            }
        return None
    
    def store_poll_response(self, poll_id: int, user_id: int, username: str, response_text: str):
        """Store a user's response to a poll"""
        # Check if poll is still active
        poll = self.get_poll(poll_id)
        if not poll or not poll['is_active']:
            raise Exception("This poll is closed or does not exist")
        
        # Check if user already responded
        check_query = "SELECT id FROM app.poll_responses WHERE poll_id = %s AND user_id = %s"
        existing = self.execute_query(check_query, (poll_id, user_id))
        
        if existing:
            # Check if multiple responses are allowed
            if not poll.get('allow_multiple_responses', True):
                raise Exception("You have already submitted a response to this poll")
            
            # Update existing response
            query = """
            UPDATE app.poll_responses 
            SET response_text = %s, username = %s, submitted_at = CURRENT_TIMESTAMP
            WHERE poll_id = %s AND user_id = %s
            """
            self.execute_query(query, (response_text, username, poll_id, user_id), fetch=False)
        else:
            # Get next ID (Aurora DSQL doesn't support sequences)
            max_id_query = "SELECT COALESCE(MAX(id), 0) + 1 FROM app.poll_responses"
            next_id = self.execute_query(max_id_query)[0][0]
            
            # Insert new response with explicit ID
            query = """
            INSERT INTO app.poll_responses (id, poll_id, user_id, username, response_text, submitted_at)
            VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
            """
            self.execute_query(query, (next_id, poll_id, user_id, username, response_text), fetch=False)
        
        # Check if poll should auto-close due to max_responses
        if poll['max_responses']:
            response_count = self.get_poll_response_count(poll_id)
            if response_count >= poll['max_responses']:
                self.close_poll(poll_id)

    # Starboard methods
    def upsert_starboard_board(self, guild_id: int, channel_id: int, emoji: str, threshold: int, allow_nsfw: bool) -> int:
        """Create or update a starboard for a guild/channel."""
        existing = self.execute_query(
            "SELECT id FROM app.starboard_boards WHERE guild_id = %s AND channel_id = %s",
            (guild_id, channel_id)
        )
        if existing:
            board_id = existing[0][0]
            update_query = """
            UPDATE app.starboard_boards
            SET emoji = %s, threshold = %s, allow_nsfw = %s, created_at = created_at
            WHERE id = %s
            """
            self.execute_query(update_query, (emoji, threshold, allow_nsfw, board_id), fetch=False)
            return board_id
        next_id = self.execute_query("SELECT COALESCE(MAX(id), 0) + 1 FROM app.starboard_boards")[0][0]
        insert_query = """
        INSERT INTO app.starboard_boards (id, guild_id, channel_id, emoji, threshold, allow_nsfw)
        VALUES (%s, %s, %s, %s, %s, %s)
        """
        self.execute_query(insert_query, (next_id, guild_id, channel_id, emoji, threshold, allow_nsfw), fetch=False)
        return next_id

    def delete_starboard_board(self, guild_id: int, channel_id: int):
        self.execute_query(
            "DELETE FROM app.starboard_boards WHERE guild_id = %s AND channel_id = %s",
            (guild_id, channel_id),
            fetch=False
        )

    def get_starboard_boards(self, guild_id: int) -> list[dict]:
        query = """
        SELECT id, channel_id, emoji, threshold, allow_nsfw
        FROM app.starboard_boards
        WHERE guild_id = %s
        ORDER BY channel_id
        """
        rows = self.execute_query(query, (guild_id,))
        return [
            {
                'id': row[0],
                'channel_id': row[1],
                'emoji': row[2],
                'threshold': row[3],
                'allow_nsfw': row[4]
            } for row in rows
        ]

    def get_starboard_board(self, guild_id: int, channel_id: int) -> Optional[dict]:
        query = """
        SELECT id, channel_id, emoji, threshold, allow_nsfw
        FROM app.starboard_boards
        WHERE guild_id = %s AND channel_id = %s
        """
        rows = self.execute_query(query, (guild_id, channel_id))
        if rows:
            row = rows[0]
            return {
                'id': row[0],
                'channel_id': row[1],
                'emoji': row[2],
                'threshold': row[3],
                'allow_nsfw': row[4]
            }
        return None

    def get_starboard_boards_by_emoji(self, guild_id: int, emoji: str) -> list[dict]:
        query = """
        SELECT id, channel_id, emoji, threshold, allow_nsfw
        FROM app.starboard_boards
        WHERE guild_id = %s AND emoji = %s
        """
        rows = self.execute_query(query, (guild_id, emoji))
        return [
            {
                'id': row[0],
                'channel_id': row[1],
                'emoji': row[2],
                'threshold': row[3],
                'allow_nsfw': row[4]
            } for row in rows
        ]

    def get_starboard_post(self, message_id: int, board_id: int) -> Optional[dict]:
        query = """
        SELECT message_id, board_id, star_message_id, guild_id, channel_id, author_id,
               current_count, forced, blocked
        FROM app.starboard_posts
        WHERE message_id = %s AND board_id = %s
        """
        rows = self.execute_query(query, (message_id, board_id))
        if rows:
            row = rows[0]
            return {
                'message_id': row[0],
                'board_id': row[1],
                'star_message_id': row[2],
                'guild_id': row[3],
                'channel_id': row[4],
                'author_id': row[5],
                'current_count': row[6],
                'forced': row[7],
                'blocked': row[8],
            }
        return None

    def upsert_starboard_post(
        self,
        message_id: int,
        board_id: int,
        guild_id: int,
        channel_id: int,
        author_id: int,
        star_message_id: int = None,
        count: int = 0,
        forced: bool = False,
        blocked: bool = False
    ):
        existing = self.get_starboard_post(message_id, board_id)
        if existing:
            update_query = """
            UPDATE app.starboard_posts
            SET star_message_id = %s,
                current_count = %s,
                forced = %s,
                blocked = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE message_id = %s AND board_id = %s
            """
            self.execute_query(
                update_query,
                (star_message_id, count, forced, blocked, message_id, board_id),
                fetch=False
            )
        else:
            insert_query = """
            INSERT INTO app.starboard_posts
            (message_id, board_id, star_message_id, guild_id, channel_id, author_id, current_count, forced, blocked)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            self.execute_query(
                insert_query,
                (message_id, board_id, star_message_id, guild_id, channel_id, author_id, count, forced, blocked),
                fetch=False
            )

    def update_starboard_post(self, message_id: int, board_id: int, **fields):
        if not fields:
            return
        updates = []
        params = []
        for key, value in fields.items():
            updates.append(f"{key} = %s")
            params.append(value)
        updates.append("updated_at = CURRENT_TIMESTAMP")
        params.extend([message_id, board_id])
        query = f"""
        UPDATE app.starboard_posts
        SET {', '.join(updates)}
        WHERE message_id = %s AND board_id = %s
        """
        self.execute_query(query, tuple(params), fetch=False)

    def delete_starboard_post(self, message_id: int, board_id: int):
        self.execute_query(
            "DELETE FROM app.starboard_posts WHERE message_id = %s AND board_id = %s",
            (message_id, board_id),
            fetch=False
        )

    def list_top_starboard_posts(self, board_id: int, limit: int = 10) -> list[dict]:
        query = """
        SELECT message_id, star_message_id, channel_id, author_id, current_count, forced, blocked
        FROM app.starboard_posts
        WHERE board_id = %s
        ORDER BY current_count DESC, created_at ASC
        LIMIT %s
        """
        rows = self.execute_query(query, (board_id, limit))
        return [
            {
                'message_id': row[0],
                'star_message_id': row[1],
                'channel_id': row[2],
                'author_id': row[3],
                'current_count': row[4],
                'forced': row[5],
                'blocked': row[6],
            } for row in rows
        ]

    # Echo log methods
    def log_echo_message(
        self,
        guild_id: int,
        user_id: int,
        username: str,
        channel_id: int,
        message: str,
        message_id: int | None = None
    ):
        """Store a record of an /echo command."""
        next_id = self.execute_query("SELECT COALESCE(MAX(id), 0) + 1 FROM app.echo_logs")[0][0]
        query = """
        INSERT INTO app.echo_logs (id, guild_id, user_id, username, channel_id, message_id, message)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """
        self.execute_query(
            query,
            (next_id, guild_id, user_id, username, channel_id, message_id, message),
            fetch=False
        )

    # Command bans
    def ban_user_for_command(
        self,
        guild_id: int,
        user_id: int,
        command: str,
        reason: str = "",
        banned_by: int | None = None
    ):
        """Ban a user from a specific command."""
        command_key = command.lower()
        # Aurora DSQL lacks ON CONFLICT; delete then insert.
        self.execute_query(
            "DELETE FROM app.command_bans WHERE guild_id = %s AND user_id = %s AND command = %s",
            (guild_id, user_id, command_key),
            fetch=False
        )
        self.execute_query(
            """
            INSERT INTO app.command_bans (guild_id, user_id, command, reason, banned_by, created_at)
            VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
            """,
            (guild_id, user_id, command_key, reason or '', banned_by),
            fetch=False
        )

    def unban_user_for_command(self, guild_id: int, user_id: int, command: str):
        """Remove a user's ban for a specific command."""
        self.execute_query(
            "DELETE FROM app.command_bans WHERE guild_id = %s AND user_id = %s AND command = %s",
            (guild_id, user_id, command.lower()),
            fetch=False
        )

    def is_user_banned_for_command(self, guild_id: int, user_id: int, command: str) -> tuple[bool, str | None]:
        """Return whether a user is banned for a command and the stored reason."""
        result = self.execute_query(
            """
            SELECT reason FROM app.command_bans
            WHERE guild_id = %s AND user_id = %s AND command = %s
            LIMIT 1
            """,
            (guild_id, user_id, command.lower())
        )
        if result:
            reason = result[0][0]
            return True, reason if reason else None
        return False, None

    # Command toggles (per guild)
    def set_command_enabled(self, guild_id: int, command: str, enabled: bool):
        """Enable or disable a command for a guild."""
        command_key = command.lower()
        # Aurora DSQL lacks ON CONFLICT; delete then insert.
        self.execute_query(
            "DELETE FROM app.command_toggles WHERE guild_id = %s AND command = %s",
            (guild_id, command_key),
            fetch=False
        )
        self.execute_query(
            """
            INSERT INTO app.command_toggles (guild_id, command, enabled, updated_at)
            VALUES (%s, %s, %s, CURRENT_TIMESTAMP)
            """,
            (guild_id, command_key, enabled),
            fetch=False
        )

    def is_command_disabled(self, guild_id: int, command: str) -> bool:
        """Return True if the command is disabled in the guild."""
        result = self.execute_query(
            """
            SELECT enabled FROM app.command_toggles
            WHERE guild_id = %s AND command = %s
            LIMIT 1
            """,
            (guild_id, command.lower())
        )
        if result:
            return not result[0][0]
        return False

    # Counting feature
    def set_counting_config(self, guild_id: int, channel_id: int, idiot_role_id: int | None, next_number: int = 1):
        """Upsert counting configuration for a guild."""
        self.execute_query(
            "DELETE FROM app.counting_configs WHERE guild_id = %s",
            (guild_id,),
            fetch=False
        )
        self.execute_query(
            """
            INSERT INTO app.counting_configs (guild_id, channel_id, idiot_role_id, next_number)
            VALUES (%s, %s, %s, %s)
            """,
            (guild_id, channel_id, idiot_role_id, next_number),
            fetch=False
        )

    def clear_counting_config(self, guild_id: int):
        """Remove counting config for a guild. Any already-scheduled penalty
        role removals (app.scheduled_roles) are left alone -- they're not
        counting-specific rows, just generic scheduled changes."""
        self.execute_query("DELETE FROM app.counting_configs WHERE guild_id = %s", (guild_id,), fetch=False)

    def get_counting_config(self, guild_id: int) -> dict | None:
        """Fetch counting config for a guild."""
        result = self.execute_query(
            """
            SELECT guild_id, channel_id, idiot_role_id, next_number, last_user_id
            FROM app.counting_configs
            WHERE guild_id = %s
            LIMIT 1
            """,
            (guild_id,)
        )
        if not result:
            return None
        guild_id, channel_id, idiot_role_id, next_number, last_user_id = result[0]
        return {
            "guild_id": guild_id,
            "channel_id": channel_id,
            "idiot_role_id": idiot_role_id,
            "next_number": int(next_number),
            "last_user_id": int(last_user_id) if last_user_id else None,
        }

    def update_counting_state(self, guild_id: int, next_number: int, last_user_id: int | None):
        """Persist next expected number and last user."""
        self.execute_query(
            """
            UPDATE app.counting_configs
            SET next_number = %s, last_user_id = %s, updated_at = CURRENT_TIMESTAMP
            WHERE guild_id = %s
            """,
            (next_number, last_user_id, guild_id),
            fetch=False
        )

    def set_counting_number(self, guild_id: int, next_number: int):
        """Set the next expected counting number."""
        self.execute_query(
            """
            UPDATE app.counting_configs
            SET next_number = %s, updated_at = CURRENT_TIMESTAMP
            WHERE guild_id = %s
            """,
            (next_number, guild_id),
            fetch=False
        )


    def log_tts_message(
        self,
        guild_id: int,
        user_id: int,
        username: str,
        channel_id: int,
        voice_channel_id: int | None,
        message_id: int | None,
        text: str,
        voice: str | None,
        engine: str | None,
        language: str | None,
        provider: str,
        announce_author: bool,
        post_text: bool
    ):
        """Store a record of a /voice tts command."""
        provider_to_store = provider or 'polly'
        next_id = self.execute_query("SELECT COALESCE(MAX(id), 0) + 1 FROM app.tts_logs")[0][0]
        query = """
        INSERT INTO app.tts_logs (
            id,
            guild_id,
            user_id,
            username,
            channel_id,
            voice_channel_id,
            message_id,
            text,
            voice,
            engine,
            language,
            provider,
            announce_author,
            post_text
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        self.execute_query(
            query,
            (
                next_id,
                guild_id,
                user_id,
                username,
                channel_id,
                voice_channel_id,
                message_id,
                text,
                voice,
                engine,
                language,
                provider_to_store,
                announce_author,
                post_text
            ),
            fetch=False
        )
    
    def get_poll_responses(self, poll_id: int) -> list:
        """Get all responses for a poll"""
        query = """
        SELECT user_id, username, response_text, submitted_at
        FROM app.poll_responses
        WHERE poll_id = %s
        ORDER BY submitted_at ASC
        """
        results = self.execute_query(query, (poll_id,))
        if results:
            return [
                {
                    'user_id': row[0],
                    'username': row[1],
                    'response_text': row[2],
                    'submitted_at': row[3]
                }
                for row in results
            ]
        return []
    
    def get_poll_response_count(self, poll_id: int) -> int:
        """Get the number of responses for a poll"""
        query = "SELECT COUNT(*) FROM app.poll_responses WHERE poll_id = %s"
        result = self.execute_query(query, (poll_id,))
        return result[0][0] if result else 0
    
    def close_poll(self, poll_id: int):
        """Close a poll to prevent new responses"""
        query = "UPDATE app.polls SET is_active = FALSE WHERE id = %s"
        self.execute_query(query, (poll_id,), fetch=False)
    
    def reopen_poll(self, poll_id: int):
        """Reopen a poll to allow new responses"""
        query = "UPDATE app.polls SET is_active = TRUE WHERE id = %s"
        self.execute_query(query, (poll_id,), fetch=False)

    def set_poll_show_responses(self, poll_id: int, show_responses: bool):
        """Update whether a poll shows responses on its message"""
        query = "UPDATE app.polls SET show_responses = %s WHERE id = %s"
        self.execute_query(query, ('true' if show_responses else 'false', poll_id), fetch=False)

    def get_active_polls(self, guild_id: int) -> list:
        """Get all active polls in a guild"""
        query = """
        SELECT id, channel_id, creator_id, question, created_at
        FROM app.polls
        WHERE guild_id = %s AND is_active = TRUE
        ORDER BY created_at DESC
        """
        results = self.execute_query(query, (guild_id,))
        if results:
            return [
                {
                    'id': row[0],
                    'channel_id': row[1],
                    'creator_id': row[2],
                    'question': row[3],
                    'created_at': row[4]
                }
                for row in results
            ]
        return []

    def get_recent_polls(self, guild_id: int, limit: int = 25) -> list:
        """Get the most recent polls (active or closed) in a guild, for
        poll_id autocomplete -- unlike get_active_polls, this includes
        closed polls since results/wordcloud/stats/reopen all operate on
        those too."""
        query = """
        SELECT id, question, is_active
        FROM app.polls
        WHERE guild_id = %s
        ORDER BY created_at DESC
        LIMIT %s
        """
        results = self.execute_query(query, (guild_id, limit))
        if results:
            return [{'id': row[0], 'question': row[1], 'is_active': row[2]} for row in results]
        return []

    # Persistent panel methods
    def save_persistent_panel(self, message_id: int, guild_id: int, channel_id: int,
                               panel_type: str, metadata: Optional[dict] = None):
        """Insert or update a persistent panel record."""
        query = """
        INSERT INTO app.persistent_panels (message_id, guild_id, channel_id, panel_type, metadata, updated_at)
        VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
        ON CONFLICT (message_id)
        DO UPDATE SET
            guild_id = EXCLUDED.guild_id,
            channel_id = EXCLUDED.channel_id,
            panel_type = EXCLUDED.panel_type,
            metadata = EXCLUDED.metadata,
            updated_at = CURRENT_TIMESTAMP
        """
        metadata_json = json.dumps(metadata) if metadata else None
        self.execute_query(query, (message_id, guild_id, channel_id, panel_type, metadata_json), fetch=False)
        self.persistent_panel_ids.add(message_id)

    def delete_persistent_panel(self, message_id: int):
        """Remove a persistent panel record."""
        query = "DELETE FROM app.persistent_panels WHERE message_id = %s"
        self.execute_query(query, (message_id,), fetch=False)
        self.persistent_panel_ids.discard(message_id)

    def get_persistent_panels(self, panel_type: Optional[str] = None) -> list:
        """Fetch stored persistent panels, optionally filtered by type."""
        if panel_type:
            query = """
            SELECT message_id, guild_id, channel_id, panel_type, metadata
            FROM app.persistent_panels
            WHERE panel_type = %s
            ORDER BY created_at ASC
            """
            params = (panel_type,)
        else:
            query = """
            SELECT message_id, guild_id, channel_id, panel_type, metadata
            FROM app.persistent_panels
            ORDER BY created_at ASC
            """
            params = None
        results = self.execute_query(query, params)
        if not results:
            return []
        panels = []
        for row in results:
            metadata = json.loads(row[4]) if row[4] else None
            panels.append({
                'message_id': row[0],
                'guild_id': row[1],
                'channel_id': row[2],
                'panel_type': row[3],
                'metadata': metadata
            })
            self.persistent_panel_ids.add(row[0])
        return panels
    
    # Reminder methods
    def create_reminder(self, user_id: int, message: str, remind_at, guild_id: int = None, channel_id: int = None) -> int:
        """Create a new reminder and return its ID"""
        # Get next ID
        max_id_query = "SELECT COALESCE(MAX(id), 0) + 1 FROM app.reminders"
        next_id = self.execute_query(max_id_query)[0][0]
        
        # Insert reminder
        query = """
        INSERT INTO app.reminders (id, user_id, guild_id, channel_id, message, remind_at, created_at, is_sent)
        VALUES (%s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, FALSE)
        """
        self.execute_query(query, (next_id, user_id, guild_id, channel_id, message, remind_at), fetch=False)
        return next_id
    
    def get_pending_reminders(self):
        """Get all reminders that are due and haven't been sent"""
        query = """
        SELECT id, user_id, guild_id, channel_id, message, remind_at
        FROM app.reminders
        WHERE is_sent = FALSE AND remind_at <= CURRENT_TIMESTAMP
        ORDER BY remind_at ASC
        """
        results = self.execute_query(query)
        if results:
            return [
                {
                    'id': row[0],
                    'user_id': row[1],
                    'guild_id': row[2],
                    'channel_id': row[3],
                    'message': row[4],
                    'remind_at': row[5]
                }
                for row in results
            ]
        return []
    
    def mark_reminder_sent(self, reminder_id: int):
        """Mark a reminder as sent"""
        query = "UPDATE app.reminders SET is_sent = TRUE WHERE id = %s"
        self.execute_query(query, (reminder_id,), fetch=False)

    def get_pending_reminders_for_user(self, user_id: int) -> list[dict]:
        """Get a user's own not-yet-sent reminders, soonest first -- for
        /utility remind_cancel's autocomplete and ownership check."""
        query = """
        SELECT id, message, remind_at
        FROM app.reminders
        WHERE user_id = %s AND is_sent = FALSE
        ORDER BY remind_at ASC
        """
        results = self.execute_query(query, (user_id,))
        return [{'id': row[0], 'message': row[1], 'remind_at': row[2]} for row in results or []]

    def delete_reminder(self, reminder_id: int):
        """Delete a reminder"""
        query = "DELETE FROM app.reminders WHERE id = %s"
        self.execute_query(query, (reminder_id,), fetch=False)
    
    # Timer methods
    def create_timer(self, user_id: int, guild_id: int, channel_id: int, label: str, end_time) -> int:
        """Create a new timer and return its ID"""
        # Get next ID
        max_id_query = "SELECT COALESCE(MAX(id), 0) + 1 FROM app.timers"
        next_id = self.execute_query(max_id_query)[0][0]
        
        # Insert timer
        query = """
        INSERT INTO app.timers (id, user_id, guild_id, channel_id, label, end_time, created_at, is_complete)
        VALUES (%s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, FALSE)
        """
        self.execute_query(query, (next_id, user_id, guild_id, channel_id, label, end_time), fetch=False)
        return next_id
    
    def update_timer_message_id(self, timer_id: int, message_id: int):
        """Update the message ID for a timer"""
        query = "UPDATE app.timers SET message_id = %s WHERE id = %s"
        self.execute_query(query, (message_id, timer_id), fetch=False)
    
    def get_active_timers(self):
        """Get all active timers"""
        query = """
        SELECT id, user_id, guild_id, channel_id, message_id, label, end_time
        FROM app.timers
        WHERE is_complete = FALSE
        ORDER BY end_time ASC
        """
        results = self.execute_query(query)
        if results:
            return [
                {
                    'id': row[0],
                    'user_id': row[1],
                    'guild_id': row[2],
                    'channel_id': row[3],
                    'message_id': row[4],
                    'label': row[5],
                    'end_time': row[6]
                }
                for row in results
            ]
        return []
    
    def mark_timer_complete(self, timer_id: int):
        """Mark a timer as complete"""
        query = "UPDATE app.timers SET is_complete = TRUE WHERE id = %s"
        self.execute_query(query, (timer_id,), fetch=False)
    
    # Task logging methods
    def log_task_start(self, task_name: str, guild_id: Optional[int] = None, details: Optional[dict] = None) -> int:
        """Log the start of an automated task. Returns the log ID."""
        # Generate timestamp-based ID (microseconds since epoch)
        log_id = int(time.time() * 1_000_000)
        
        query = """
        INSERT INTO app.task_logs (id, task_name, guild_id, started_at, status, details)
        VALUES (%s, %s, %s, CURRENT_TIMESTAMP, 'running', %s)
        """
        self.execute_query(query, (log_id, task_name, guild_id, json.dumps(details) if details else None), fetch=False)
        return log_id
    
    def log_task_complete(self, log_id: int, status: str = 'success', details: Optional[dict] = None, error_message: Optional[str] = None):
        """Log the completion of an automated task."""
        query = """
        UPDATE app.task_logs 
        SET completed_at = CURRENT_TIMESTAMP, status = %s, details = %s, error_message = %s
        WHERE id = %s
        """
        self.execute_query(query, (status, json.dumps(details) if details else None, error_message, log_id), fetch=False)
    
    def get_recent_task_logs(self, task_name: Optional[str] = None, limit: int = 50):
        """Get recent task logs, optionally filtered by task name."""
        if task_name:
            query = """
            SELECT id, task_name, guild_id, started_at, completed_at, status, details, error_message
            FROM app.task_logs
            WHERE task_name = %s
            ORDER BY started_at DESC
            LIMIT %s
            """
            results = self.execute_query(query, (task_name, limit))
        else:
            query = """
            SELECT id, task_name, guild_id, started_at, completed_at, status, details, error_message
            FROM app.task_logs
            ORDER BY started_at DESC
            LIMIT %s
            """
            results = self.execute_query(query, (limit,))
        
        if results:
            return [
                {
                    'id': row[0],
                    'task_name': row[1],
                    'guild_id': row[2],
                    'started_at': row[3],
                    'completed_at': row[4],
                    'status': row[5],
                    'details': json.loads(row[6]) if row[6] else None,
                    'error_message': row[7]
                }
                for row in results
            ]
        return []

    # Saved emoji/sticker methods
    def save_emoji(self, name: str, image_data: bytes, animated: bool, saved_by_user_id: int, 
                   saved_from_guild_id: Optional[int] = None, notes: Optional[str] = None,
                   is_sticker: bool = False, sticker_description: Optional[str] = None) -> int:
        """Save an emoji or sticker to the database. Returns the emoji ID."""
        # Generate timestamp-based ID
        emoji_id = int(time.time() * 1_000_000)
        
        query = """
        INSERT INTO app.saved_emojis (id, name, image_data, animated, is_sticker, sticker_description, saved_by_user_id, saved_from_guild_id, notes)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        self.execute_query(query, (emoji_id, name, image_data, animated, is_sticker, sticker_description, saved_by_user_id, saved_from_guild_id, notes), fetch=False)
        return emoji_id
    
    def get_saved_emoji(self, emoji_id: int):
        """Get a saved emoji or sticker by ID."""
        query = """
        SELECT id, name, image_data, animated, is_sticker, sticker_description, saved_by_user_id, saved_from_guild_id, created_at, notes
        FROM app.saved_emojis
        WHERE id = %s
        """
        results = self.execute_query(query, (emoji_id,))
        if results:
            row = results[0]
            return {
                'id': row[0],
                'name': row[1],
                'image_data': row[2],
                'animated': row[3],
                'is_sticker': row[4],
                'sticker_description': row[5],
                'saved_by_user_id': row[6],
                'saved_from_guild_id': row[7],
                'created_at': row[8],
                'notes': row[9]
            }
        return None
    
    # ============================================================================
    # CHANNEL RESTRICTIONS
    # ============================================================================
    
    def add_channel_restriction(self, guild_id: int, channel_id: int, blocking_role_id: int, mode: str = "block"):
        """Add a channel restriction.
        
        mode:
            - 'block': members WITH the role are blocked
            - 'require': members WITHOUT the role are blocked
        """
        # Aurora DSQL doesn't support ON CONFLICT, so delete old entry first
        delete_query = """
        DELETE FROM app.channel_restrictions
        WHERE guild_id = %s AND channel_id = %s AND blocking_role_id = %s AND mode = %s
        """
        self.execute_query(delete_query, (guild_id, channel_id, blocking_role_id, mode), fetch=False)
        
        # Insert new restriction
        insert_query = """
        INSERT INTO app.channel_restrictions (guild_id, channel_id, blocking_role_id, mode, created_at)
        VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP)
        """
        self.execute_query(insert_query, (guild_id, channel_id, blocking_role_id, mode), fetch=False)
        print(f"✅ Added channel restriction: guild={guild_id}, channel={channel_id}, blocking_role={blocking_role_id}, mode={mode}")
    
    def remove_channel_restriction(self, guild_id: int, channel_id: int, blocking_role_id: int, mode: str = "block"):
        """Remove a channel restriction."""
        query = """
        DELETE FROM app.channel_restrictions
        WHERE guild_id = %s AND channel_id = %s AND blocking_role_id = %s AND mode = %s
        """
        self.execute_query(query, (guild_id, channel_id, blocking_role_id, mode), fetch=False)
        print(f"✅ Removed channel restriction: guild={guild_id}, channel={channel_id}, blocking_role={blocking_role_id}, mode={mode}")
    
    def get_channel_restrictions(self, guild_id: int):
        """Get all channel restrictions for a guild."""
        query = """
        SELECT channel_id, blocking_role_id, mode, created_at
        FROM app.channel_restrictions
        WHERE guild_id = %s
        ORDER BY created_at DESC
        """
        result = self.execute_query(query, (guild_id,))
        
        if result:
            return [
                {
                    'channel_id': row[0],
                    'blocking_role_id': row[1],
                    'mode': row[2] or 'block',
                    'created_at': row[3]
                }
                for row in result
            ]
        return []
    
    # ============================================================================
    # Message Mirroring
    # ============================================================================
    
    # ============================================================================
    # Alarms
    # ============================================================================

    def add_alarm(self, alarm_id: str, guild_id: int, creator_id: int, channel_id: int, message: str, tts: bool, tone: bool, alternate: bool, repeat: int, interval_seconds: int, fire_at: str):
        """Persist a new alarm. `fire_at` should be a timestamp string accepted by the DB (ISO)."""
        # Delete any existing row with same id just in case
        try:
            delete_q = "DELETE FROM app.alarms WHERE id = %s"
            self.execute_query(delete_q, (alarm_id,), fetch=False)
        except Exception:
            pass

        insert_q = """
        INSERT INTO app.alarms (id, guild_id, creator_id, channel_id, message, tts, tone, alternate, repeat, interval_seconds, fire_at, created_at, fired)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, FALSE)
        """
        # store booleans as 'true'/'false' strings for Aurora DSQL compatibility
        self.execute_query(insert_q, (
            alarm_id,
            guild_id,
            creator_id,
            channel_id,
            message,
            'true' if tts else 'false',
            'true' if tone else 'false',
            'true' if alternate else 'false',
            int(repeat),
            int(interval_seconds) if interval_seconds is not None else None,
            fire_at
        ), fetch=False)

    def get_all_pending_alarms(self):
        """Return all non-fired alarms as list of rows."""
        # include repeat column
        query = "SELECT id, guild_id, creator_id, channel_id, message, tts, tone, alternate, repeat, interval_seconds, fire_at FROM app.alarms WHERE fired = FALSE"
        return self.execute_query(query)

    def get_alarms_for_guild(self, guild_id: int):
        # include repeat column
        query = "SELECT id, guild_id, creator_id, channel_id, message, tts, tone, alternate, repeat, interval_seconds, fire_at FROM app.alarms WHERE fired = FALSE AND guild_id = %s ORDER BY fire_at"
        return self.execute_query(query, (guild_id,))

    def mark_alarm_fired(self, alarm_id: str):
        query = "UPDATE app.alarms SET fired = TRUE WHERE id = %s"
        self.execute_query(query, (alarm_id,), fetch=False)

    def delete_alarm(self, alarm_id: str):
        query = "DELETE FROM app.alarms WHERE id = %s"
        self.execute_query(query, (alarm_id,), fetch=False)
    
    def add_message_mirror(self, guild_id: int, source_channel_id: int, target_channel_id: int):
        """Add a message mirror configuration."""
        # Aurora DSQL pattern: Delete then insert
        delete_query = """
        DELETE FROM app.message_mirrors
        WHERE guild_id = %s AND source_channel_id = %s AND target_channel_id = %s
        """
        self.execute_query(delete_query, (guild_id, source_channel_id, target_channel_id), fetch=False)
        
        insert_query = """
        INSERT INTO app.message_mirrors (guild_id, source_channel_id, target_channel_id, created_at)
        VALUES (%s, %s, %s, CURRENT_TIMESTAMP)
        """
        self.execute_query(insert_query, (guild_id, source_channel_id, target_channel_id), fetch=False)
        print(f"✅ Added message mirror: guild={guild_id}, source={source_channel_id}, target={target_channel_id}")
    
    def remove_message_mirror(self, guild_id: int, source_channel_id: int, target_channel_id: int):
        """Remove a message mirror configuration."""
        query = """
        DELETE FROM app.message_mirrors
        WHERE guild_id = %s AND source_channel_id = %s AND target_channel_id = %s
        """
        self.execute_query(query, (guild_id, source_channel_id, target_channel_id), fetch=False)
        print(f"✅ Removed message mirror: guild={guild_id}, source={source_channel_id}, target={target_channel_id}")
    
    def get_message_mirrors(self, guild_id: int, source_channel_id: int = None):
        """Get message mirror configurations for a guild or specific source channel."""
        if source_channel_id:
            query = """
            SELECT source_channel_id, target_channel_id, created_at
            FROM app.message_mirrors
            WHERE guild_id = %s AND source_channel_id = %s
            ORDER BY created_at ASC
            """
            result = self.execute_query(query, (guild_id, source_channel_id))
        else:
            query = """
            SELECT source_channel_id, target_channel_id, created_at
            FROM app.message_mirrors
            WHERE guild_id = %s
            ORDER BY source_channel_id, created_at ASC
            """
            result = self.execute_query(query, (guild_id,))
        
        if result:
            return [
                {
                    'source_channel_id': row[0],
                    'target_channel_id': row[1],
                    'created_at': row[2]
                }
                for row in result
            ]
        return []

    # ============================================================================
    # Scheduled Role Changes
    # ============================================================================

    def create_scheduled_role_change(self, guild_id: int, user_id: int, role_ids_to_add: list[int], role_ids_to_remove: list[int], run_at, created_by: int):
        """Create a scheduled role change entry."""
        sched_id = int(time.time() * 1_000_000)
        add_str = ",".join(str(rid) for rid in role_ids_to_add) if role_ids_to_add else ""
        remove_str = ",".join(str(rid) for rid in role_ids_to_remove) if role_ids_to_remove else ""
        query = """
        INSERT INTO app.scheduled_roles (id, guild_id, user_id, role_ids_to_add, role_ids_to_remove, run_at, created_by, status)
        VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')
        """
        self.execute_query(query, (sched_id, guild_id, user_id, add_str, remove_str, run_at, created_by), fetch=False)
        return sched_id

    def list_scheduled_role_changes(self, guild_id: int):
        """List scheduled role changes for a guild."""
        query = """
        SELECT id, user_id, role_ids_to_add, role_ids_to_remove, run_at, created_by, status, last_error
        FROM app.scheduled_roles
        WHERE guild_id = %s
        ORDER BY run_at ASC
        """
        rows = self.execute_query(query, (guild_id,))
        results = []
        for row in rows or []:
            add_ids = [int(x) for x in row[2].split(",") if x] if row[2] else []
            remove_ids = [int(x) for x in row[3].split(",") if x] if row[3] else []
            results.append({
                "id": row[0],
                "user_id": row[1],
                "add_ids": add_ids,
                "remove_ids": remove_ids,
                "run_at": row[4],
                "created_by": row[5],
                "status": row[6],
                "last_error": row[7]
            })
        return results

    def delete_scheduled_role_change(self, sched_id: int, guild_id: int):
        """Delete a scheduled role change."""
        self.execute_query("DELETE FROM app.scheduled_roles WHERE id = %s AND guild_id = %s", (sched_id, guild_id), fetch=False)

    def get_due_scheduled_role_changes(self, now):
        """Get scheduled role changes that are due to run."""
        query = """
        SELECT id, guild_id, user_id, role_ids_to_add, role_ids_to_remove, run_at
        FROM app.scheduled_roles
        WHERE status = 'pending' AND run_at <= %s
        ORDER BY run_at ASC
        LIMIT 50
        """
        rows = self.execute_query(query, (now,))
        results = []
        for row in rows or []:
            add_ids = [int(x) for x in row[3].split(",") if x] if row[3] else []
            remove_ids = [int(x) for x in row[4].split(",") if x] if row[4] else []
            results.append({
                "id": row[0],
                "guild_id": row[1],
                "user_id": row[2],
                "add_ids": add_ids,
                "remove_ids": remove_ids,
                "run_at": row[5],
            })
        return results

    def mark_scheduled_role_status(self, sched_id: int, status: str, error: str | None = None):
        """Update scheduled role status and optional error."""
        self.execute_query(
            "UPDATE app.scheduled_roles SET status = %s, last_error = %s WHERE id = %s",
            (status, error, sched_id),
            fetch=False
        )

    def get_pending_scheduled_role_changes_for_user(self, guild_id: int, user_id: int) -> list:
        """All pending scheduled role changes for one member in a guild,
        regardless of whether run_at has passed yet. Used for on-demand
        "does this specific person have one of these active/due right now"
        checks -- e.g. counting's penalty-role handling, which needs an
        immediate answer on their next message rather than waiting for the
        next scheduled_role_check sweep."""
        query = """
        SELECT id, role_ids_to_add, role_ids_to_remove, run_at
        FROM app.scheduled_roles
        WHERE guild_id = %s AND user_id = %s AND status = 'pending'
        ORDER BY run_at ASC
        """
        rows = self.execute_query(query, (guild_id, user_id))
        results = []
        for row in rows or []:
            add_ids = [int(x) for x in row[1].split(",") if x] if row[1] else []
            remove_ids = [int(x) for x in row[2].split(",") if x] if row[2] else []
            results.append({"id": row[0], "add_ids": add_ids, "remove_ids": remove_ids, "run_at": row[3]})
        return results

    # ============================================================================
    # Member Activity Tracking
    # ============================================================================

    def log_member_activity(self, guild_id: int, user_id: int, timestamp):
        """Upsert member's last message timestamp."""
        delete_query = "DELETE FROM app.member_activity WHERE guild_id = %s AND user_id = %s"
        self.execute_query(delete_query, (guild_id, user_id), fetch=False)
        insert_query = """
        INSERT INTO app.member_activity (guild_id, user_id, last_message_at)
        VALUES (%s, %s, %s)
        """
        self.execute_query(insert_query, (guild_id, user_id, timestamp), fetch=False)

    def get_member_last_activity(self, guild_id: int, user_id: int):
        """Get a member's last message timestamp, or None."""
        res = self.execute_query(
            "SELECT last_message_at FROM app.member_activity WHERE guild_id = %s AND user_id = %s LIMIT 1",
            (guild_id, user_id)
        )
        if res:
            return res[0][0]
        return None
    
    def track_mirrored_message(self, original_message_id: int, original_channel_id: int, 
                               mirror_message_id: int, mirror_channel_id: int, guild_id: int):
        """Track a mirrored message for future updates/deletes."""
        # Aurora DSQL pattern: Delete then insert
        delete_query = """
        DELETE FROM app.mirrored_messages
        WHERE original_message_id = %s AND mirror_channel_id = %s
        """
        self.execute_query(delete_query, (original_message_id, mirror_channel_id), fetch=False)
        
        insert_query = """
        INSERT INTO app.mirrored_messages 
        (original_message_id, original_channel_id, mirror_message_id, mirror_channel_id, guild_id, created_at)
        VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
        """
        self.execute_query(insert_query, (original_message_id, original_channel_id, 
                                          mirror_message_id, mirror_channel_id, guild_id), fetch=False)
    
    def get_mirrored_messages(self, original_message_id: int):
        """Get all mirror copies of an original message."""
        query = """
        SELECT mirror_message_id, mirror_channel_id, guild_id
        FROM app.mirrored_messages
        WHERE original_message_id = %s
        """
        result = self.execute_query(query, (original_message_id,))
        
        if result:
            return [
                {
                    'mirror_message_id': row[0],
                    'mirror_channel_id': row[1],
                    'guild_id': row[2]
                }
                for row in result
            ]
        return []
    
    def delete_mirrored_message_tracking(self, original_message_id: int):
        """Delete all tracking entries for an original message."""
        query = """
        DELETE FROM app.mirrored_messages
        WHERE original_message_id = %s
        """
        self.execute_query(query, (original_message_id,), fetch=False)
    
    def search_saved_emojis(self, search_term: Optional[str] = None, limit: int = 25, only_stickers: bool = False, only_emojis: bool = False):
        """Search saved emojis/stickers by name."""
        conditions = []
        params = []
        
        if search_term:
            conditions.append("name ILIKE %s")
            params.append(f'%{search_term}%')
        
        if only_stickers:
            conditions.append("is_sticker = TRUE")
        elif only_emojis:
            conditions.append("is_sticker = FALSE")
        
        where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""
        params.append(limit)
        
        query = f"""
        SELECT id, name, image_data, animated, is_sticker, sticker_description, saved_by_user_id, saved_from_guild_id, created_at, notes
        FROM app.saved_emojis
        {where_clause}
        ORDER BY created_at DESC
        LIMIT %s
        """
        results = self.execute_query(query, tuple(params))
        
        if results:
            return [
                {
                    'id': row[0],
                    'name': row[1],
                    'image_data': row[2],
                    'animated': row[3],
                    'is_sticker': row[4],
                    'sticker_description': row[5],
                    'saved_by_user_id': row[6],
                    'saved_from_guild_id': row[7],
                    'created_at': row[8],
                    'notes': row[9]
                }
                for row in results
            ]
        return []
    
    def delete_saved_emoji(self, emoji_id: int):
        """Delete a saved emoji."""
        query = "DELETE FROM app.saved_emojis WHERE id = %s"
        self.execute_query(query, (emoji_id,), fetch=False)

    # ========================================================================
    # ROLE RULES
    # ========================================================================
    
    def add_role_rule(self, guild_id: int, rule_name: str, trigger_role_id: int, 
                      roles_to_add: list[int] = None, roles_to_remove: list[int] = None):
        """
        Add or update a role rule.
        
        Args:
            guild_id: Guild ID
            rule_name: Name for this rule (e.g., "verified_roles")
            trigger_role_id: Role ID that triggers this rule when added
            roles_to_add: List of role IDs to add when triggered
            roles_to_remove: List of role IDs to remove when triggered
        """
        roles_to_add = roles_to_add or []
        roles_to_remove = roles_to_remove or []

        # Convert lists to comma-separated strings
        add_str = ','.join(str(rid) for rid in roles_to_add) if roles_to_add else ''
        remove_str = ','.join(str(rid) for rid in roles_to_remove) if roles_to_remove else ''

        # Generate ID from MAX + 1
        max_id_query = "SELECT COALESCE(MAX(id), 0) FROM app.role_rules"
        max_id_result = self.execute_query(max_id_query)
        new_id = (max_id_result[0][0] if max_id_result else 0) + 1

        # rule_name is derived from the trigger + add/remove roles (see
        # commands/permissions/helpers.generate_role_rule_name), so any
        # change to those roles produces a different name rather than an
        # in-place edit of the same row. If this exact combo has been seen
        # before for this guild (including a previously-disabled row),
        # reuse/reenable that row. Otherwise, this is a new combo for this
        # trigger: retire whichever row is currently active for that
        # trigger before inserting the new one, so only one variant per
        # trigger role is ever enabled at a time.
        existing = self.execute_query(
            "SELECT id FROM app.role_rules WHERE guild_id = %s AND rule_name = %s",
            (guild_id, rule_name),
        )
        if existing:
            self.execute_query(
                """
                UPDATE app.role_rules
                SET trigger_role_id = %s, roles_to_add = %s, roles_to_remove = %s,
                    enabled = TRUE, updated_at = CURRENT_TIMESTAMP
                WHERE guild_id = %s AND rule_name = %s
                """,
                (trigger_role_id, add_str, remove_str, guild_id, rule_name),
                fetch=False,
            )
            return

        self.execute_query(
            "UPDATE app.role_rules SET enabled = FALSE, updated_at = CURRENT_TIMESTAMP "
            "WHERE guild_id = %s AND trigger_role_id = %s AND enabled = TRUE",
            (guild_id, trigger_role_id),
            fetch=False,
        )
        self.execute_query(
            """
            INSERT INTO app.role_rules
                (id, guild_id, rule_name, trigger_role_id, roles_to_add, roles_to_remove, enabled, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, TRUE, CURRENT_TIMESTAMP)
            """,
            (new_id, guild_id, rule_name, trigger_role_id, add_str, remove_str),
            fetch=False,
        )
    
    def remove_role_rule(self, guild_id: int, rule_name: str):
        """Remove a role rule by name."""
        query = "DELETE FROM app.role_rules WHERE guild_id = %s AND rule_name = %s"
        self.execute_query(query, (guild_id, rule_name), fetch=False)
    
    def get_role_rules(self, guild_id: int, enabled_only: bool = True):
        """Get role rules for a guild. By default, only the currently-active
        (enabled) variant per trigger role -- disabled rows are past combos
        kept around so configure can silently reenable them later."""
        query = """
        SELECT id, rule_name, trigger_role_id, roles_to_add, roles_to_remove, created_at, updated_at, enabled
        FROM app.role_rules
        WHERE guild_id = %s
        """ + (" AND enabled = TRUE" if enabled_only else "") + """
        ORDER BY rule_name
        """
        results = self.execute_query(query, (guild_id,))

        if results:
            return [self._row_to_role_rule(row) for row in results]
        return []

    def get_role_rule(self, guild_id: int, rule_name: str):
        """Get a specific role rule by its (derived) name, regardless of enabled state."""
        query = """
        SELECT id, rule_name, trigger_role_id, roles_to_add, roles_to_remove, created_at, updated_at, enabled
        FROM app.role_rules
        WHERE guild_id = %s AND rule_name = %s
        """
        result = self.execute_query(query, (guild_id, rule_name))
        return self._row_to_role_rule(result[0]) if result else None

    def get_active_role_rule_for_trigger(self, guild_id: int, trigger_role_id: int):
        """Get the currently-enabled rule for a trigger role, if any -- used
        to prefill the configure modal with what's already set up."""
        query = """
        SELECT id, rule_name, trigger_role_id, roles_to_add, roles_to_remove, created_at, updated_at, enabled
        FROM app.role_rules
        WHERE guild_id = %s AND trigger_role_id = %s AND enabled = TRUE
        """
        result = self.execute_query(query, (guild_id, trigger_role_id))
        return self._row_to_role_rule(result[0]) if result else None

    @staticmethod
    def _row_to_role_rule(row):
        add_str = row[3] or ''
        remove_str = row[4] or ''
        add_ids = [int(rid) for rid in add_str.split(',') if rid] if add_str else []
        remove_ids = [int(rid) for rid in remove_str.split(',') if rid] if remove_str else []
        return {
            'id': row[0],
            'rule_name': row[1],
            'trigger_role_id': row[2],
            'roles_to_add': add_ids,
            'roles_to_remove': remove_ids,
            'created_at': row[5],
            'updated_at': row[6],
            'enabled': row[7] if len(row) > 7 else True,
        }

    # ========================================================================
    # CONDITIONAL ROLE ASSIGNMENTS
    # ========================================================================
    
    def add_conditional_role_config(self, guild_id: int, role_id: int, role_name: str = None, 
                                   blocking_role_ids: list[int] = None, deferral_role_ids: list[int] = None):
        """Add or update a conditional role configuration.
        
        Args:
            guild_id: Guild ID
            role_id: Role to configure
            role_name: Name of the role
            blocking_role_ids: Roles that prevent assignment
            deferral_role_ids: Roles that trigger deferred assignment (mark eligible but don't assign)
        """
        blocking_role_ids = blocking_role_ids or []
        deferral_role_ids = deferral_role_ids or []
        
        # Convert lists to comma-separated strings
        blocking_str = ','.join(str(rid) for rid in blocking_role_ids) if blocking_role_ids else ''
        deferral_str = ','.join(str(rid) for rid in deferral_role_ids) if deferral_role_ids else ''
        
        query = """
        INSERT INTO app.conditional_role_configs (guild_id, role_id, role_name, blocking_role_ids, deferral_role_ids, updated_at)
        VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
        ON CONFLICT (guild_id, role_id) 
        DO UPDATE SET 
            role_name = EXCLUDED.role_name,
            blocking_role_ids = EXCLUDED.blocking_role_ids,
            deferral_role_ids = EXCLUDED.deferral_role_ids,
            updated_at = CURRENT_TIMESTAMP
        """
        self.execute_query(query, (guild_id, role_id, role_name, blocking_str, deferral_str), fetch=False)
    
    def remove_conditional_role_config(self, guild_id: int, role_id: int):
        """Remove a conditional role configuration and all associated eligibility records."""
        # Delete eligibility records first
        self.execute_query("DELETE FROM app.conditional_role_eligibility WHERE guild_id = %s AND role_id = %s", 
                          (guild_id, role_id), fetch=False)
        # Delete config
        self.execute_query("DELETE FROM app.conditional_role_configs WHERE guild_id = %s AND role_id = %s", 
                          (guild_id, role_id), fetch=False)
    
    def get_conditional_role_config(self, guild_id: int, role_id: int):
        """Get a specific conditional role configuration."""
        query = """
        SELECT role_id, role_name, blocking_role_ids, deferral_role_ids, created_at, updated_at
        FROM app.conditional_role_configs
        WHERE guild_id = %s AND role_id = %s
        """
        result = self.execute_query(query, (guild_id, role_id))
        
        if result:
            row = result[0]
            # Parse comma-separated strings back to lists of ints
            blocking_str = row[2] or ''
            deferral_str = row[3] or ''
            
            blocking_ids = [int(rid) for rid in blocking_str.split(',') if rid] if blocking_str else []
            deferral_ids = [int(rid) for rid in deferral_str.split(',') if rid] if deferral_str else []
            
            return {
                'role_id': row[0],
                'role_name': row[1],
                'blocking_role_ids': blocking_ids,
                'deferral_role_ids': deferral_ids,
                'created_at': row[4],
                'updated_at': row[5]
            }
        return None
    
    def get_all_conditional_role_configs(self, guild_id: int):
        """Get all conditional role configurations for a guild."""
        query = """
        SELECT role_id, role_name, blocking_role_ids, deferral_role_ids, created_at, updated_at
        FROM app.conditional_role_configs
        WHERE guild_id = %s
        ORDER BY role_name
        """
        results = self.execute_query(query, (guild_id,))
        
        if results:
            configs = []
            for row in results:
                # Parse comma-separated strings back to lists of ints
                blocking_str = row[2] or ''
                deferral_str = row[3] or ''
                
                blocking_ids = [int(rid) for rid in blocking_str.split(',') if rid] if blocking_str else []
                deferral_ids = [int(rid) for rid in deferral_str.split(',') if rid] if deferral_str else []
                
                configs.append({
                    'role_id': row[0],
                    'role_name': row[1],
                    'blocking_role_ids': blocking_ids,
                    'deferral_role_ids': deferral_ids,
                    'created_at': row[4],
                    'updated_at': row[5]
                })
            return configs
        return []
    
    # Eligibility management
    def mark_conditional_role_eligible(self, guild_id: int, user_id: int, role_id: int, 
                                       marked_by_user_id: int = None, notes: str = None):
        """Mark a user as deferred for a conditional role (tracks them in eligibility table)."""
        query = """
        INSERT INTO app.conditional_role_eligibility (guild_id, user_id, role_id, marked_at, marked_by_user_id, notes)
        VALUES (%s, %s, %s, CURRENT_TIMESTAMP, %s, %s)
        ON CONFLICT (guild_id, user_id, role_id) 
        DO UPDATE SET 
            marked_at = CURRENT_TIMESTAMP,
            marked_by_user_id = EXCLUDED.marked_by_user_id,
            notes = EXCLUDED.notes
        """
        self.execute_query(query, (guild_id, user_id, role_id, marked_by_user_id, notes), fetch=False)
    
    def unmark_conditional_role_eligible(self, guild_id: int, user_id: int, role_id: int):
        """Remove conditional role eligibility for a user."""
        query = "DELETE FROM app.conditional_role_eligibility WHERE guild_id = %s AND user_id = %s AND role_id = %s"
        self.execute_query(query, (guild_id, user_id, role_id), fetch=False)
    
    def is_conditional_role_eligible(self, guild_id: int, user_id: int, role_id: int) -> bool:
        """Check if a user is tracked for deferred conditional role (presence in table = deferred)."""
        query = """
        SELECT 1 FROM app.conditional_role_eligibility 
        WHERE guild_id = %s AND user_id = %s AND role_id = %s
        """
        result = self.execute_query(query, (guild_id, user_id, role_id))
        return bool(result)
    
    def get_conditional_role_eligibility(self, guild_id: int, user_id: int, role_id: int):
        """Get eligibility details for a user and conditional role."""
        query = """
        SELECT marked_at, marked_by_user_id, notes
        FROM app.conditional_role_eligibility
        WHERE guild_id = %s AND user_id = %s AND role_id = %s
        """
        result = self.execute_query(query, (guild_id, user_id, role_id))
        if result:
            return {
                'marked_at': result[0][0],
                'marked_by_user_id': result[0][1],
                'notes': result[0][2]
            }
        return None
    
    def get_conditional_role_eligible_users(self, guild_id: int, role_id: int):
        """Get all users eligible for a specific conditional role (includes
        deferred users -- presence in this table means eligible/queued,
        the deferred-vs-ready distinction lives only in `notes`, see
        build_conditional_role_configs_embed)."""
        query = """
        SELECT user_id, marked_at, marked_by_user_id, notes
        FROM app.conditional_role_eligibility
        WHERE guild_id = %s AND role_id = %s
        ORDER BY marked_at DESC
        """
        results = self.execute_query(query, (guild_id, role_id))
        
        if results:
            return [
                {
                    'user_id': row[0],
                    'marked_at': row[1],
                    'marked_by_user_id': row[2],
                    'notes': row[3]
                }
                for row in results
            ]
        return []
    
    def get_user_conditional_role_eligibilities(self, guild_id: int, user_id: int):
        """Get all conditional roles a user is eligible for."""
        query = """
        SELECT role_id, marked_at, marked_by_user_id, notes
        FROM app.conditional_role_eligibility
        WHERE guild_id = %s AND user_id = %s
        ORDER BY marked_at DESC
        """
        results = self.execute_query(query, (guild_id, user_id))
        
        if results:
            return [
                {
                    'role_id': row[0],
                    'marked_at': row[1],
                    'marked_by_user_id': row[2],
                    'notes': row[3]
                }
                for row in results
            ]
        return []

    def _conditional_role_override_setting_name(self, role_id: int) -> str:
        """Build the user setting key for conditional-role override flags."""
        return f"conditional_role_override_{role_id}"

    def set_conditional_role_override(self, guild_id: int, user_id: int, role_id: int, enabled: bool):
        """Enable/disable conditional-role block/deferral override for a specific user/role."""
        setting_name = self._conditional_role_override_setting_name(role_id)
        self.set_user_setting(user_id, guild_id, setting_name, enabled)

    def has_conditional_role_override(self, guild_id: int, user_id: int, role_id: int) -> bool:
        """Return whether a user has an override for a configured conditional role."""
        setting_name = self._conditional_role_override_setting_name(role_id)
        return self.get_user_setting(user_id, guild_id, setting_name, default_value=False)

    def get_conditional_role_overrides(self, guild_id: int, role_id: int | None = None) -> list[dict]:
        """Get enabled conditional-role overrides for a guild.

        If role_id is provided, results are filtered to that role.
        """
        query = """
        SELECT entity_id, setting_name, updated_at
        FROM app.user_settings
        WHERE entity_type = 'user'
          AND guild_id = %s
          AND setting_name LIKE 'conditional_role_override_%'
          AND LOWER(setting_value) = 'true'
        ORDER BY updated_at DESC
        """
        rows = self.execute_query(query, (guild_id,))

        prefix = "conditional_role_override_"
        overrides = []
        for row in rows:
            user_id = row[0]
            setting_name = row[1] or ""
            updated_at = row[2]

            if not setting_name.startswith(prefix):
                continue

            role_part = setting_name[len(prefix):]
            if not role_part.isdigit():
                continue

            parsed_role_id = int(role_part)
            if role_id is not None and parsed_role_id != role_id:
                continue

            overrides.append(
                {
                    'user_id': user_id,
                    'role_id': parsed_role_id,
                    'updated_at': updated_at,
                }
            )

        return overrides

    # ========================================================================
    # PER-USER ROLE DENIES
    # ========================================================================

    def add_role_deny(
        self,
        guild_id: int,
        user_id: int,
        role_id: int,
        created_by_user_id: int | None = None,
        notes: str | None = None,
        log_channel_id: int | None = None,
    ):
        """Deny a specific role for a specific user in a guild."""
        query = """
        INSERT INTO app.role_denies (guild_id, user_id, role_id, created_by_user_id, notes, log_channel_id, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT (guild_id, user_id, role_id)
        DO UPDATE SET
            created_by_user_id = EXCLUDED.created_by_user_id,
            notes = EXCLUDED.notes,
            log_channel_id = COALESCE(EXCLUDED.log_channel_id, app.role_denies.log_channel_id),
            updated_at = CURRENT_TIMESTAMP
        """
        self.execute_query(
            query,
            (guild_id, user_id, role_id, created_by_user_id, notes, log_channel_id),
            fetch=False,
        )

    def remove_role_deny(self, guild_id: int, user_id: int, role_id: int):
        """Remove a role deny for a user."""
        query = """
        DELETE FROM app.role_denies
        WHERE guild_id = %s AND user_id = %s AND role_id = %s
        """
        self.execute_query(query, (guild_id, user_id, role_id), fetch=False)

    def is_role_denied(self, guild_id: int, user_id: int, role_id: int) -> bool:
        """Check whether a role is denied for a user."""
        query = """
        SELECT 1
        FROM app.role_denies
        WHERE guild_id = %s AND user_id = %s AND role_id = %s
        """
        result = self.execute_query(query, (guild_id, user_id, role_id))
        return bool(result)

    def get_denied_role_ids_for_user(self, guild_id: int, user_id: int) -> list[int]:
        """Get all role IDs denied for a user in a guild."""
        query = """
        SELECT role_id
        FROM app.role_denies
        WHERE guild_id = %s AND user_id = %s
        """
        rows = self.execute_query(query, (guild_id, user_id))
        return [int(row[0]) for row in rows] if rows else []

    def get_role_deny_entry(self, guild_id: int, user_id: int, role_id: int) -> dict | None:
        """Get a single role deny entry including channel logging target."""
        query = """
        SELECT user_id, role_id, created_by_user_id, notes, log_channel_id, created_at, updated_at
        FROM app.role_denies
        WHERE guild_id = %s AND user_id = %s AND role_id = %s
        LIMIT 1
        """
        rows = self.execute_query(query, (guild_id, user_id, role_id))
        if not rows:
            return None

        row = rows[0]
        return {
            'user_id': int(row[0]),
            'role_id': int(row[1]),
            'created_by_user_id': int(row[2]) if row[2] is not None else None,
            'notes': row[3],
            'log_channel_id': int(row[4]) if row[4] is not None else None,
            'created_at': row[5],
            'updated_at': row[6],
        }

    def set_role_deny_log_channel(self, guild_id: int, user_id: int, role_id: int, log_channel_id: int | None):
        """Set or clear the log channel for a specific role deny entry."""
        query = """
        UPDATE app.role_denies
        SET log_channel_id = %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE guild_id = %s AND user_id = %s AND role_id = %s
        """
        self.execute_query(query, (log_channel_id, guild_id, user_id, role_id), fetch=False)

    def get_role_denies(self, guild_id: int, user_id: int | None = None, role_id: int | None = None) -> list[dict]:
        """List role deny entries for a guild with optional user/role filters."""
        query = """
        SELECT user_id, role_id, created_by_user_id, notes, log_channel_id, created_at, updated_at
        FROM app.role_denies
        WHERE guild_id = %s
        """
        params: list = [guild_id]

        if user_id is not None:
            query += " AND user_id = %s"
            params.append(user_id)
        if role_id is not None:
            query += " AND role_id = %s"
            params.append(role_id)

        query += " ORDER BY updated_at DESC"
        rows = self.execute_query(query, tuple(params))

        if not rows:
            return []

        return [
            {
                'user_id': int(row[0]),
                'role_id': int(row[1]),
                'created_by_user_id': int(row[2]) if row[2] is not None else None,
                'notes': row[3],
                'log_channel_id': int(row[4]) if row[4] is not None else None,
                'created_at': row[5],
                'updated_at': row[6],
            }
            for row in rows
        ]

    def _next_role_deny_attempt_id(self) -> int:
        """Get the next ID for role deny attempt logs."""
        return self.execute_query("SELECT COALESCE(MAX(id), 0) + 1 FROM app.role_deny_attempt_logs")[0][0]

    def log_role_deny_attempt(
        self,
        guild_id: int,
        user_id: int,
        role_id: int,
        source: str,
        actor_user_id: int | None = None,
        notes: str | None = None,
    ):
        """Persist a denied role assignment attempt."""
        next_id = self._next_role_deny_attempt_id()
        query = """
        INSERT INTO app.role_deny_attempt_logs
        (id, guild_id, user_id, role_id, source, actor_user_id, notes, attempted_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
        """
        self.execute_query(
            query,
            (next_id, guild_id, user_id, role_id, source, actor_user_id, notes),
            fetch=False,
        )
    
    def set_rules_agreement_messages(self, guild_id: int, message_data: list):
        """
        Store rules agreement message tracking for a guild
        message_data should be a list of dicts with channel_id, message_id, jump_url
        """
        query = """
        INSERT INTO app.rules_agreement (guild_id, message_data, updated_at)
        VALUES (%s, %s, CURRENT_TIMESTAMP)
        ON CONFLICT (guild_id)
        DO UPDATE SET
            message_data = EXCLUDED.message_data,
            updated_at = CURRENT_TIMESTAMP
        """
        
        import json
        self.execute_query(query, (guild_id, json.dumps(message_data)), fetch=False)
    
    def get_rules_agreement_messages(self, guild_id: int) -> list:
        """Get the rules agreement messages for a guild"""
        query = """
        SELECT message_data
        FROM app.rules_agreement
        WHERE guild_id = %s
        """
        
        results = self.execute_query(query, (guild_id,))
        
        if results and results[0][0]:
            import json
            return json.loads(results[0][0]) if isinstance(results[0][0], str) else results[0][0]
        
        return []
    
    def clear_rules_agreement_messages(self, guild_id: int):
        """Clear rules agreement tracking for a guild"""
        query = """
        DELETE FROM app.rules_agreement
        WHERE guild_id = %s
        """

        self.execute_query(query, (guild_id,), fetch=False)

    def record_rules_agreement(self, guild_id: int, user_id: int, message_id: int):
        """Persist that a user reacted to a tracked rules message, independent
        of the live reaction -- rules_reaction_cleanup_on_verify_enabled removes
        the actual reaction once someone is verified, so /verify check needs
        this to keep showing them as agreed afterward. Re-reacting (e.g. after
        a rejoin) clears any prior left_at, since that's a fresh agreement."""
        query = """
        INSERT INTO app.rules_agreement_log (guild_id, user_id, message_id, reacted_at, left_at)
        VALUES (%s, %s, %s, CURRENT_TIMESTAMP, NULL)
        ON CONFLICT (guild_id, user_id, message_id) DO UPDATE SET
            reacted_at = CURRENT_TIMESTAMP,
            left_at = NULL
        """
        self.execute_query(query, (guild_id, user_id, message_id), fetch=False)

    def mark_rules_agreement_left(self, guild_id: int, user_id: int):
        """Flags a departed user's persisted rules-agreement rows as left.
        Their prior agreement stays visible for history, but won't count
        toward current status unless they re-react after rejoining."""
        query = """
        UPDATE app.rules_agreement_log
        SET left_at = CURRENT_TIMESTAMP
        WHERE guild_id = %s AND user_id = %s AND left_at IS NULL
        """
        self.execute_query(query, (guild_id, user_id), fetch=False)

    def get_rules_agreement_log_for_user(self, guild_id: int, user_id: int) -> dict:
        """Maps message_id -> left_at for a user's persisted agreement rows.
        left_at is None while the agreement is still active (counts as
        agreed), or a timestamp if they left the server after agreeing and
        haven't re-reacted since (doesn't count as agreed)."""
        query = """
        SELECT message_id, left_at
        FROM app.rules_agreement_log
        WHERE guild_id = %s AND user_id = %s
        """
        results = self.execute_query(query, (guild_id, user_id))
        return {row[0]: row[1] for row in results or []}

    def set_member_departure_roles(self, guild_id: int, user_id: int, roles: list):
        """Replaces a member's departure-role snapshot with their current
        roles at the moment they leave -- always reflects the most recent
        departure, not a running history across every departure."""
        self.execute_query(
            "DELETE FROM app.member_departure_roles WHERE guild_id = %s AND user_id = %s",
            (guild_id, user_id), fetch=False,
        )
        if not roles:
            return
        query = """
        INSERT INTO app.member_departure_roles (guild_id, user_id, role_id, role_name, left_at)
        VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP)
        """
        self.execute_many(query, [(guild_id, user_id, role_id, role_name) for role_id, role_name in roles])

    def get_member_departure_roles(self, guild_id: int, user_id: int) -> list:
        """Roles a member held the last time they left this server -- lets
        staff check this without digging through tickets, and is the
        source of truth for sticky-role reassignment on verification."""
        query = """
        SELECT role_id, role_name, left_at
        FROM app.member_departure_roles
        WHERE guild_id = %s AND user_id = %s
        ORDER BY role_name
        """
        results = self.execute_query(query, (guild_id, user_id))
        return [{'role_id': row[0], 'role_name': row[1], 'left_at': row[2]} for row in results or []]

    def clear_member_departure_role(self, guild_id: int, user_id: int, role_id: int):
        """Removes one role from a member's departure snapshot once it's
        been reassigned on verification, so it isn't reassigned again from
        the same stale snapshot if they're re-verified later."""
        self.execute_query(
            "DELETE FROM app.member_departure_roles WHERE guild_id = %s AND user_id = %s AND role_id = %s",
            (guild_id, user_id, role_id), fetch=False,
        )

    def add_verify_sticky_role(self, guild_id: int, role_id: int):
        """Marks a role as "reassign on verification if the member held it
        when they last left" -- the allow-list checked by sticky-role
        reassignment, so nothing gets restored unless an admin opted it in."""
        query = """
        INSERT INTO app.verify_sticky_roles (guild_id, role_id)
        VALUES (%s, %s)
        ON CONFLICT (guild_id, role_id) DO NOTHING
        """
        self.execute_query(query, (guild_id, role_id), fetch=False)

    def remove_verify_sticky_role(self, guild_id: int, role_id: int):
        self.execute_query(
            "DELETE FROM app.verify_sticky_roles WHERE guild_id = %s AND role_id = %s",
            (guild_id, role_id), fetch=False,
        )

    def get_verify_sticky_roles(self, guild_id: int) -> list:
        """Role ids configured to be reassigned on verification."""
        results = self.execute_query(
            "SELECT role_id FROM app.verify_sticky_roles WHERE guild_id = %s",
            (guild_id,),
        )
        return [row[0] for row in results or []]

# Global database instance
db = Database()

if __name__ == "__main__":
    # Test database connection
    print("Testing database connection...")
    try:
        db.init_pool()
        result = db.execute_query("SELECT version(), current_database(), current_user")
        print(f"✅ Connected to database successfully!")
        print(f"   Database version: {result[0][0]}")
        print(f"   Current database: {result[0][1]}")
        print(f"   Current user: {result[0][2]}")
        
        db.close_pool()
    except Exception as e:
        print(f"❌ Connection failed: {e}")
