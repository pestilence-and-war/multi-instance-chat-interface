# my_tools/codebase_manager.py
#
# Single source of truth for all project_context.db SQLite interactions.
# Supports separate read-only and read-write connections and automatically
# resets connections if CODEBASE_DB_PATH changes at runtime.

import logging
import os
import sqlite3

logger = logging.getLogger(__name__)


class _CodebaseManager:
    _instance = None
    _db_filename = "project_context.db"

    _read_conn = None
    _read_db_path = None
    _write_conn = None
    _write_db_path = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super(_CodebaseManager, cls).__new__(cls)
        return cls._instance

    @classmethod
    def reset_connections(cls):
        """
        Forces a reset of the database connections.
        Useful when the database path (project root) changes during runtime.
        """
        if cls._read_conn:
            try:
                cls._read_conn.close()
            except Exception:
                pass
            cls._read_conn = None
            cls._read_db_path = None

        if cls._write_conn:
            try:
                cls._write_conn.close()
            except Exception:
                pass
            cls._write_conn = None
            cls._write_db_path = None

        logger.debug(
            "CodebaseManager: Database connections reset. CODEBASE_DB_PATH='%s'",
            os.environ.get("CODEBASE_DB_PATH"),
        )

    def _get_db_path(self) -> str:
        """(Internal) Helper to consistently construct the database path."""
        workspace_dir = os.environ.get("CODEBASE_DB_PATH", ".")
        return os.path.abspath(os.path.join(workspace_dir, self.__class__._db_filename))

    def db_exists(self) -> bool:
        """Returns True if project_context.db exists for the active workspace."""
        return os.path.isfile(self._get_db_path())

    def _get_read_connection(self):
        """(Internal) Gets a safe, read-only database connection for SELECT queries."""
        db_path = self._get_db_path()
        if self.__class__._read_conn and self.__class__._read_db_path == db_path:
            return self.__class__._read_conn

        if self.__class__._read_conn and self.__class__._read_db_path != db_path:
            try:
                self.__class__._read_conn.close()
            except Exception:
                pass
            self.__class__._read_conn = None
            self.__class__._read_db_path = None

        if not os.path.exists(db_path):
            logger.debug("Read-DB not found at '%s'", db_path)
            return None

        try:
            db_uri = f"file:{db_path}?mode=ro"
            connection = sqlite3.connect(db_uri, uri=True, check_same_thread=False)
            connection.row_factory = sqlite3.Row
            self.__class__._read_conn = connection
            self.__class__._read_db_path = db_path
            return self.__class__._read_conn
        except sqlite3.Error as e:
            logger.warning("Could not connect to Read-DB '%s': %s", db_path, e)
            return None

    def _get_write_connection(self):
        """(Internal) Gets a read-write database connection for INSERT/UPDATE/DELETE."""
        db_path = self._get_db_path()
        if self.__class__._write_conn and self.__class__._write_db_path == db_path:
            return self.__class__._write_conn

        if self.__class__._write_conn and self.__class__._write_db_path != db_path:
            try:
                self.__class__._write_conn.close()
            except Exception:
                pass
            self.__class__._write_conn = None
            self.__class__._write_db_path = None

        if not os.path.exists(db_path):
            logger.debug("Write-DB not found at '%s'", db_path)
            return None

        try:
            connection = sqlite3.connect(db_path, check_same_thread=False)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            self.__class__._write_conn = connection
            self.__class__._write_db_path = db_path
            return self.__class__._write_conn
        except sqlite3.Error as e:
            logger.warning("Could not connect to Write-DB '%s': %s", db_path, e)
            return None

    def _execute_read_query(self, query: str, params: tuple = ()):
        """(Internal) For SELECT queries. Uses a read-only connection."""
        connection = self._get_read_connection()
        if not connection:
            return None
        try:
            cursor = connection.cursor()
            cursor.execute(query, params)
            return cursor
        except sqlite3.Error as e:
            logger.warning("Read query error: %s", e)
            if self.__class__._read_conn:
                try:
                    self.__class__._read_conn.close()
                except Exception:
                    pass
            self.__class__._read_conn = None
            self.__class__._read_db_path = None
            return None

    def _execute_write_query(self, query: str, params: tuple = ()):
        """(Internal) For INSERT, UPDATE, DELETE. Uses a read-write connection."""
        connection = self._get_write_connection()
        if not connection:
            return None
        try:
            cursor = connection.cursor()
            cursor.execute(query, params)
            connection.commit()
            return cursor
        except sqlite3.Error as e:
            logger.warning("Write query error: %s", e)
            if self.__class__._write_conn:
                try:
                    self.__class__._write_conn.close()
                except Exception:
                    pass
            self.__class__._write_conn = None
            self.__class__._write_db_path = None
            return None
