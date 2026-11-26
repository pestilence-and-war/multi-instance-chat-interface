# api_clients/openrouter_client.py
import requests
import json
import threading
import time
import os
import re
import base64
import logging
import httpx
from openai import OpenAI, APIError, APIConnectionError, RateLimitError, APITimeoutError
from .base_client import BaseApiClient
from typing import List, Dict, Any, Tuple, Generator, Callable, Optional

logger = logging.getLogger(__name__)


class OpenRouterClient(BaseApiClient):
    """
    Production-grade OpenRouter API client supporting:
    - Zhipu AI GLM 5.3 Flash ('z-ai/glm-5.3-flash') and frontier reasoning models
    - Unified 'reasoning' parameter and real-time streaming thinking tokens (delta.reasoning, delta.reasoning_content, <think> tags)
    - Full multimodal input: Images, PDFs, Documents, Audio, Video, and Code/Text files
    - OpenAI-compatible tool/function calling with streaming chunk aggregation & execution
    - OpenRouter server tools ('openrouter:web_search')
    - Structured JSON outputs ('response_format')
    - Advanced provider routing, model fallback chains, and context transforms
    """
    BASE_URL = "https://openrouter.ai/api/v1"

    DEFAULT_MODELS = [
        "z-ai/glm-5.3-flash",
        "z-ai/glm-5",
        "z-ai/glm-4.7-flash",
        "google/gemini-2.5-flash",
        "google/gemini-2.5-pro",
        "anthropic/claude-3.5-sonnet",
        "deepseek/deepseek-r1",
        "openai/gpt-4o",
        "meta-llama/llama-3.3-70b-instruct",
        "qwen/qwen-2.5-coder-32b-instruct",
        "mistralai/mistral-large-2411",
    ]

    def __init__(self, api_key: str):
        super().__init__(api_key)
        self.openai_client = None
        self.initialization_error = None
        try:
            timeout_config = httpx.Timeout(timeout=90.0, connect=10.0, read=30.0, write=10.0)
            self.openai_client = OpenAI(
                base_url=self.BASE_URL,
                api_key=self.api_key,
                default_headers={
                    "HTTP-Referer": os.getenv("APP_REFERER", "http://localhost:5000"),
                    "X-Title": os.getenv("APP_TITLE", "WebMultiChat"),
                },
                timeout=timeout_config,
            )
            logger.info("OpenRouterClient initialized successfully with OpenAI SDK.")
        except Exception as e:
            logger.error(f"Failed to initialize OpenAI client for OpenRouter: {e}", exc_info=True)
            self.initialization_error = str(e)

    def _check_connection(self) -> bool:
        """Lightweight check to verify OpenRouter client connectivity."""
        if not self.openai_client:
            self.initialization_error = "OpenAI client for OpenRouter not created."
            return False
        try:
            self.openai_client.models.list()
            self.initialization_error = None
            return True
        except Exception as e:
            logger.warning(f"OpenRouter connection check failed: {e}")
            return False

    def format_tool_schema(self, name: str, description: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Formats tool metadata into standard OpenAI/OpenRouter function schema.
        """
        if not description:
            logger.warning(f"Tool '{name}' provided to OpenRouterClient has no description.")
        
        params = parameters or {"type": "object", "properties": {}}
        if not params.get("type"):
            params["type"] = "object"
        if "properties" not in params:
            params["properties"] = {}

        return {
            "name": name,
            "description": description or f"Tool named {name}",
            "parameters": params
        }

    def get_available_models(self) -> List[str]:
        """
        Fetches live models from OpenRouter /models endpoint.
        Returns a sorted list of model slugs, falling back to DEFAULT_MODELS if unavailable.
        """
        models_url = f"{self.BASE_URL}/models"
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            response = requests.get(models_url, headers=headers, timeout=12)
            response.raise_for_status()
            data = response.json()

            model_ids = []
            if "data" in data and isinstance(data["data"], list):
                for model_info in data["data"]:
                    m_id = model_info.get("id")
                    if m_id:
                        model_ids.append(m_id)

            if model_ids:
                # Prioritize default recommended models at the top
                unique_fetched = set(model_ids)
                top_models = [m for m in self.DEFAULT_MODELS if m in unique_fetched]
                remaining_models = sorted(list(unique_fetched - set(top_models)))
                full_list = top_models + remaining_models
                logger.info(f"Fetched {len(full_list)} models from OpenRouter API.")
                return full_list

        except Exception as e:
            logger.warning(f"Could not fetch models dynamically from OpenRouter API: {e}. Using fallback defaults.")

        return list(self.DEFAULT_MODELS)

    def _prepare_multimodal_message_parts(self, role: str, content: Optional[str], files_data: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Converts text and attachments (images, PDFs, documents, audio, video) into
        OpenRouter multimodal message content parts.
        """
        content_parts: List[Dict[str, Any]] = []

        # 1. Text Content
        if content:
            content_parts.append({"type": "text", "text": str(content)})

        # 2. File Attachments
        if files_data and role == "user":
            for file_info in files_data:
                file_path = file_info.get("path")
                mimetype = file_info.get("mimetype", "").lower()
                filename = file_info.get("filename", os.path.basename(file_path) if file_path else "attachment")

                if not file_path or not os.path.exists(file_path):
                    logger.warning(f"Attachment file not found: {file_path}")
                    continue

                try:
                    with open(file_path, "rb") as f:
                        raw_bytes = f.read()
                    b64_encoded = base64.b64encode(raw_bytes).decode("utf-8")

                    # Image formats
                    if "image" in mimetype or filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")):
                        if not mimetype:
                            ext = filename.lower().split(".")[-1]
                            mimetype = f"image/{ext if ext != 'jpg' else 'jpeg'}"
                        content_parts.append({
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mimetype};base64,{b64_encoded}"
                            }
                        })
                        logger.info(f"Attached image '{filename}' ({mimetype}) to OpenRouter message.")

                    # PDF and Document formats (native OpenRouter 'file' content type)
                    elif "pdf" in mimetype or filename.lower().endswith(".pdf"):
                        content_parts.append({
                            "type": "file",
                            "file": {
                                "filename": filename,
                                "file_data": f"data:application/pdf;base64,{b64_encoded}"
                            }
                        })
                        logger.info(f"Attached PDF document '{filename}' to OpenRouter message.")

                    # Audio formats
                    elif "audio" in mimetype or filename.lower().endswith((".mp3", ".wav", ".ogg", ".flac", ".m4a")):
                        audio_format = "wav"
                        for fmt in ["mp3", "wav", "ogg", "flac", "m4a"]:
                            if fmt in mimetype or filename.lower().endswith(f".{fmt}"):
                                audio_format = fmt
                                break
                        content_parts.append({
                            "type": "input_audio",
                            "input_audio": {
                                "data": b64_encoded,
                                "format": audio_format
                            }
                        })
                        logger.info(f"Attached audio '{filename}' ({audio_format}) to OpenRouter message.")

                    # Video formats
                    elif "video" in mimetype or filename.lower().endswith((".mp4", ".webm", ".mov")):
                        vid_mime = mimetype or "video/mp4"
                        content_parts.append({
                            "type": "video_url",
                            "video_url": {
                                "url": f"data:{vid_mime};base64,{b64_encoded}"
                            }
                        })
                        logger.info(f"Attached video '{filename}' ({vid_mime}) to OpenRouter message.")

                    # Plain text / Code files
                    elif mimetype.startswith("text/") or filename.lower().endswith((".txt", ".py", ".js", ".json", ".md", ".csv", ".html", ".css", ".ts")):
                        try:
                            text_content = raw_bytes.decode("utf-8", errors="replace")
                            content_parts.append({
                                "type": "text",
                                "text": f"\n--- File: {filename} ---\n{text_content}\n--- End File ---"
                            })
                            logger.info(f"Embedded text file '{filename}' into message.")
                        except Exception as e:
                            logger.warning(f"Could not decode text file {filename}: {e}")

                    # Fallback generic document as OpenRouter 'file'
                    else:
                        content_parts.append({
                            "type": "file",
                            "file": {
                                "filename": filename,
                                "file_data": f"data:{mimetype or 'application/octet-stream'};base64,{b64_encoded}"
                            }
                        })
                        logger.info(f"Attached generic file '{filename}' to OpenRouter message.")

                except Exception as e:
                    logger.error(f"Error reading attachment file {file_path}: {e}", exc_info=True)

        return content_parts

    def _build_api_messages(self, messages: List[Dict[str, Any]], instance=None) -> List[Dict[str, Any]]:
        """
        Builds the OpenAI/OpenRouter compliant message list from chat history.
        """
        api_messages = []

        for i, msg in enumerate(messages):
            role = msg.get("role")
            content = msg.get("content")
            thoughts = msg.get("thoughts")
            files_data = msg.get("files") or []

            # Handle uploaded files for latest user turn if stored on instance
            if role == "user" and i == len(messages) - 1 and instance and hasattr(instance, '_latest_uploaded_files'):
                instance_files = getattr(instance, '_latest_uploaded_files', [])
                if instance_files:
                    files_data = instance_files
                    setattr(instance, '_latest_uploaded_files', [])

            if role == "user":
                parts = self._prepare_multimodal_message_parts("user", content, files_data)
                if len(parts) == 1 and parts[0]["type"] == "text":
                    api_messages.append({"role": "user", "content": parts[0]["text"]})
                elif parts:
                    api_messages.append({"role": "user", "content": parts})
                elif content:
                    api_messages.append({"role": "user", "content": str(content)})

            elif role == "system":
                if content:
                    api_messages.append({"role": "system", "content": str(content)})

            elif role in ("assistant", "model"):
                assistant_msg: Dict[str, Any] = {"role": "assistant"}
                if content:
                    assistant_msg["content"] = str(content)
                elif not msg.get("tool_calls"):
                    assistant_msg["content"] = ""

                # Preserve reasoning / thoughts in assistant turn history
                if thoughts:
                    assistant_msg["reasoning"] = str(thoughts)

                # Format tool calls
                if msg.get("tool_calls"):
                    formatted_tool_calls = []
                    for tc in msg["tool_calls"]:
                        args_for_api = tc.get("arguments", {})
                        if isinstance(args_for_api, dict):
                            args_for_api = json.dumps(args_for_api)
                        
                        formatted_tool_calls.append({
                            "id": tc.get("id") or f"call_{int(os.times()[4]*1000)}",
                            "type": "function",
                            "function": {
                                "name": tc.get("name"),
                                "arguments": args_for_api
                            }
                        })
                    assistant_msg["tool_calls"] = formatted_tool_calls

                if "content" in assistant_msg or "tool_calls" in assistant_msg:
                    api_messages.append(assistant_msg)

            elif role == "tool":
                api_messages.append({
                    "role": "tool",
                    "tool_call_id": msg.get("tool_call_id", f"call_{msg.get('name', 'tool')}"),
                    "name": msg.get("name"),
                    "content": str(content) if content is not None else ""
                })

            else:
                logger.warning(f"Skipping unrecognized role for OpenRouter: {role}")

        return api_messages

    def send_message_stream_yield(self,
                                messages: List[Dict[str, Any]],
                                config: Dict[str, Any],
                                stop_event: threading.Event,
                                instance=None
                                ) -> Generator[Tuple[str, Any], None, None]:
        """
        Sends messages to OpenRouter via streaming completions.
        Yields ('type', content) tuples:
        - ('chunk', text_content)
        - ('thinking', thought_content)
        - ('tool_calls', {'calls': [...], 'text': '...', 'thought_signature': '...'})
        - ('finish', final_text)
        - ('stopped', final_text)
        - ('error', error_message)
        """
        if not self.openai_client or self.initialization_error:
            error_msg = self.initialization_error or "OpenRouter client not initialized."
            logger.error(f"OpenRouter send_message_stream_yield error: {error_msg}")
            yield ("error", f"Client Error: {error_msg}")
            return

        model_name = config.get("model") or "z-ai/glm-5.3-flash"

        # 1. Prepare Tools (Python tool schemas + OpenRouter server tools)
        openai_tools = []
        if self.tool_schemas:
            for schema in self.tool_schemas:
                openai_tools.append({"type": "function", "function": schema})

        # Add OpenRouter web search server tool if grounding/web search is enabled
        if config.get("web_search") or config.get("enable_google_search") or config.get("grounding"):
            openai_tools.append({
                "type": "openrouter:web_search",
                "parameters": {
                    "engine": "auto",
                    "max_results": 5
                }
            })
            logger.info("Enabling OpenRouter 'openrouter:web_search' server tool.")

        # 2. Prepare Messages
        try:
            api_messages = self._build_api_messages(messages, instance)
        except Exception as e:
            logger.error(f"Error preparing messages for OpenRouter: {e}", exc_info=True)
            yield ("error", f"Message preparation failed: {e}")
            return

        if not api_messages and not openai_tools:
            yield ("error", "No messages or tools to send.")
            return

        # 3. Prepare OpenRouter Advanced Configuration & extra_body
        extra_body: Dict[str, Any] = {}

        # Unified Reasoning Parameter (for GLM 5.3 Flash, DeepSeek R1, Qwen, etc.)
        thinking_param = config.get("thinking")
        thinking_level = config.get("thinking_level")
        thinking_budget = config.get("thinking_budget")

        if thinking_param is False:
            extra_body["reasoning"] = {"exclude": True}
        else:
            reasoning_dict: Dict[str, Any] = {}
            if thinking_level:
                # Valid effort values: minimal, low, medium, high, max
                lvl = str(thinking_level).strip().lower()
                if lvl in ["minimal", "low", "medium", "high", "max"]:
                    reasoning_dict["effort"] = lvl
                else:
                    reasoning_dict["effort"] = "high"
            else:
                reasoning_dict["effort"] = "high"

            if thinking_budget:
                try:
                    budget_val = int(thinking_budget)
                    if budget_val > 0:
                        reasoning_dict["max_tokens"] = budget_val
                except (ValueError, TypeError):
                    pass

            extra_body["reasoning"] = reasoning_dict

        # Fallback Model Chain
        if config.get("fallback_models") or config.get("models"):
            fallbacks = config.get("fallback_models") or config.get("models")
            if isinstance(fallbacks, list):
                extra_body["models"] = [model_name] + [m for m in fallbacks if m != model_name]

        # Provider Preferences (routing / data privacy / quantizations)
        if config.get("provider") or config.get("provider_preferences"):
            extra_body["provider"] = config.get("provider") or config.get("provider_preferences")

        # Context Transforms (e.g. middle-out compression for massive context)
        if config.get("transforms"):
            extra_body["transforms"] = config.get("transforms")

        # Structured Output Format (JSON Schema / JSON Mode)
        response_format = None
        if config.get("response_schema"):
            schema_data = config.get("response_schema")
            response_format = {
                "type": "json_schema",
                "json_schema": {
                    "name": "response_schema",
                    "strict": True,
                    "schema": schema_data
                }
            }
        elif config.get("response_format") == "json_object" or config.get("json_mode"):
            response_format = {"type": "json_object"}

        # Request parameters dict for chat.completions.create
        create_kwargs: Dict[str, Any] = {
            "model": model_name,
            "messages": api_messages,
            "stream": True,
            "temperature": float(config.get("temperature", 0.7)),
            "top_p": float(config.get("top_p", 0.95)),
        }

        if openai_tools:
            create_kwargs["tools"] = openai_tools
            create_kwargs["tool_choice"] = config.get("tool_choice", "auto")

        if response_format:
            create_kwargs["response_format"] = response_format

        if config.get("max_tokens"):
            create_kwargs["max_tokens"] = int(config.get("max_tokens"))

        if extra_body:
            create_kwargs["extra_body"] = extra_body

        # 4. Stream Execution Loop with Auto-Retry
        max_retries = 2
        for attempt in range(max_retries + 1):
            if stop_event.is_set():
                logger.info("Stop event detected before OpenRouter stream.")
                yield ("stopped", "")
                return

            accumulated_text = ""
            accumulated_thought = ""
            current_tool_calls_agg: Dict[int, Dict[str, Any]] = {}
            in_think_tag = False
            think_tag_buffer = ""
            received_any_chunk = False

            try:
                if attempt > 0:
                    logger.info(f"Retrying OpenRouter stream for model '{model_name}' (attempt {attempt + 1}/{max_retries + 1})...")
                else:
                    logger.info(f"Initiating OpenRouter stream for model '{model_name}' (tools: {len(openai_tools)}).")

                stream = self.openai_client.chat.completions.create(**create_kwargs)

                for chunk in stream:
                    received_any_chunk = True
                    if stop_event.is_set():
                        logger.info("Stop event detected during OpenRouter stream.")
                        yield ("stopped", accumulated_text)
                        return

                    if not chunk.choices or len(chunk.choices) == 0:
                        continue

                    choice = chunk.choices[0]
                    delta = choice.delta
                    finish_reason = choice.finish_reason

                    if delta:
                        # A. Stream Reasoning / Thinking Process
                        reasoning_chunk = getattr(delta, "reasoning", None) or getattr(delta, "reasoning_content", None) or getattr(delta, "thought", None)
                        if reasoning_chunk:
                            accumulated_thought += reasoning_chunk
                            yield ("thinking", reasoning_chunk)

                        # B. Stream Main Content (with embedded <think>...</think> detection)
                        if delta.content:
                            content_chunk = delta.content

                            # Handle raw <think> tags if model emits them directly in content stream
                            if "<think>" in content_chunk or in_think_tag:
                                full_chunk = think_tag_buffer + content_chunk
                                think_tag_buffer = ""

                                while full_chunk:
                                    if not in_think_tag:
                                        if "<think>" in full_chunk:
                                            before, after = full_chunk.split("<think>", 1)
                                            if before:
                                                accumulated_text += before
                                                yield ("chunk", before)
                                            in_think_tag = True
                                            full_chunk = after
                                        else:
                                            accumulated_text += full_chunk
                                            yield ("chunk", full_chunk)
                                            full_chunk = ""
                                    else:
                                        if "</think>" in full_chunk:
                                            thought_part, text_part = full_chunk.split("</think>", 1)
                                            if thought_part:
                                                accumulated_thought += thought_part
                                                yield ("thinking", thought_part)
                                            in_think_tag = False
                                            full_chunk = text_part
                                        else:
                                            accumulated_thought += full_chunk
                                            yield ("thinking", full_chunk)
                                            full_chunk = ""
                            else:
                                accumulated_text += content_chunk
                                yield ("chunk", content_chunk)

                        # C. Stream Tool Calls
                        if delta.tool_calls:
                            for tc_chunk in delta.tool_calls:
                                idx = tc_chunk.index if hasattr(tc_chunk, 'index') and tc_chunk.index is not None else 0

                                if idx not in current_tool_calls_agg:
                                    current_tool_calls_agg[idx] = {
                                        "id": getattr(tc_chunk, "id", None) or f"call_{idx}_{int(os.times()[4]*1000)}",
                                        "type": getattr(tc_chunk, "type", "function") or "function",
                                        "function": {
                                            "name": tc_chunk.function.name if tc_chunk.function and tc_chunk.function.name else "",
                                            "arguments": tc_chunk.function.arguments if tc_chunk.function and tc_chunk.function.arguments else ""
                                        }
                                    }
                                else:
                                    agg = current_tool_calls_agg[idx]
                                    if getattr(tc_chunk, "id", None):
                                        agg["id"] = tc_chunk.id
                                    if tc_chunk.function:
                                        if tc_chunk.function.name:
                                            agg["function"]["name"] = tc_chunk.function.name
                                        if tc_chunk.function.arguments:
                                            agg["function"]["arguments"] += tc_chunk.function.arguments

                    # D. Check Finish Conditions
                    if finish_reason:
                        logger.info(f"OpenRouter stream ended. Finish reason: '{finish_reason}'")

                        # If tool calls were accumulated (even if finish_reason was 'stop' or 'tool_calls')
                        if current_tool_calls_agg and (finish_reason == "tool_calls" or finish_reason == "stop"):
                            final_tool_calls = []
                            for _, tool_agg in sorted(current_tool_calls_agg.items()):
                                name = tool_agg["function"].get("name", "")
                                raw_args = tool_agg["function"].get("arguments", "{}")

                                try:
                                    parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                                except json.JSONDecodeError:
                                    logger.warning(f"Failed to parse tool arguments for {name}: {raw_args}")
                                    parsed_args = {"raw_arguments": raw_args}

                                final_tool_calls.append({
                                    "id": tool_agg["id"],
                                    "type": tool_agg.get("type", "function"),
                                    "name": name,
                                    "arguments": parsed_args
                                })

                            yield ("tool_calls", {
                                "calls": final_tool_calls,
                                "text": accumulated_text,
                                "thoughts": accumulated_thought
                            })
                            return

                        elif finish_reason == "stop":
                            yield ("finish", accumulated_text)
                            return

                        elif finish_reason == "length":
                            logger.warning("OpenRouter generation reached max context length / tokens.")
                            yield ("finish", accumulated_text + "\n\n[Warning: Maximum token limit reached.]")
                            return

                        elif finish_reason == "content_filter":
                            yield ("error", "Generation was flagged or filtered by content safety guardrails.")
                            return

                        else:
                            yield ("finish", accumulated_text)
                            return

                # Fallback if stream ended without explicit finish_reason
                if current_tool_calls_agg:
                    final_tool_calls = []
                    for _, tool_agg in sorted(current_tool_calls_agg.items()):
                        raw_args = tool_agg["function"].get("arguments", "{}")
                        try:
                            parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                        except Exception:
                            parsed_args = {"raw_arguments": raw_args}
                        final_tool_calls.append({
                            "id": tool_agg["id"],
                            "type": tool_agg.get("type", "function"),
                            "name": tool_agg["function"].get("name", ""),
                            "arguments": parsed_args
                        })
                    yield ("tool_calls", {"calls": final_tool_calls, "text": accumulated_text, "thoughts": accumulated_thought})
                    return
                else:
                    yield ("finish", accumulated_text)
                    return

            except (APITimeoutError, APIConnectionError) as e:
                if stop_event.is_set():
                    yield ("stopped", accumulated_text)
                    return
                if attempt < max_retries:
                    backoff = 2 * (attempt + 1)
                    logger.warning(f"OpenRouter connection/timeout error (attempt {attempt + 1}/{max_retries + 1}): {e}. Retrying in {backoff}s...")
                    time.sleep(backoff)
                    continue
                logger.error(f"OpenRouter stream timed out or connection failed after {attempt + 1} attempts: {e}")
                yield ("error", f"OpenRouter Connection/Timeout Error: {e}")
                return

            except RateLimitError as e:
                if stop_event.is_set():
                    yield ("stopped", accumulated_text)
                    return
                if attempt < max_retries:
                    backoff = 3 * (attempt + 1)
                    logger.warning(f"OpenRouter Rate Limit (attempt {attempt + 1}/{max_retries + 1}). Retrying in {backoff}s...")
                    time.sleep(backoff)
                    continue
                logger.error(f"OpenRouter Rate Limit Error: {e}", exc_info=True)
                yield ("error", "OpenRouter rate limit or credit quota exceeded. Please check your OpenRouter account balance.")
                return

            except APIError as e:
                if stop_event.is_set():
                    yield ("stopped", accumulated_text)
                    return
                # Check for transient server gateway errors: 502, 503, 504, 524, 429
                is_transient = hasattr(e, 'status_code') and (e.status_code in (502, 503, 504, 524, 429) or e.status_code is None)
                if is_transient and attempt < max_retries:
                    backoff = 2 * (attempt + 1)
                    logger.warning(f"OpenRouter transient API error {getattr(e, 'status_code', 'unknown')} (attempt {attempt + 1}/{max_retries + 1}): {e.message}. Retrying in {backoff}s...")
                    time.sleep(backoff)
                    continue
                logger.error(f"OpenRouter API Error: {getattr(e, 'status_code', 'unknown')} - {e.message}", exc_info=True)
                yield ("error", f"OpenRouter API Error ({getattr(e, 'status_code', 'unknown')}): {e.message}")
                return

            except Exception as e:
                logger.error(f"Unexpected error during OpenRouter stream: {e}", exc_info=True)
                yield ("error", f"Stream Error: {type(e).__name__} - {e}")
                return

            finally:
                logger.info("OpenRouter stream iteration completed.")