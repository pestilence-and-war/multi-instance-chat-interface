# find_best_tool.py
# This is the "Proxy" tool with dynamic tool registration for cloud models.

import sys
import os
import logging

# We need to add the parent directory to the path so we can import from 'tool_vdb'
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Import the query logic from tool_vdb
from tool_vdb.query_tools import find_similar_tools

logger = logging.getLogger(__name__)

def search_for_tool(user_query: str, instance=None) -> list | dict:
    """
    Finds the most relevant tool to answer a user's request, and automatically registers and enables it for cloud model sessions.

    Use this function when you need to find a capability to perform a specific task
    like reading a file, running code, or fetching web content. The input should
    be a short, direct command or description of the needed action.

    @param user_query (string): A concise description of the task to perform. Required.

    Returns:
        dict or list: The specifications of the most relevant tools and confirmation of which tools were registered and enabled.
    """
    results = find_similar_tools(user_query)
    if not results:
        return [{"message": f"No matching tools found in vector database for query: '{user_query}'."}]

    # Only perform dynamic tool registration for cloud models (non-Ollama instances)
    if instance and hasattr(instance, 'register_tool'):
        api_client_class_name = getattr(instance, 'api_client_class_name', None)
        is_cloud_model = api_client_class_name != "OllamaClient"

        if is_cloud_model:
            # Ensure module map is built
            if hasattr(instance, 'tool_manager') and hasattr(instance.tool_manager, 'tool_module_map'):
                if not instance.tool_manager.tool_module_map:
                    instance.tool_manager.build_module_map()

            enabled_tools = []
            for item in results:
                tool_name = None
                if isinstance(item, dict):
                    if "name" in item:
                        tool_name = item["name"]
                    elif "function" in item and isinstance(item["function"], dict):
                        tool_name = item["function"].get("name")

                if tool_name:
                    module_path = instance.tool_manager.tool_module_map.get(tool_name)
                    if not module_path:
                        potential_path = f"my_tools.{tool_name}"
                        instance.tool_manager.tool_module_map[tool_name] = potential_path
                        module_path = potential_path

                    try:
                        success = instance.register_tool(
                            name=tool_name,
                            module_path=module_path,
                            function_name=tool_name
                        )
                        if success:
                            enabled_tools.append(tool_name)
                    except Exception as e:
                        logger.error(f"Failed to auto-register discovered tool '{tool_name}': {e}")

            return {
                "discovered_tools": results,
                "enabled_tools": enabled_tools,
                "message": (
                    f"Found {len(results)} relevant tool(s). Successfully registered and enabled "
                    f"{len(enabled_tools)} tool(s) for your active session: {', '.join(enabled_tools)}. "
                    "You can now call these tools directly in subsequent turns."
                    if enabled_tools else
                    f"Found {len(results)} relevant tool(s), but none could be registered."
                )
            }

    return results

