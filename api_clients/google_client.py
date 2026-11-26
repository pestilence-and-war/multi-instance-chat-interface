# api_clients/google_client.py
import threading
from google import genai        # Correct top-level import
from google.genai import types  # Correct types import
from google.protobuf import json_format # Needed for args conversion
import os
import time
import json
import base64
import inspect
from .base_client import BaseApiClient
from typing import List, Dict, Any, Tuple, Generator, Callable, Optional
import logging
import copy

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Helper to convert various Part types to a serializable dict for logging/history
def part_to_dict(part):
    if hasattr(part, 'thought') and part.thought:
        d = {'thought': True, 'text': getattr(part, 'text', '')}
        tsig = getattr(part, 'thought_signature', None)
        if tsig:
            if isinstance(tsig, bytes):
                d['thought_signature'] = base64.b64encode(tsig).decode('ascii')
            elif isinstance(tsig, str):
                d['thought_signature'] = tsig
        return d
    if hasattr(part, 'text') and part.text:
        d = {'text': part.text}
        tsig = getattr(part, 'thought_signature', None)
        if tsig:
            if isinstance(tsig, bytes):
                d['thought_signature'] = base64.b64encode(tsig).decode('ascii')
            elif isinstance(tsig, str):
                d['thought_signature'] = tsig
        return d
    if hasattr(part, 'inline_data') and part.inline_data:
        return {'inline_data': {'mime_type': part.inline_data.mime_type, 'data_preview': f'<bytes len={len(part.inline_data.data)}>'}}
    if hasattr(part, 'function_call') and part.function_call:
        args_dict = {}
        try:
            if hasattr(part.function_call.args, '_pb'):
                args_dict = json_format.MessageToDict(part.function_call.args._pb)
            else:
                args_dict = dict(part.function_call.args)
        except Exception:
             args_dict = {"error": "Could not serialize args"}
        fc_dict = {'name': part.function_call.name, 'args': args_dict}
        tsig = getattr(part, 'thought_signature', None)
        if tsig:
            if isinstance(tsig, bytes):
                fc_dict['thought_signature'] = base64.b64encode(tsig).decode('ascii')
            elif isinstance(tsig, str):
                fc_dict['thought_signature'] = tsig
        return {'function_call': fc_dict}
    if hasattr(part, 'function_response') and part.function_response:
        return {'function_response': {'name': part.function_response.name, 'response': part.function_response.response}}
    return {'unknown_part': str(part)}


def _translate_schema_dict_in_place(generic_schema_dict: dict):
    """
    Recursively walks a dictionary and replaces string types with Google Type enums.
    This function modifies the dictionary that is passed to it.
    """
    type_map = {
        "string": "STRING",
        "integer": "INTEGER",
        "number": "NUMBER",
        "boolean": "BOOLEAN",
        "array": "ARRAY",
        "object": "OBJECT",
    }

    if 'type' in generic_schema_dict:
        schema_type_str = generic_schema_dict['type'].lower()
        generic_schema_dict['type'] = type_map.get(schema_type_str, "TYPE_UNSPECIFIED")

    if 'properties' in generic_schema_dict:
        for key, value_dict in generic_schema_dict['properties'].items():
            _translate_schema_dict_in_place(value_dict)

    if 'items' in generic_schema_dict:
        _translate_schema_dict_in_place(generic_schema_dict['items'])


