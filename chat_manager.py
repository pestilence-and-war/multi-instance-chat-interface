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
local_gpu_lock = collections.defaultdict(threading.Lock if 'threading' in globals() else lambda: None)
import threading
local_gpu_lock = threading.Lock()


class ChatManager:
    def __init__(self, save_dir="chat_sessions"):
        self.instances = {} # {instance_id: ChatInstance}
        self.save_dir = save_dir
        self.telemetry_buffer = collections.deque(maxlen=100)
        if not os.path.exists(save_dir):
            os.makedirs(save_dir)

    def broadcast_telemetry(self, agent_name, event_type, content):
        """Adds a telemetry event to the global buffer."""
        event = {
            "agent": agent_name,
            "type": event_type,
            "content": content,
            "timestamp": time.strftime("%H:%M:%S")
        }
        self.telemetry_buffer.append(event)

    def create_instance(self, provider_name=None, api_key=None, caller="User", name=None):
        provider_name = provider_name or DEFAULT_PROVIDER
        client_class = API_CLIENT_CLASSES.get(provider_name)

        if not client_class:
             logger.error(f"Provider '{provider_name}' not found.")
             return None

        if not api_key:
             env_var_name = f"{provider_name.upper().replace('CLIENT','').replace('.','_')}_API_KEY"
             api_key = os.getenv(env_var_name)

        instance = ChatInstance(api_client_class=client_class, api_key=api_key, caller=caller, name=name)
        self.instances[instance.instance_id] = instance
        self.save_instance_state(instance.instance_id)
        logger.info(f"Created instance: {instance.instance_id} ({provider_name})")
        return instance

    def get_instance(self, instance_id) -> ChatInstance | None:
        return self.instances.get(instance_id)

    def get_all_instances_sorted(self) -> list[ChatInstance]:
        """
        Returns all chat instances sorted by last_used descending.
        """
        if not self.instances:
            return []
        
        return sorted(
            self.instances.values(), 
            key=lambda inst: getattr(inst, 'last_used', 0.0), 
            reverse=True
        )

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
        return instance is not None

    def save_instance_state(self, instance_id):
        instance = self.get_instance(instance_id)
        if not instance:
            logger.warning(f"Save failed: Instance {instance_id} not found.")
            return None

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