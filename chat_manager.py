# chat_manager.py
from chat_instance import ChatInstance
import os
import json
import time
import collections
import logging
import api_clients
from db_session import db_session_manager

logger = logging.getLogger(__name__)

# --- Registry ---
API_CLIENT_CLASSES = {
    "OpenRouter": api_clients.openrouter_client.OpenRouterClient,
    "Google": api_clients.google_client.GoogleClient,
    "Ollama": api_clients.ollama_client.OllamaClient,
}
DEFAULT_PROVIDER = "Google"

# Global Local GPU Resource Scheduler for Ollama / Local VRAM models
# Ensures local LLM turns execute sequentially or swap KV cache cleanly
import threading
local_gpu_lock = threading.Lock()


class ChatManager:
    def __init__(self, save_dir="chat_sessions"):
        self.instances = {} # {instance_id: ChatInstance}
        self.save_dir = save_dir
        self.telemetry_lock = threading.Lock()
        self.telemetry_sequence_id = 0
        self.telemetry_buffer = collections.deque(maxlen=2000)
        self.agent_states = {} # {agent_name: dict}
        if not os.path.exists(save_dir):
            os.makedirs(save_dir)

    def _get_or_create_agent_state(self, agent_name):
        if agent_name not in self.agent_states:
            self.agent_states[agent_name] = {
                "name": agent_name,
                "status": "idle",
                "current_activity": "Idle",
                "current_thought": "",
                "current_output": "",
                "current_tool": None,
                "recent_actions": [],
                "stats": {"tools_executed": 0, "turns_completed": 0},
                "last_active": time.strftime("%H:%M:%S")
            }
        return self.agent_states[agent_name]

    def broadcast_telemetry(self, agent_name, event_type, content):
        """Adds a telemetry event to the global buffer and updates per-agent live state."""
        with self.telemetry_lock:
            self.telemetry_sequence_id += 1
            timestamp = time.strftime("%H:%M:%S")
            event = {
                "id": self.telemetry_sequence_id,
                "agent": agent_name,
                "type": event_type,
                "content": content,
                "timestamp": timestamp
            }
            self.telemetry_buffer.append(event)
            
            # Update agent structured state
            state = self._get_or_create_agent_state(agent_name)
            state["last_active"] = timestamp
            
            if event_type == "turn_start":
                state["status"] = "working"
                state["current_activity"] = "Started generation turn"
                state["current_thought"] = ""
                state["current_output"] = ""
                state["current_tool"] = None
            elif event_type == "status":
                content_str = str(content)
                state["current_activity"] = content_str
                if "Executing" in content_str:
                    state["status"] = "tool_execution"
                elif "Delegating" in content_str:
                    state["status"] = "delegating"
                else:
                    state["status"] = "working"
            elif event_type == "thinking":
                state["status"] = "thinking"
                state["current_thought"] = (state.get("current_thought") or "") + str(content)
                state["current_activity"] = "🧠 Reasoning..."
            elif event_type == "chunk":
                state["status"] = "streaming"
                state["current_output"] = (state.get("current_output") or "") + str(content)
                state["current_activity"] = "💬 Generating response..."
            elif event_type == "tool_start":
                state["status"] = "tool_execution"
                state["current_tool"] = content
                tool_name = content.get("name") if isinstance(content, dict) else str(content)
                state["current_activity"] = f"⚙️ Running tool: {tool_name}"
            elif event_type == "tool_result":
                state["status"] = "tool_execution"
                state["stats"]["tools_executed"] += 1
                tool_name = content.get("name") if isinstance(content, dict) else "tool"
                state["recent_actions"].append({
                    "type": "tool",
                    "name": tool_name,
                    "preview": content.get("result_preview", "") if isinstance(content, dict) else str(content)[:80],
                    "time": timestamp
                })
                if len(state["recent_actions"]) > 20:
                    state["recent_actions"].pop(0)
                state["current_activity"] = f"⚙️ Completed: {tool_name}"
            elif event_type in ("finish", "stopped"):
                state["status"] = "idle"
                state["stats"]["turns_completed"] += 1
                state["current_activity"] = "Turn complete (Idle)"
                state["current_tool"] = None
            elif event_type == "error":
                state["status"] = "error"
                state["current_activity"] = f"❌ Error: {str(content)[:80]}"
                state["recent_actions"].append({
                    "type": "error",
                    "message": str(content)[:100],
                    "time": timestamp
                })
                if len(state["recent_actions"]) > 20:
                    state["recent_actions"].pop(0)

    def get_telemetry_snapshot(self, since_id=0):
        """Returns events with id > since_id along with live agent states and active instances."""
        with self.telemetry_lock:
            max_id = self.telemetry_sequence_id
            events = [e for e in self.telemetry_buffer if e["id"] > since_id]
            
            active_instances = []
            for inst in self.get_all_instances_sorted():
                active_instances.append({
                    "instance_id": inst.instance_id,
                    "name": inst.name,
                    "selected_model": inst.selected_model,
                    "is_generating": inst.is_generating,
                    "provider": inst.api_client_class_name,
                    "caller": getattr(inst, 'caller', 'User'),
                    "last_used": getattr(inst, 'last_used', 0.0)
                })

            # Deep-copy agent states
            states = {k: dict(v) for k, v in self.agent_states.items()}

            return {
                "events": events,
                "since_id": max_id,
                "agent_states": states,
                "active_instances": active_instances
            }

    def create_instance(self, provider_name=None, api_key=None, caller="User", name=None, project_root=None, persona_name=""):
        provider_name = provider_name or DEFAULT_PROVIDER
        client_class = API_CLIENT_CLASSES.get(provider_name)

        if not client_class:
             logger.error(f"Provider '{provider_name}' not found.")
             return None

        if not api_key:
             env_var_name = f"{provider_name.upper().replace('CLIENT','').replace('.','_')}_API_KEY"
             api_key = os.getenv(env_var_name)

        instance = ChatInstance(
            api_client_class=client_class,
            api_key=api_key,
            caller=caller,
            name=name,
            project_root=project_root,
            persona_name=persona_name
        )
        self.instances[instance.instance_id] = instance
        self.save_instance_state(instance.instance_id)
        logger.info(f"Created instance: {instance.instance_id} ({provider_name})")
        return instance

    def get_instance(self, instance_id) -> ChatInstance | None:
        if isinstance(instance_id, ChatInstance):
            return instance_id
        return self.instances.get(instance_id)

    def _is_ephemeral_subagent(self, inst: ChatInstance) -> bool:
        caller = getattr(inst, "caller", "User") or "User"
        return caller.startswith("Delegated_by_") or caller.startswith("Sub_")

    def get_all_instances_sorted(self, include_archived: bool = False) -> list[ChatInstance]:
        """
        Returns user-facing chat instances sorted by pinned first, then last_used descending.
        By default excludes archived instances unless include_archived=True.
        """
        if not self.instances:
            return []

        filtered = []
        for inst in self.instances.values():
            if self._is_ephemeral_subagent(inst):
                continue
            status = getattr(inst, "status", "active") or "active"
            if not include_archived and status == "archived":
                continue
            filtered.append(inst)

        return sorted(
            filtered,
            key=lambda inst: (
                1 if getattr(inst, "status", "active") == "pinned" else 0,
                getattr(inst, "last_used", 0.0)
            ),
            reverse=True
        )

    def get_grouped_instances(self, project_root: str | None = None, search_query: str = "") -> dict[str, list[ChatInstance]]:
        """
        Returns instances grouped into {'pinned': [...], 'active': [...], 'archived': [...]}
        with optional project_root and search_query filtering.
        """
        pinned = []
        active = []
        archived = []

        norm_filter_root = project_root.replace("\\", "/").rstrip("/").lower() if project_root else None
        q = (search_query or "").strip().lower()

        all_sorted = sorted(
            [i for i in self.instances.values() if not self._is_ephemeral_subagent(i)],
            key=lambda inst: getattr(inst, "last_used", 0.0),
            reverse=True
        )

        for inst in all_sorted:
            if norm_filter_root:
                inst_root = (getattr(inst, "project_root", "") or "").replace("\\", "/").rstrip("/").lower()
                # Include conversations matching the project root (or unassigned legacy ones if matching current)
                if inst_root and inst_root != norm_filter_root:
                    continue

            if q:
                haystack = f"{inst.name} {getattr(inst, 'persona_name', '')} {inst.selected_model} {inst.project_basename}".lower()
                if q not in haystack:
                    # Also check message content preview
                    matched_msg = any(q in (m.get("content") or "").lower() for m in inst.chat_history[-10:])
                    if not matched_msg:
                        continue

            status = getattr(inst, "status", "active") or "active"
            if status == "pinned":
                pinned.append(inst)
            elif status == "archived":
                archived.append(inst)
            else:
                active.append(inst)

        return {
            "pinned": pinned,
            "active": active,
            "archived": archived
        }

    def archive_instance(self, instance_id: str) -> bool:
        """Non-destructively closes/archives a conversation so it can be reopened later."""
        instance = self.get_instance(instance_id)
        if not instance:
            return False
        instance.stop_generation()
        instance.status = "archived"
        self.save_instance_state(instance.instance_id)
        logger.info(f"Archived instance: {instance.instance_id}")
        return True

    def restore_instance(self, instance_id: str) -> ChatInstance | None:
        """Restores an archived conversation back to active state."""
        instance = self.get_instance(instance_id)
        if not instance:
            instance = self.load_instance_state(instance_id)
        if not instance:
            return None
        instance.status = "active"
        instance.update_last_used()
        self.save_instance_state(instance.instance_id)
        logger.info(f"Restored instance: {instance.instance_id}")
        return instance

    def toggle_pin_instance(self, instance_id: str) -> str | None:
        """Toggles a conversation between 'pinned' and 'active'."""
        instance = self.get_instance(instance_id)
        if not instance:
            return None
        instance.status = "active" if getattr(instance, "status", "active") == "pinned" else "pinned"
        self.save_instance_state(instance.instance_id)
        return instance.status

    def get_all_instance_ids(self):
        return list(self.instances.keys())

    def remove_instance(self, instance_id, delete_file=False):
        instance = self.instances.pop(instance_id, None)
        if instance:
            instance.stop_generation()
            logger.info(f"Removed instance from memory: {instance_id}")
            if delete_file:
                db_session_manager.delete_session(instance_id)
                logger.info(f"Deleted SQLite session state for: {instance_id}")
        elif delete_file:
            db_session_manager.delete_session(instance_id)
            return True
        return instance is not None

    def save_instance_state(self, instance_or_id):
        instance = self.get_instance(instance_or_id)
        if not instance:
            logger.warning(f"Save failed: Instance {instance_or_id} not found.")
            return None

        instance_id = instance.instance_id
        try:
            db_session_manager.save_session_meta(instance)
            db_session_manager.save_messages(instance_id, instance.chat_history)
            return instance_id
        except Exception as e:
            logger.error(f"Error saving instance {instance_id} to SQLite: {e}", exc_info=True)
            return None

    def load_instance_state(self, instance_id):
        try:
            state = db_session_manager.load_session_state(instance_id)
            if not state:
                return None

            instance = ChatInstance.from_state(state, API_CLIENT_CLASSES)
            if not instance.project_root:
                instance.project_root = os.environ.get("CODEBASE_DB_PATH", os.getcwd()).replace("\\", "/")

            # Reconnect client if needed
            if not instance.api_client and instance.api_client_class_name:
                client_class = None
                for provider_name, cls in API_CLIENT_CLASSES.items():
                    if cls.__name__ == instance.api_client_class_name:
                        client_class = cls
                        break
                if client_class:
                    env_var_name = f"{provider_name.upper().replace('CLIENT','').replace('.','_')}_API_KEY"
                    api_key = os.getenv(env_var_name)
                    if api_key or provider_name == "Ollama":
                        instance.connect(client_class, api_key)

            self.instances[instance.instance_id] = instance
            logger.info(f"Loaded instance {instance.instance_id} from SQLite database.")
            return instance
        except Exception as e:
            logger.error(f"Error loading instance {instance_id} from SQLite: {e}", exc_info=True)
            return None

    def load_all_instances(self):
        """Migrates legacy JSON files and loads all sessions from SQLite."""
        migrated_count = db_session_manager.migrate_legacy_json_files(self.save_dir)
        if migrated_count > 0:
            logger.info(f"Migrated {migrated_count} legacy JSON session files to SQLite database.")

        session_ids = db_session_manager.list_all_session_ids()
        loaded_count = 0
        for instance_id in session_ids:
            if self.load_instance_state(instance_id):
                loaded_count += 1
        logger.info(f"Loaded {loaded_count} sessions into ChatManager from SQLite database.")


# Global ChatManager Singleton
chat_manager = ChatManager()
chat_manager.load_all_instances()