class GoogleClient(BaseApiClient):
    # Current standard Gemini models (3.x and 2.5 series)
    DEFAULT_MODELS = [
        "gemini-3.7-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-pro-preview",
        "gemini-2.5-pro",
        "gemini-2.5-flash"
    ]

    def __init__(self, api_key: str):
        super().__init__(api_key)
        self.client = None
        self.initialization_error = None
        try:
            self.client = genai.Client(api_key=api_key)
            self._check_connection()
            logger.info("Google GenAI SDK configured successfully.")
        except Exception as e:
            logger.error(f"Failed to configure Google GenAI SDK: {e}", exc_info=True)
            self.initialization_error = str(e)

    def _check_connection(self):
        """Attempts a basic API call using the initialized client."""
        if not self.client:
             self.initialization_error = "Client object not created."
             logger.error("Cannot check connection, client object is None.")
             return False
        try:
            list(self.client.models.list())
            logger.info("Google API connection check successful (listed models).")
            self.initialization_error = None
            return True
        except Exception as e:
            logger.warning(f"Google API connection check failed: {e}")
            self.initialization_error = f"Connection Check Failed: {e}"
            return False

    def format_tool_schema(self, name: str, description: str, parameters: Dict[str, Any]) -> types.FunctionDeclaration:
        """
        Builds a Google-native FunctionDeclaration.
        """
        try:
            google_formatted_parameters = None
            if parameters and parameters.get("properties"):
                params_copy = copy.deepcopy(parameters)
                _translate_schema_dict_in_place(params_copy)
                google_formatted_parameters = types.Schema(**params_copy)

            func_decl = types.FunctionDeclaration(
                name=name,
                description=description,
                parameters=google_formatted_parameters
            )
            return func_decl
        except Exception as e:
            logger.error(f"Error formatting tool schema for '{name}': {e}", exc_info=True)
            raise

    # --- Model Listing ---
    def list_available_models_from_api(self) -> list:
        try:
            available_models = []
            logger.info("Attempting to fetch available models from Google API...")
            if not self.client:
                logger.error("Google client not initialized.")
                return self.DEFAULT_MODELS
            
            fetched_models = self.client.models.list()

            for m in fetched_models:
                supported_methods = getattr(m, 'supported_generation_methods', [])
                supported_actions = getattr(m, 'supported_actions', [])

                if "generateContent" in supported_methods or "generateContent" in supported_actions:
                    model_id = m.name.split('/')[-1]
                    # Filter out deprecated legacy models (1.5, 2.0, 3.6)
                    if any(dep in model_id for dep in ["gemini-1.5", "gemini-2.0", "gemini-3.6"]):
                        continue
                    if model_id not in available_models:
                        available_models.append(model_id)

            if not available_models:
                logger.warning("No suitable modern models supporting generateContent found, using defaults.")
                return self.DEFAULT_MODELS
            
            # Prioritize standard models if present
            sorted_models = []
            for default_m in self.DEFAULT_MODELS:
                if default_m in available_models:
                    sorted_models.append(default_m)
            for m_id in available_models:
                if m_id not in sorted_models:
                    sorted_models.append(m_id)

            logger.info(f"Available models fetched from API: {sorted_models}")
            return sorted_models
        except Exception as e:
            logger.warning(f"Could not fetch models from API, using defaults: {e}", exc_info=True)
            return self.DEFAULT_MODELS

    def get_available_models(self) -> list:
        return self.list_available_models_from_api()

    # --- Content Preparation ---
    def _prepare_google_contents(self, messages: List[Dict[str, Any]], instance=None) -> Tuple[List[Dict[str, Any]], str | None]:
        """
        Prepares messages into google_contents format for generate_content.
        Handles system prompts, user content, file attachments, assistant thoughts,
        tool calls, and tool responses.
        """
        google_contents = []
        system_instruction_text = None

        for i, msg in enumerate(messages):
            role = msg.get("role")
            content_text = msg.get("content", "")
            thoughts_text = msg.get("thoughts")
            parts_data = msg.get("parts", [])

            # Handle System Prompt
            if role == "system":
                if system_instruction_text is None:
                    system_instruction_text = ""
                sys_text = content_text
                if not sys_text and parts_data:
                    sys_text = " ".join([p.text for p in parts_data if hasattr(p, 'text') and p.text])
                system_instruction_text += sys_text + "\n"
                continue

            google_role = "user" if role == "user" else "model"
            final_parts_for_turn = []

            # Handle Tool Response Turn
            if role == "tool":
                tool_name = msg.get("name")
                result_content = msg.get("content")
                if tool_name and result_content is not None:
                    if isinstance(result_content, dict):
                        response_data = result_content
                    else:
                        try:
                            parsed = json.loads(result_content) if isinstance(result_content, str) else result_content
                            if isinstance(parsed, dict):
                                response_data = parsed
                            else:
                                response_data = {"result": parsed}
                        except (json.JSONDecodeError, TypeError):
                            response_data = {"result": result_content}
                    try:
                        final_parts_for_turn.append(types.Part.from_function_response(
                            name=tool_name, response=response_data
                        ))
                        google_role = "user" # Function responses sent with role 'user'
                    except Exception as e:
                        logger.error(f"Error creating func response part: {e}")
                        continue
                else:
                    logger.warning(f"Skipping invalid tool msg: {msg}")
                    continue

            # Handle Assistant Turn (including thoughts and tool calls)
            elif role in ("assistant", "model"):
                # 1. Thought Verification Snippet (Preserve signed model reasoning history)
                if thoughts_text:
                    final_parts_for_turn.append(types.Part(text=thoughts_text, thought=True))

                # 2. Main Assistant Response Text
                if content_text:
                    final_parts_for_turn.append(types.Part(text=content_text))

                # 3. Tool Calls (safely restoring cryptographic thought_signature if valid)
                if msg.get("tool_calls"):
                    for tool_call in msg.get("tool_calls", []):
                        fc_name = tool_call.get("name")
                        fc_args = tool_call.get("arguments", {})
                        tsig_val = tool_call.get("thought_signature") or msg.get("thought_signature")
                        if fc_name:
                            try:
                                function_call_obj = types.FunctionCall(name=fc_name, args=fc_args)
                                
                                tsig_bytes = None
                                if tsig_val:
                                    if isinstance(tsig_val, bytes):
                                        tsig_bytes = tsig_val
                                    elif isinstance(tsig_val, str) and tsig_val.strip():
                                        try:
                                            # Validate that this is valid base64
                                            tsig_bytes = base64.b64decode(tsig_val, validate=True)
                                        except Exception:
                                            logger.warning(f"Invalid base64 thought_signature encountered: {tsig_val[:30]}...")
                                            tsig_bytes = None

                                # Only pass thought_signature if we have genuine, valid signature bytes.
                                # NEVER pass dummy fallback strings like b"context_placeholder_signature"
                                if tsig_bytes:
                                    final_parts_for_turn.append(types.Part(
                                        function_call=function_call_obj,
                                        thought_signature=tsig_bytes
                                    ))
                                else:
                                    final_parts_for_turn.append(types.Part(
                                        function_call=function_call_obj
                                    ))
                            except Exception as e:
                                logger.error(f"Error creating func call part: {e}")
                                continue

            # Handle User Turn (including attached files)
            else: # role == "user"
                if not parts_data:
                    current_parts = []
                    if content_text:
                        current_parts.append(types.Part(text=content_text))

                    # Process uploaded files
                    files_to_process = []
                    if i == len(messages) - 1 and instance and hasattr(instance, '_latest_uploaded_files'):
                        files_to_process = getattr(instance, '_latest_uploaded_files', [])
                        if files_to_process:
                            setattr(instance, '_latest_uploaded_files', [])
                    elif msg.get("files"):
                        files_to_process = msg.get("files", [])

                    if files_to_process:
                        if not content_text and not current_parts:
                            current_parts.append(types.Part(text="[Files Attached]"))

                        for f_info in files_to_process:
                            file_path = f_info.get('path')
                            mime_type = f_info.get('mimetype', 'application/octet-stream')
                            if file_path and os.path.exists(file_path):
                                try:
                                    with open(file_path, 'rb') as file_obj:
                                        file_bytes = file_obj.read()
                                    current_parts.append(types.Part(inline_data=types.Blob(mime_type=mime_type, data=file_bytes)))
                                    logger.info(f"Prepared file {file_path} ({mime_type}) as inline_data Part.")
                                except Exception as e:
                                    logger.error(f"Error reading/preparing file {file_path}: {e}")
                            else:
                                logger.warning(f"File path invalid or not found in message: {file_path}")

                    final_parts_for_turn = current_parts
                else:
                    final_parts_for_turn = parts_data

            if final_parts_for_turn:
                google_contents.append({"role": google_role, "parts": final_parts_for_turn})
            elif role != "system":
                logger.warning(f"Skipping message turn with no parts generated: {msg}")

        return google_contents, system_instruction_text.strip() if system_instruction_text else None

    # --- Main Send Method ---
    def send_message_stream_yield(self,
                                messages: List[Dict[str, Any]],
                                config: Dict[str, Any],
                                stop_event: threading.Event,
                                instance=None
                                ) -> Generator[Tuple[str, Any], None, None]:
        model_name = config.get("model")
        if not model_name:
            yield ("error", "No model specified.")
            return

        # Check client initialization status
        if not self.client or self.initialization_error:
             if not self._check_connection():
                  error_msg = self.initialization_error or "Google Client not initialized."
                  yield ("error", f"Client Error: {error_msg}")
                  return

        # --- Prepare Configs (Thinking, Safety, Tools, Grounding, Structured Outputs) ---
        gen_params = {}
        for param in ["temperature", "top_p", "top_k", "max_output_tokens", "stop_sequences"]:
            if config.get(param) is not None:
                gen_params[param] = config.get(param)

        api_config_obj = types.GenerateContentConfig(
            candidate_count=1,
            **gen_params
        )

        # 1. Thinking / Thoughts Config (supports Gemini 3.x thinking_level and Gemini 2.5 thinking_budget)
        thinking_param = config.get("thinking")
        thinking_budget = config.get("thinking_budget")
        thinking_level = config.get("thinking_level")

        if thinking_param is False:
            api_config_obj.thinking_config = types.ThinkingConfig(include_thoughts=False, thinking_budget=0)
        else:
            thinking_kwargs = {"include_thoughts": True}
            if thinking_budget is not None and str(thinking_budget).strip() != "":
                try:
                    thinking_kwargs["thinking_budget"] = int(thinking_budget)
                except (ValueError, TypeError):
                    pass
            if thinking_level is not None and str(thinking_level).strip() != "":
                level_str = str(thinking_level).strip().upper()
                level_map = {
                    "MINIMAL": types.ThinkingLevel.MINIMAL,
                    "LOW": types.ThinkingLevel.LOW,
                    "MEDIUM": types.ThinkingLevel.MEDIUM,
                    "HIGH": types.ThinkingLevel.HIGH,
                }
                if level_str in level_map:
                    thinking_kwargs["thinking_level"] = level_map[level_str]
            api_config_obj.thinking_config = types.ThinkingConfig(**thinking_kwargs)

        # 2. Safety Settings
        safety_settings = [
            types.SafetySetting(category=getattr(types.HarmCategory, cat, None), threshold=types.HarmBlockThreshold.BLOCK_NONE)
            for cat in [
                "HARM_CATEGORY_HARASSMENT",
                "HARM_CATEGORY_HATE_SPEECH",
                "HARM_CATEGORY_SEXUALLY_EXPLICIT",
                "HARM_CATEGORY_DANGEROUS_CONTENT",
                "HARM_CATEGORY_CIVIC_INTEGRITY"
            ]
        ]
        api_config_obj.safety_settings = [s for s in safety_settings if s.category is not None]

        # 3. Tools (Function Declarations, Google Search Grounding, Code Execution)
        tools_list = []
        if self.tool_schemas:
            tools_list.append(types.Tool(function_declarations=self.tool_schemas))
            logger.info(f"Providing function tools: {[t.name for t in self.tool_schemas]}")

        if config.get("enable_google_search") or config.get("web_search") or config.get("grounding"):
            tools_list.append(types.Tool(google_search=types.GoogleSearch()))
            logger.info("Enabling Google Search grounding tool.")

        if config.get("enable_code_execution"):
            tools_list.append(types.Tool(code_execution=types.ToolCodeExecution()))
            logger.info("Enabling Google Code Execution tool.")

        if tools_list:
            api_config_obj.tools = tools_list

        # 4. Structured Output Format (if specified)
        if config.get("response_mime_type"):
            api_config_obj.response_mime_type = config.get("response_mime_type")
        if config.get("response_schema"):
            api_config_obj.response_schema = config.get("response_schema")

        # --- Prepare Contents and System Instruction ---
        try:
            contents_for_api, system_instruction_text = self._prepare_google_contents(messages, instance)
            if system_instruction_text:
                api_config_obj.system_instruction = system_instruction_text
        except Exception as e:
            logger.error(f"Error preparing messages/config for Google API: {e}", exc_info=True)
            yield ("error", f"Failed to prepare request data: {e}")
            return

        if not contents_for_api:
            yield ("error", "No content to send.")
            return

        # --- API Call using self.client ---
        try:
            logger.info(f"Sending request to {model_name} using client.models.generate_content_stream...")
            stream = self.client.models.generate_content_stream(
                model=f'models/{model_name}' if not model_name.startswith('models/') else model_name,
                contents=contents_for_api,
                config=api_config_obj,
            )

            # --- Process Stream ---
            accumulated_text = ""
            accumulated_thoughts = ""
            accumulated_function_calls = []
            latest_thought_signature = None

            for chunk in stream:
                if stop_event.is_set():
                    yield ("stopped", accumulated_text)
                    return

                # Safety & Finish Reason Checks
                try:
                    if chunk.candidates:
                        candidate = chunk.candidates[0]
                        finish_reason = getattr(candidate, 'finish_reason', None)
                        if finish_reason and finish_reason.name not in ('STOP', 'MAX_TOKENS', 'UNSPECIFIED'):
                             if finish_reason.name == 'SAFETY':
                                 ratings = getattr(candidate, 'safety_ratings', [])
                                 details = ", ".join([f"{r.category.name}: {r.probability.name}" for r in ratings if hasattr(r, 'category')])
                                 logger.error(f"Content generation stopped for SAFETY. Details: {details}")
                                 yield ("error", f"Content stopped: SAFETY. {details}")
                                 return
                             elif finish_reason.name in ('RECITATION', 'BLOCKLIST', 'PROHIBITED_CONTENT', 'SPII'):
                                 logger.error(f"Content generation stopped. Reason: {finish_reason.name}")
                                 yield ("error", f"Content stopped: {finish_reason.name}")
                                 return
                except Exception as safety_e:
                    logger.warning(f"Safety check error: {safety_e}")

                # Extract Content Parts (Thoughts, Text, Executable Code, Tool Calls)
                if chunk.candidates and chunk.candidates[0].content and chunk.candidates[0].content.parts:
                    try:
                        for part in chunk.candidates[0].content.parts:
                            # Extract and track cryptographic thought_signature if present on any part
                            tsig = getattr(part, 'thought_signature', None)
                            if tsig:
                                if isinstance(tsig, bytes):
                                    latest_thought_signature = base64.b64encode(tsig).decode('ascii')
                                elif isinstance(tsig, str) and tsig.strip():
                                    latest_thought_signature = tsig

                            # A. Thought / Verification Reasoning Snippets
                            is_thought = getattr(part, 'thought', False)
                            if is_thought:
                                thought_text = getattr(part, 'text', '') or ''
                                if thought_text:
                                    accumulated_thoughts += thought_text
                                    yield ("thinking", thought_text)

                            # B. Regular Model Output Text
                            elif getattr(part, 'text', None):
                                chunk_text = part.text
                                accumulated_text += chunk_text
                                yield ("chunk", chunk_text)

                            # C. Executable Code Snippets (Google Code Execution Tool)
                            elif getattr(part, 'executable_code', None):
                                exec_code = part.executable_code
                                code_snippet = f"\n```python\n{exec_code.code}\n```\n"
                                accumulated_text += code_snippet
                                yield ("chunk", code_snippet)

                            # D. Code Execution Output
                            elif getattr(part, 'code_execution_result', None):
                                exec_res = part.code_execution_result
                                result_snippet = f"\n```output\n{exec_res.output}\n```\n"
                                accumulated_text += result_snippet
                                yield ("chunk", result_snippet)

                            # E. Function Calls
                            if getattr(part, 'function_call', None):
                                fc = part.function_call
                                args_dict = {}
                                try:
                                    if hasattr(fc.args, '_pb'):
                                        args_dict = json_format.MessageToDict(fc.args._pb)
                                    elif isinstance(fc.args, dict):
                                        args_dict = fc.args
                                    else:
                                        args_dict = dict(fc.args)
                                except Exception as args_e:
                                    logger.error(f"Args conversion error: {args_e}")
                                
                                # Extract cryptographic thought_signature specific to this part or turn
                                part_tsig = getattr(part, 'thought_signature', None)
                                tsig_encoded = None
                                if part_tsig:
                                    if isinstance(part_tsig, bytes):
                                        tsig_encoded = base64.b64encode(part_tsig).decode('ascii')
                                    elif isinstance(part_tsig, str) and part_tsig.strip():
                                        tsig_encoded = part_tsig
                                elif latest_thought_signature:
                                    tsig_encoded = latest_thought_signature

                                tool_call_info = {
                                    "id": f"gc_{fc.name}_{int(time.time()*1000)}_{len(accumulated_function_calls)}",
                                    "name": fc.name,
                                    "arguments": args_dict
                                }
                                if tsig_encoded:
                                    tool_call_info["thought_signature"] = tsig_encoded

                                accumulated_function_calls.append(tool_call_info)
                                logger.info(f"Accumulated tool call: {fc.name} (thought_signature present: {bool(tsig_encoded)})")
                    except Exception as parts_e:
                        logger.warning(f"Error processing chunk parts: {parts_e}")
                else:
                    # Fallback text extraction if parts not accessible directly
                    try:
                        if chunk.text:
                            accumulated_text += chunk.text
                            yield ("chunk", chunk.text)
                    except (ValueError, AttributeError):
                        pass

                # Extract Grounding Metadata (Google Search Citations)
                try:
                    if chunk.candidates and getattr(chunk.candidates[0], 'grounding_metadata', None):
                        gm = chunk.candidates[0].grounding_metadata
                        if getattr(gm, 'grounding_chunks', None):
                            sources = []
                            for gc in gm.grounding_chunks:
                                if hasattr(gc, 'web') and gc.web:
                                    sources.append(f"[{gc.web.title}]({gc.web.uri})")
                            if sources:
                                citation_str = "\n\n**Sources:**\n" + "\n".join(f"- {s}" for s in sources)
                                accumulated_text += citation_str
                                yield ("chunk", citation_str)
                except Exception as grounding_e:
                    logger.warning(f"Error processing grounding metadata: {grounding_e}")

            # --- End of Stream ---
            logger.info("Stream finished.")
            if accumulated_function_calls:
                yield ("tool_calls", {
                    "calls": accumulated_function_calls,
                    "text": accumulated_text,
                    "thought_signature": latest_thought_signature
                })
            else:
                yield ("finish", accumulated_text)

        except Exception as e:
            logger.error(f"Google API error during generate_content call: {e}", exc_info=True)
            yield ("error", f"Google API error: {str(e)}")
        finally:
            logger.info("GoogleClient send_message_stream_yield finished.")