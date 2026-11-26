# db_session.py
import sqlite3
import json
import os
import time
import uuid
import logging
from typing import Dict, Any, List, Optional

logger = logging.getLogger(__name__)

class SQLiteSessionManager:
    """
    High-performance SQLite database manager for chat sessions and messages.
    Replaces heavy JSON file serialization with indexed, O(1) appends, WAL mode,
    and automatic legacy JSON session migration.
    """
    def __init__(self, db_path: str = "chat_sessions/chat_sessions.db"):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        # Enable Write-Ahead Logging (WAL) for concurrency & speed
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self):
        with self._get_connection() as conn:
            # Sessions Table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    instance_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    caller TEXT DEFAULT 'User',
                    status TEXT DEFAULT 'active',
                    project_root TEXT DEFAULT '',
                    persona_name TEXT DEFAULT '',
                    api_client_class_name TEXT,
                    api_key_used TEXT,
                    selected_model TEXT,
                    available_models_list TEXT, -- JSON Array
                    system_prompt TEXT,
                    generation_params TEXT,     -- JSON Object
                    tools_definitions TEXT,    -- JSON Object
                    created_at REAL,
                    last_used REAL
                );
            """)

            # Safe schema migration for existing databases
            existing_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(sessions);").fetchall()
            }
            if "status" not in existing_cols:
                conn.execute("ALTER TABLE sessions ADD COLUMN status TEXT DEFAULT 'active';")
            if "project_root" not in existing_cols:
                conn.execute("ALTER TABLE sessions ADD COLUMN project_root TEXT DEFAULT '';")
            if "persona_name" not in existing_cols:
                conn.execute("ALTER TABLE sessions ADD COLUMN persona_name TEXT DEFAULT '';")

            # Messages Table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    instance_id TEXT NOT NULL,
                    parent_id TEXT,
                    step_index INTEGER,
                    role TEXT NOT NULL,
                    content TEXT,
                    thoughts TEXT,
                    thought_signature TEXT,
                    tool_calls TEXT,           -- JSON Array
                    tool_call_id TEXT,
                    name TEXT,
                    files TEXT,                -- JSON Array
                    timestamp TEXT,
                    FOREIGN KEY (instance_id) REFERENCES sessions(instance_id) ON DELETE CASCADE
                );
            """)

            msg_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(messages);").fetchall()
            }
            if "thought_signature" not in msg_cols:
                conn.execute("ALTER TABLE messages ADD COLUMN thought_signature TEXT;")

            # Indexes for ultra-fast query & sliding window context retrieval
            conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(instance_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_step ON messages(instance_id, step_index);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_last_used ON sessions(last_used DESC);")
            conn.commit()

    def save_session_meta(self, instance) -> bool:
        """Saves or updates session metadata in SQLite."""
        try:
            with self._get_connection() as conn:
                conn.execute("""
                    INSERT INTO sessions (
                        instance_id, name, caller, status, project_root, persona_name,
                        api_client_class_name, api_key_used,
                        selected_model, available_models_list, system_prompt,
                        generation_params, tools_definitions, created_at, last_used
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(instance_id) DO UPDATE SET
                        name=excluded.name,
                        status=excluded.status,
                        project_root=excluded.project_root,
                        persona_name=excluded.persona_name,
                        api_client_class_name=excluded.api_client_class_name,
                        api_key_used=excluded.api_key_used,
                        selected_model=excluded.selected_model,
                        available_models_list=excluded.available_models_list,
                        system_prompt=excluded.system_prompt,
                        generation_params=excluded.generation_params,
                        tools_definitions=excluded.tools_definitions,
                        last_used=excluded.last_used;
                """, (
                    instance.instance_id,
                    instance.name,
                    getattr(instance, 'caller', 'User'),
                    getattr(instance, 'status', 'active') or 'active',
                    getattr(instance, 'project_root', '') or '',
                    getattr(instance, 'persona_name', '') or '',
                    instance.api_client_class_name,
                    getattr(instance, 'api_key_used', None),
                    instance.selected_model,
                    json.dumps(instance.available_models_list),
                    instance.system_prompt,
                    json.dumps(instance.generation_params),
                    json.dumps(instance.tools_definitions),
                    instance.created_at,
                    instance.last_used
                ))
                conn.commit()
            return True
        except Exception as e:
            logger.error(f"Failed to save session metadata for {instance.instance_id}: {e}", exc_info=True)
            return False

    def save_messages(self, instance_id: str, chat_history: List[Dict[str, Any]]) -> bool:
        """
        Replaces/Upserts all messages for a session cleanly in SQLite.
        """
        try:
            with self._get_connection() as conn:
                # Delete existing messages for clean incremental sync
                conn.execute("DELETE FROM messages WHERE instance_id = ?;", (instance_id,))

                message_rows = []
                for idx, msg in enumerate(chat_history):
                    msg_id = msg.get("id") or f"{instance_id}_msg_{idx}_{str(uuid.uuid4())[:8]}"
                    parent_id = msg.get("parent_id")
                    role = msg.get("role", "user")
                    content = msg.get("content", "")
                    thoughts = msg.get("thoughts")
                    thought_signature = msg.get("thought_signature")
                    tool_calls = json.dumps(msg.get("tool_calls")) if msg.get("tool_calls") else None
                    tool_call_id = msg.get("tool_call_id")
                    name = msg.get("name")
                    files = json.dumps(msg.get("files")) if msg.get("files") else None
                    timestamp = msg.get("timestamp") or time.strftime("%Y-%m-%dT%H:%M:%S")

                    message_rows.append((
                        msg_id, instance_id, parent_id, idx, role, content,
                        thoughts, thought_signature, tool_calls, tool_call_id, name, files, timestamp
                    ))

                conn.executemany("""
                    INSERT INTO messages (
                        id, instance_id, parent_id, step_index, role, content,
                        thoughts, thought_signature, tool_calls, tool_call_id, name, files, timestamp
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """, message_rows)
                conn.commit()
            return True
        except Exception as e:
            logger.error(f"Failed to save messages for session {instance_id}: {e}", exc_info=True)
            return False

    def load_session_state(self, instance_id: str) -> Optional[Dict[str, Any]]:
        """Loads complete session state from SQLite database."""
        try:
            with self._get_connection() as conn:
                session_row = conn.execute("SELECT * FROM sessions WHERE instance_id = ?;", (instance_id,)).fetchone()
                if not session_row:
                    return None

                msg_rows = conn.execute(
                    "SELECT * FROM messages WHERE instance_id = ? ORDER BY step_index ASC;", (instance_id,)
                ).fetchall()

                chat_history = []
                for row in msg_rows:
                    msg = {
                        "id": row["id"],
                        "role": row["role"],
                        "content": row["content"] or "",
                        "timestamp": row["timestamp"]
                    }
                    if row["parent_id"]:
                        msg["parent_id"] = row["parent_id"]
                    if row["thoughts"]:
                        msg["thoughts"] = row["thoughts"]
                    if "thought_signature" in row.keys() and row["thought_signature"]:
                        msg["thought_signature"] = row["thought_signature"]
                    if row["tool_calls"]:
                        try:
                            msg["tool_calls"] = json.loads(row["tool_calls"])
                        except Exception:
                            pass
                    if row["tool_call_id"]:
                        msg["tool_call_id"] = row["tool_call_id"]
                    if row["name"]:
                        msg["name"] = row["name"]
                    if row["files"]:
                        try:
                            msg["files"] = json.loads(row["files"])
                        except Exception:
                            pass
                    chat_history.append(msg)

                row_keys = session_row.keys()
                return {
                    "instance_id": session_row["instance_id"],
                    "name": session_row["name"],
                    "caller": session_row["caller"],
                    "status": session_row["status"] if "status" in row_keys and session_row["status"] else "active",
                    "project_root": session_row["project_root"] if "project_root" in row_keys and session_row["project_root"] else "",
                    "persona_name": session_row["persona_name"] if "persona_name" in row_keys and session_row["persona_name"] else "",
                    "api_client_class_name": session_row["api_client_class_name"],
                    "api_key_used": session_row["api_key_used"],
                    "selected_model": session_row["selected_model"],
                    "available_models_list": json.loads(session_row["available_models_list"] or "[]"),
                    "system_prompt": session_row["system_prompt"] or "",
                    "generation_params": json.loads(session_row["generation_params"] or "{}"),
                    "tools_definitions": json.loads(session_row["tools_definitions"] or "{}"),
                    "created_at": session_row["created_at"],
                    "last_used": session_row["last_used"],
                    "chat_history": chat_history
                }
        except Exception as e:
            logger.error(f"Error loading session state {instance_id} from SQLite: {e}", exc_info=True)
            return None

    def list_all_session_ids(self) -> List[str]:
        """Returns session IDs sorted by last_used descending."""
        try:
            with self._get_connection() as conn:
                rows = conn.execute("SELECT instance_id FROM sessions ORDER BY last_used DESC;").fetchall()
                return [r["instance_id"] for r in rows]
        except Exception as e:
            logger.error(f"Error listing session IDs: {e}", exc_info=True)
            return []

    def delete_session(self, instance_id: str) -> bool:
        """Deletes a session and all its messages from SQLite."""
        try:
            with self._get_connection() as conn:
                conn.execute("DELETE FROM sessions WHERE instance_id = ?;", (instance_id,))
                conn.commit()
            return True
        except Exception as e:
            logger.error(f"Error deleting session {instance_id} from SQLite: {e}", exc_info=True)
            return False

    def migrate_legacy_json_files(self, save_dir: str = "chat_sessions") -> int:
        """
        Scans save_dir for legacy .json session files, imports them into SQLite,
        and renames them to .json.migrated.
        """
        if not os.path.exists(save_dir):
            return 0

        migrated_count = 0
        for filename in os.listdir(save_dir):
            if filename.endswith(".json") and not filename.endswith(".json.migrated"):
                filepath = os.path.join(save_dir, filename)
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        state = json.load(f)

                    inst_id = state.get("instance_id") or filename[:-5]
                    with self._get_connection() as conn:
                        conn.execute("""
                            INSERT INTO sessions (
                                instance_id, name, caller, api_client_class_name, api_key_used,
                                selected_model, available_models_list, system_prompt,
                                generation_params, tools_definitions, created_at, last_used
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(instance_id) DO UPDATE SET
                                name=excluded.name,
                                last_used=excluded.last_used;
                        """, (
                            inst_id,
                            state.get("name", f"Chat-{inst_id[:4]}"),
                            state.get("caller", "User"),
                            state.get("api_client_class_name"),
                            state.get("api_key_used"),
                            state.get("selected_model", ""),
                            json.dumps(state.get("available_models_list", [])),
                            state.get("system_prompt", ""),
                            json.dumps(state.get("generation_params", {})),
                            json.dumps(state.get("tools_definitions", {})),
                            state.get("created_at", time.time()),
                            state.get("last_used", time.time())
                        ))

                        # Import history messages
                        history = state.get("chat_history", [])
                        message_rows = []
                        for idx, msg in enumerate(history):
                            msg_id = msg.get("id") or f"{inst_id}_msg_{idx}_{str(uuid.uuid4())[:8]}"
                            message_rows.append((
                                msg_id, inst_id, msg.get("parent_id"), idx, msg.get("role", "user"),
                                msg.get("content", ""), msg.get("thoughts"),
                                json.dumps(msg.get("tool_calls")) if msg.get("tool_calls") else None,
                                msg.get("tool_call_id"), msg.get("name"),
                                json.dumps(msg.get("files")) if msg.get("files") else None,
                                msg.get("timestamp") or time.strftime("%Y-%m-%dT%H:%M:%S")
                            ))

                        if message_rows:
                            conn.executemany("""
                                INSERT OR REPLACE INTO messages (
                                    id, instance_id, parent_id, step_index, role, content,
                                    thoughts, tool_calls, tool_call_id, name, files, timestamp
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """, message_rows)
                        conn.commit()

                    # Rename file to mark as migrated
                    os.rename(filepath, f"{filepath}.migrated")
                    migrated_count += 1
                    logger.info(f"Successfully migrated legacy session {filename} to SQLite.")
                except Exception as e:
                    logger.error(f"Failed migrating legacy file {filename}: {e}")

        return migrated_count

# Global SQLite Session Database Singleton
db_session_manager = SQLiteSessionManager()
