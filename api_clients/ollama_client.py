# api_clients/ollama_client.py
import requests
import json
import threading
import time
import logging
from .base_client import BaseApiClient
from typing import List, Dict, Any, Tuple, Generator, Callable
import os

logger = logging.getLogger(__name__)

class OllamaClient(BaseApiClient):
    """
    Client for interacting with a local or remote Ollama instance.
    Assumes Ollama is running on http://localhost:11434 by default.
    Supports thinking/reasoning parameters, structured outputs (JSON schema),
    function calling tools, and multimodal input.
    """
    BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

    def __init__(self, api_key=None):
        super().__init__(api_key)
        self.initialization_error = None
        self._check_connection()

    def _check_connection(self):
        """Attempts a basic API call to check connection."""
        try:
            self.get_available_models()
            if not hasattr(self, 'initialization_error') or not self.initialization_error:
                 logger.info("Ollama connection check successful (listed models).")
                 self.initialization_error = None
        except Exception as e:
            if not self.initialization_error:
                self.initialization_error = f"Connection Check Failed: {e}"
            logger.warning(f"Ollama connection check failed during init: {self.initialization_error}")

    def get_available_models(self) -> List[str]:
        """
        Fetches available models from the Ollama instance via /api/tags.
        """
        models_url = f"{self.BASE_URL}/api/tags"
        available_models = []
        current_error = None

        try:
            response = requests.get(models_url, timeout=5)
            response.raise_for_status()
            data = response.json()

            if "models" in data and isinstance(data["models"], list):
                for model_info in data["models"]:
                    model_name = model_info.get("name")
                    if model_name:
                        available_models.append(model_name)
            else:
                 msg = f"Unexpected response format from Ollama API tags: {data}"
                 logger.warning(msg)
                 current_error = msg

        except requests.exceptions.ConnectionError:
            msg = f"Could not connect to Ollama at {self.BASE_URL}. Is Ollama running?"
            logger.error(msg)
            current_error = msg
        except requests.exceptions.Timeout:
            msg = f"Timeout connecting to Ollama at {self.BASE_URL} for models list."
            logger.error(msg)
            current_error = msg
        except requests.exceptions.RequestException as e:
            msg = f"Error fetching models from Ollama API: {e}"
            logger.error(msg)
            current_error = msg
        except json.JSONDecodeError:
             msg = "Error decoding JSON response from Ollama tags endpoint."
             logger.error(msg)
             current_error = msg
        except Exception as e:
             msg = f"An unexpected error occurred while fetching Ollama models: {e}"
             logger.error(msg, exc_info=True)
             current_error = msg

        if current_error:
            self.initialization_error = current_error
            return []

        return sorted(list(set(available_models)))

    def format_tool_schema(self, name: str, description: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Formats tool info into the Ollama/OpenAI compatible function schema structure.
        """
        if not description:
            logger.warning(f"Tool '{name}' provided to OllamaClient has no description.")
        
        if parameters is None:
             logger.warning(f"Tool '{name}' provided to OllamaClient has None parameters.")
        elif not isinstance(parameters, dict):
             logger.warning(f"Tool '{name}' provided to OllamaClient has invalid parameters type: {type(parameters)}")

        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description or f"Tool named {name}",
                "parameters": parameters or {"type": "object", "properties": {}}
            }
        }

    def send_message_stream_yield(self, messages: list, config: dict, stop_event: threading.Event, instance=None):
        model_name = config.get("model")
        if not model_name:
            yield ("error", "No model specified for Ollama.")
            return

        ollama_options = {}

        # 1. Thinking / Reasoning Parameter
        # Ollama supports 'think': true/false or 'think': 'low'|'medium'|'high'|'max'
        think_config = config.get("think")
        if think_config is not None:
            think_param = think_config
        else:
            think_param = config.get("thinking", True)

        # 2. Prepare API messages
        api_messages = []
        for msg in messages:
            role = msg.get("role")
            content = msg.get("content")
            thoughts = msg.get("thoughts")

            if role == "tool":
                tool_msg = {
                    "role": "tool",
                    "name": msg.get("name"),
                    "content": str(content)
                }
                if msg.get("tool_call_id"):
                    tool_msg["tool_call_id"] = msg.get("tool_call_id")
                api_messages.append(tool_msg)

            elif role in ("assistant", "model"):
                assistant_msg = {"role": "assistant", "content": content or ""}
                
                # Include thinking trace in message history if present (reasoning verification)
                if thoughts:
                    assistant_msg["thinking"] = thoughts

                if msg.get("tool_calls"):
                    processed_tool_calls = []
                    for tc in msg["tool_calls"]:
                        args_for_api = tc.get("arguments", {})
                        if not isinstance(args_for_api, dict):
                            try:
                                args_for_api = json.loads(args_for_api)
                                if not isinstance(args_for_api, dict):
                                    args_for_api = {}
                            except:
                                args_for_api = {}
                        
                        tool_call_def = {
                            "type": "function",
                            "function": {
                                "name": tc.get("name"),
                                "arguments": args_for_api
                            }
                        }
                        if tc.get("id"):
                            tool_call_def["id"] = tc.get("id")
                        processed_tool_calls.append(tool_call_def)
                    assistant_msg["tool_calls"] = processed_tool_calls
                api_messages.append(assistant_msg)

            elif role in ("user", "system"):
                msg_content_parts = []
                if content:
                    msg_content_parts.append(content)
                images_base64 = []
                files_to_process = []
                if role == "user":
                    if instance and hasattr(instance, '_latest_uploaded_files') and instance._latest_uploaded_files:
                        files_to_process = instance._latest_uploaded_files
                        instance._latest_uploaded_files = []
                    elif msg.get("files"):
                        files_to_process = msg.get("files", [])
                
                for file_info in files_to_process:
                     if 'image' in file_info.get('mimetype', ''):
                        file_path = file_info.get('path')
                        if file_path and os.path.exists(file_path):
                            try:
                                import base64
                                with open(file_path, "rb") as image_file:
                                    base64_image = base64.b64encode(image_file.read()).decode('utf-8')
                                    images_base64.append(base64_image)
                            except Exception as img_e:
                                logger.warning(f"Error encoding image for Ollama: {img_e}")
                
                final_content = "\n".join(msg_content_parts).strip() if msg_content_parts else ""
                message_payload = {"role": role, "content": final_content}
                if images_base64:
                    message_payload["images"] = images_base64
                api_messages.append(message_payload)

        # 3. Model Parameters & Options Mapping
        ollama_param_map = {
            "temperature": "temperature",
            "top_p": "top_p",
            "top_k": "top_k",
            "repeat_penalty": "repeat_penalty",
            "seed": "seed",
            "max_tokens": "num_predict",
            "max_output_tokens": "num_predict",
            "num_predict": "num_predict",
            "num_ctx": "num_ctx",
        }

        # Set default context size (16384) if not provided
        if "num_ctx" not in config:
            ollama_options["num_ctx"] = 16384 

        for gen_param_key, ollama_key in ollama_param_map.items():
            if config.get(gen_param_key) is not None:
                 ollama_options[ollama_key] = config[gen_param_key]

        # Stop sequences
        if config.get("stop_sequences"):
            stops = config["stop_sequences"]
            if isinstance(stops, str) and stops.strip():
                ollama_options["stop"] = [stops.strip()]
            elif isinstance(stops, list):
                ollama_options["stop"] = [s for s in stops if isinstance(s, str) and s.strip()] 

        # 4. Construct Request Payload
        data = {
            "model": model_name,
            "messages": api_messages,
            "stream": True,
            "think": think_param,
            "options": ollama_options 
        }

        # Structured Output Format (JSON or JSON Schema)
        if config.get("format") or config.get("response_format") or config.get("response_schema"):
            data["format"] = config.get("format") or config.get("response_format") or config.get("response_schema")

        # Keep alive parameter
        if config.get("keep_alive"):
            data["keep_alive"] = config.get("keep_alive")

        if self.tool_schemas:
            data["tools"] = self.tool_schemas
            logger.info(f"OllamaClient: Providing {len(self.tool_schemas)} tools definition to {model_name}.")

        headers = {"Content-Type": "application/json"}
        full_response_content = ""
        accumulated_tool_calls = []

        try:
            logger.info(f"Ollama: Requesting {model_name}...")
            response = requests.post(
                f"{self.BASE_URL}/api/chat", headers=headers, json=data, stream=True, timeout=1800
            )
            response.raise_for_status()

            for line in response.iter_lines():
                if stop_event.is_set():
                    yield ("stopped", full_response_content)
                    return

                if line:
                    try:
                        chunk = json.loads(line.decode('utf-8'))
                        if "error" in chunk:
                            yield ("error", f"Ollama API Error: {chunk['error']}")
                            return
                        
                        message_chunk = chunk.get("message", {})

                        # A. Extract Thinking / Reasoning Trace
                        thinking_content = message_chunk.get("thinking") or chunk.get("thinking")
                        if thinking_content:
                            yield ("thinking", thinking_content)

                        # B. Extract Assistant Output Content
                        if message_chunk.get("role") in ("assistant", None):
                            chunk_text = message_chunk.get("content")
                            if chunk_text:
                                full_response_content += chunk_text
                                yield ("chunk", chunk_text)
                        
                        # C. Extract Function Tool Calls
                        if message_chunk.get("tool_calls"):
                            for tc_ollama in message_chunk["tool_calls"]:
                                if "function" in tc_ollama:
                                    func_data = tc_ollama["function"]
                                    call_id = f"ollama_{func_data.get('name', 'tool')}_{int(time.time()*1000)}_{len(accumulated_tool_calls)}"
                                    accumulated_tool_calls.append({
                                        "id": call_id, 
                                        "type": "function",
                                        "name": func_data.get("name"),
                                        "arguments": func_data.get("arguments", {})
                                    })
                        
                        if chunk.get("done") is True:
                            if accumulated_tool_calls:
                                yield ("tool_calls", {"calls": accumulated_tool_calls, "text": full_response_content})
                            else:
                                yield ("finish", full_response_content)
                            return
                    except json.JSONDecodeError:
                        continue
                    except Exception as chunk_e:
                        logger.warning(f"Error parsing Ollama chunk: {chunk_e}")
                        continue
            
            if not stop_event.is_set():
                 if accumulated_tool_calls:
                     yield ("tool_calls", {"calls": accumulated_tool_calls, "text": full_response_content})
                 else:
                     yield ("finish", full_response_content)

        except Exception as e:
            logger.error(f"Ollama API error: {e}", exc_info=True)
            yield ("error", f"Ollama Error: {str(e)}")
        finally:
             logger.info("OllamaClient stream yield finished.")
