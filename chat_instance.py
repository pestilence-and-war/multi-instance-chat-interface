# chat_instance.py

import uuid
import datetime
import json
import threading
import os
import time
import traceback
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import List, Dict, Any, Optional

from api_clients.base_client import BaseApiClient
from tool_management import ToolManager
from utils import send_text_to_audio_server

logger = logging.getLogger(__name__)


class ChatInstance:
    """
    Manages an active chat instance lifecycle, autonomous tool execution loop,
    sliding window context pruning, thread-safe state access, and resource-aware
    sub-agent delegation (VRAM/KV-cache friendly for local LLMs).
    """

    def __init__(self, instance_id=None, api_client_class=None, api_key=None, name=None, caller="User"):
        self.instance_id = instance_id or f"{caller}_{str(uuid.uuid4()).split('-')[0]}"
        self.name = name or f"Chat-{self.instance_id.split('_')[-1][:4]}"
        self.created_at = time.time()
        self.caller = caller

        # Core Components
        self.tool_manager = ToolManager()
        self.api_client: BaseApiClient | None = None
        self._lock = threading.Lock() # Thread-safety lock for state mutations

        # State
        self.api_client_class_name = None
        self.last_used = time.time()
        self.api_key_used = None
        self.connection_error = None
        self._latest_user_content = ""
        self._latest_uploaded_files = []

        self.selected_model = ""
        self.available_models_list: List[str] = []
        self.system_prompt = ""
        self.chat_history: List[Dict[str, Any]] = []
        self.edit_log = []
        self.generation_params = {"temperature": 0.7, "top_p": 0.95, "max_turns": 30, "max_history_turns": 24}

        # Threading
        self.current_generation_thread = None
        self.stop_event = threading.Event()
        self.sse_queue = None
        self.is_generating = False
        self._background_processes = {}

        # Tool discovery
        self.tool_manager.build_module_map()

        if api_client_class and api_key:
            self.connect(api_client_class, api_key)
        elif api_client_class:
            self.api_client_class_name = api_client_class.__name__

    # --- Tool Delegation & Sync ---

    def _sync_tools_to_client(self):
        """Refreshes the API client's registered tools from ToolManager."""
        if not self.api_client:
            return

        with self._lock:
            if hasattr(self.api_client, 'registered_tools'):
                self.api_client.registered_tools = {}
            if hasattr(self.api_client, 'tool_schemas'):
                self.api_client.tool_schemas = []

            for name, tool_data in self.tool_manager.active_tools.items():
                try:
                    self.api_client.register_tool(
                        name,
                        tool_data['func'],
                        tool_data['description'],
                        tool_data['parameters']
                    )
                except Exception as e:
                    logger.error(f"Error syncing tool {name}: {e}")
                    self.connection_error = f"Tool Sync Error: {e}"

    def register_tool(self, name, module_path, function_name):
        """Registers a tool and syncs the API client."""
        success = self.tool_manager.register_tool(name, module_path, function_name)
        if success:
            self._sync_tools_to_client()
        return success

    def unregister_tool(self, tool_name):
        """Unregisters a tool and syncs the API client."""
        self.tool_manager.unregister_tool(tool_name)
        self._sync_tools_to_client()

    # --- Connection & Config ---

    def connect(self, api_client_class, api_key):
        self.connection_error = None
        try:
            self.api_client = api_client_class(api_key=api_key)
            self.api_client_class_name = api_client_class.__name__
            self.api_key_used = api_key

            if hasattr(self.api_client, 'initialization_error') and self.api_client.initialization_error:
                raise Exception(self.api_client.initialization_error)

            self._sync_tools_to_client()

            try:
                self.available_models_list = self.get_available_models() or []
            except Exception as e:
                logger.error(f"Model fetch error: {e}")
                self.available_models_list = []

            if self.available_models_list and not self.selected_model:
                self.selected_model = self.available_models_list[0]

            return True
        except Exception as e:
            logger.error(f"Connection Failed: {e}")
            self.connection_error = str(e)
            self.api_client = None
            return False

    def connect_api_client(self, provider_name):
        from chat_manager import API_CLIENT_CLASSES
        client_class = API_CLIENT_CLASSES.get(provider_name)
        env_key = f"{provider_name.upper().replace('CLIENT','').replace('.','_')}_API_KEY"
        api_key = os.getenv(env_key)
        if client_class and (api_key or provider_name == "Ollama"):
             return self.connect(client_class, api_key)
        self.connection_error = f"Credentials not found for {provider_name}"
        return False

    def get_available_models(self) -> List[str]:
        if self.api_client:
            return self.api_client.get_available_models()
        return []

    def set_config(self, model=None, system_prompt=None, temp=None, top_p=None, max_turns=None, thinking=None):
        with self._lock:
            if model is not None: self.selected_model = model
            if system_prompt is not None: self.system_prompt = system_prompt
            if temp is not None:
                try: self.generation_params['temperature'] = float(temp)
                except: pass
            if top_p is not None:
                try: self.generation_params['top_p'] = float(top_p)
                except: pass
            if max_turns is not None:
                try: self.generation_params['max_turns'] = int(max_turns)
                except: pass
            if thinking is not None:
                self.generation_params['thinking'] = bool(thinking)

    def update_last_used(self):
        self.last_used = time.time()

    # --- Sub-Agent Delegation (VRAM & KV-Cache Aware) ---

    def spawn_sub_agent(self, persona_name: str, task_prompt: str) -> Dict[str, Any]:
        """
        Spawns a child sub-agent instance to handle a task autonomously.
        For local LLMs (Ollama), enforces sequential scheduling to manage VRAM
        and KV-cache cleanly on single 16GB GPUs.
        """
        from chat_manager import chat_manager, local_gpu_lock

        logger.info(f"Sub-agent spawning requested for persona '{persona_name}'...")
        is_local_llm = self.api_client_class_name == "OllamaClient"

        def _run_sub_task():
            # Load persona details
            from my_tools import persona_manager
            details_json = persona_manager.get_persona_details(persona_name)
            details = json.loads(details_json)

            sub_inst = chat_manager.create_instance(
                provider_name="Ollama" if is_local_llm else "Google",
                caller=f"Sub_{self.instance_id[:6]}"
            )
            sub_inst.name = f"{persona_name} SubAgent"
            sub_inst.system_prompt = details.get("system_prompt", f"You are a specialized sub-agent: {persona_name}")
            sub_inst.selected_model = self.selected_model or details.get("model_name", "gemini-3.6-flash")

            # Register persona tools
            for tool_name in details.get("tools", []):
                module_path = sub_inst.tool_manager.tool_module_map.get(tool_name)
                if module_path:
                    sub_inst.register_tool(name=tool_name, module_path=module_path, function_name=tool_name)

            # Execute turn
            result = sub_inst.execute_headless_turn(task_prompt)
            # Remove sub-agent from active instances to free resources
            chat_manager.remove_instance(sub_inst.instance_id, delete_file=True)
            return result

        if is_local_llm:
            # Enforce sequential GPU execution for 16GB VRAM safety
            with local_gpu_lock:
                return _run_sub_task()
        else:
            return _run_sub_task()

    # --- Context Window Pruning & Sliding Window ---

    def _prepare_messages(self) -> List[Dict[str, Any]]:
        """
        Prepares messages for generation with sliding window context pruning
        to maintain working memory without blowing up context window limits.
        """
        with self._lock:
            msgs = []
            if self.system_prompt:
                if not self.chat_history or self.chat_history[0].get("role") != "system":
                    msgs.append({"role": "system", "content": self.system_prompt})

            max_turns = self.generation_params.get("max_history_turns", 24)
            history = list(self.chat_history)

            # Slice sliding window of recent history if history is long
            if len(history) > max_turns:
                # Keep initial 2 setup turns (if present) for context anchor
                anchor_turns = history[:2]
                recent_turns = history[-(max_turns - 2):]
                msgs.extend(anchor_turns)
                msgs.append({"role": "system", "content": "[Older conversation context pruned for memory efficiency]"})
                msgs.extend(recent_turns)
            else:
                msgs.extend(history)

            return msgs

    # --- Generation & Concurrent Tool Execution Loop ---

    def execute_headless_turn(self, prompt: str) -> Dict[str, Any]:
        if self.is_generating:
            return {'status': 'failure', 'content': 'Busy generating'}

        with self._lock:
            msg = {
                "role": "user",
                "content": prompt,
                "timestamp": datetime.datetime.now().isoformat()
            }
            self.chat_history.append(msg)

        import queue
        q = queue.Queue()
        self.start_streaming_generation(q)

        final_content = ""
        status = "success"

        try:
            while True:
                item = q.get()
                if item is None: break
                if isinstance(item, str) and item.startswith('{'):
                     data = json.loads(item)
                     msg_type = data.get('type')
                     content = data.get('content')

                     if msg_type == 'chunk':
                         print(content, end="", flush=True)
                     elif msg_type == 'thinking':
                         print(f"[THINKING: {content}]", end="", flush=True)
                     elif msg_type == 'finish':
                         status = "success"
                         final_content = content
                     elif msg_type == 'error':
                         status = "failure"
                         final_content = content
                     elif msg_type == 'stopped':
                         status = "failure"
                         final_content = "Stopped."
        except Exception as e:
            status = "failure"
            final_content = str(e)

        return {'status': status, 'content': final_content}

    def start_streaming_generation(self, queue):
        if self.is_generating:
            return

        self.stop_event.clear()
        self.sse_queue = queue
        self.is_generating = True

        config = {"model": self.selected_model, **self.generation_params}
        messages = self._prepare_messages()

        self.current_generation_thread = threading.Thread(
            target=self._run_generation_in_thread,
            args=(messages, config),
            daemon=True
        )
        self.current_generation_thread.start()

    def _broadcast(self, msg_type, content):
        if msg_type is None:
            if self.sse_queue: self.sse_queue.put(None)
            return

        msg_json = json.dumps({"type": msg_type, "content": content})
        if self.sse_queue:
            self.sse_queue.put(msg_json)

        try:
            from chat_manager import chat_manager
            chat_manager.broadcast_telemetry(self.name, msg_type, content)
        except Exception:
            pass

    def _run_generation_in_thread(self, current_messages, config):
        max_cycles = config.get("max_turns", 30)
        cycles = 0
        final_type = "finish"
        final_content = ""

        from chat_manager import chat_manager, local_gpu_lock

        is_local_llm = self.api_client_class_name == "OllamaClient"

        try:
            while True:
                if max_cycles > 0 and cycles >= max_cycles:
                    break

                cycles += 1
                if self.stop_event.is_set():
                    final_type = "stopped"
                    break

                # -- API Stream Loop --
                text_buffer = ""
                thought_buffer = ""
                tool_calls = []
                cycle_finished = False

                # Resource scheduling: if local LLM, acquire lock during stream generation
                def _stream_call():
                    nonlocal text_buffer, thought_buffer, tool_calls, cycle_finished
                    for chunk_type, data in self.api_client.send_message_stream_yield(
                        current_messages, config, self.stop_event, instance=self
                    ):
                        if self.stop_event.is_set(): break
                        if chunk_type == "chunk":
                            text_buffer += data
                            self._broadcast("chunk", data)
                        elif chunk_type == "thinking":
                            thought_buffer += data
                            self._broadcast("thinking", data)
                        elif chunk_type == "tool_calls":
                            tool_calls = data.get("calls", [])
                            text_buffer = data.get("text", text_buffer)
                            cycle_finished = True
                        elif chunk_type == "finish":
                            text_buffer = data
                            cycle_finished = True
                        elif chunk_type == "error":
                            raise Exception(data)

                if is_local_llm:
                    with local_gpu_lock:
                        _stream_call()
                else:
                    _stream_call()

                # -- Cycle Handling --
                if not tool_calls:
                    final_content = text_buffer
                    msg = {"role": "assistant", "content": final_content, "timestamp": datetime.datetime.now().isoformat()}
                    if thought_buffer:
                        msg["thoughts"] = thought_buffer

                    with self._lock:
                        current_messages.append(msg)
                        self.chat_history = list(current_messages)
                    
                    chat_manager.save_instance_state(self.instance_id)
                    break # Conversation Turn Complete

                # -- Tool Execution (Concurrent execution when multiple tools requested) --
                final_content = text_buffer
                msg = {
                    "role": "assistant",
                    "content": text_buffer,
                    "tool_calls": tool_calls,
                    "timestamp": datetime.datetime.now().isoformat()
                }
                if thought_buffer:
                    msg["thoughts"] = thought_buffer

                with self._lock:
                    current_messages.append(msg)

                self._broadcast("status", f"Executing {len(tool_calls)} tools...")

                # Execute tools (Async/Parallel execution via ThreadPoolExecutor)
                def _exec_single_tool(call):
                    res = self._execute_tool_safe(call["name"], call["arguments"])
                    return call, res

                tool_results = []
                if len(tool_calls) > 1:
                    with ThreadPoolExecutor(max_workers=min(8, len(tool_calls))) as executor:
                        futures = [executor.submit(_exec_single_tool, call) for call in tool_calls]
                        for f in futures:
                            tool_results.append(f.result())
                else:
                    tool_results.append(_exec_single_tool(tool_calls[0]))

                for call, result in tool_results:
                    with self._lock:
                        current_messages.append({
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "name": call["name"],
                            "content": result
                        })
                    self._broadcast("tool_result", {
                        "name": call["name"],
                        "result_preview": str(result)[:100]+"..."
                    })

                # Incremental Save to SQLite
                with self._lock:
                    self.chat_history = list(current_messages)
                chat_manager.save_instance_state(self.instance_id)

        except Exception as e:
            final_type = "error"
            final_content = str(e)
            logger.error(f"Generation thread error: {e}", exc_info=True)

        finally:
            self.is_generating = False
            self._broadcast(final_type, final_content)
            self._broadcast(None, None)
            chat_manager.save_instance_state(self.instance_id)

    def _execute_tool_safe(self, name, args):
        """Executes a tool via ToolManager safely."""
        try:
            if name == "search_for_tool":
                return "Tool discovery is handled by the UI. Please check the 'Tools' tab."

            func = self.tool_manager.get_tool(name)
            if not func:
                return f"Error: Tool {name} not found."

            import inspect
            sig = inspect.signature(func)
            if 'instance' in sig.parameters:
                args.pop('instance', None)
                return str(func(instance=self, **args))

            return str(func(**args))
        except Exception as e:
            return f"Tool Execution Error: {e}"

    # --- State Management ---

    @property
    def tools_definitions(self):
        return self.tool_manager.get_definitions()

    def get_state(self):
        with self._lock:
            return {
                "instance_id": self.instance_id,
                "name": self.name,
                "caller": self.caller,
                "created_at": self.created_at,
                "last_used": self.last_used,
                "api_client_class_name": self.api_client_class_name,
                "selected_model": self.selected_model,
                "available_models_list": self.available_models_list,
                "system_prompt": self.system_prompt,
                "chat_history": list(self.chat_history),
                "generation_params": dict(self.generation_params),
                "tools_definitions": self.tools_definitions
            }

    @classmethod
    def from_state(cls, state, api_client_classes):
        inst = cls(
            instance_id=state.get("instance_id"),
            name=state.get("name"),
            caller=state.get("caller", "User")
        )

        inst.selected_model = state.get("selected_model", "")
        inst.last_used = state.get("last_used", time.time())
        inst.created_at = state.get("created_at", inst.last_used)
        inst.system_prompt = state.get("system_prompt", "")
        inst.chat_history = state.get("chat_history", [])
        inst.generation_params = state.get("generation_params", {})
        inst.available_models_list = state.get("available_models_list", [])

        inst.tool_manager.load_definitions(state.get("tools_definitions", {}))
        inst.api_client_class_name = state.get("api_client_class_name")

        return inst

    def stop_generation(self):
        if self.is_generating:
            self.stop_event.set()

    def clear_history(self):
        self.stop_generation()
        with self._lock:
            self.chat_history = []
