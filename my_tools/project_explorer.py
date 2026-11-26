# my_tools/project_explorer.py

import importlib
import inspect
import json
import os
from typing import Optional

from my_tools.codebase_manager import _CodebaseManager
from my_tools.path_security import (
    EXCLUDED_DIRS,
    _get_project_root,
    _resolve_and_validate_path,
)


def _walk_workspace(root_dir: str, start_dir: Optional[str] = None, max_depth: Optional[int] = None):
    """Walks the workspace skipping excluded/noisy directories and yields (dirs_rel, files_rel)."""
    safe_root = os.path.realpath(root_dir)
    walk_root = os.path.realpath(start_dir) if start_dir else safe_root
    base_depth = walk_root.rstrip(os.sep).count(os.sep)

    dir_paths = []
    file_paths = []

    for subdir, dirs, files_in_dir in os.walk(walk_root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS)
        current_depth = subdir.rstrip(os.sep).count(os.sep) - base_depth
        if max_depth is not None and current_depth >= max_depth:
            dirs[:] = []

        rel_subdir = os.path.relpath(subdir, safe_root).replace("\\", "/")
        if rel_subdir != ".":
            dir_paths.append(f"{rel_subdir}/")

        for fname in sorted(files_in_dir):
            full_fp = os.path.join(subdir, fname)
            rel_fp = os.path.relpath(full_fp, safe_root).replace("\\", "/")
            file_paths.append(rel_fp)

    return dir_paths, file_paths


# --- Public Tool Functions ---

def get_directory_tree(max_depth: Optional[int] = None) -> str:
    """
    (Low-Cost) Lists files and directories in the project workspace in a sorted tree-like list.
    Always reflects live disk contents (skipping venv, .git, node_modules, __pycache__).

    @param max_depth (integer): Optional maximum directory depth to traverse.
    """
    project_root = _get_project_root()
    if project_root and os.path.isdir(project_root):
        dirs, files = _walk_workspace(project_root, max_depth=max_depth)
        tree = sorted(dirs + files)
        return json.dumps({"directory_tree": tree, "status": "success"}, indent=2)

    manager = _CodebaseManager()
    cursor = manager._execute_read_query("SELECT path FROM files UNION SELECT path FROM directories ORDER BY path ASC;")
    if cursor:
        tree = [row["path"] for row in cursor.fetchall()]
        return json.dumps({"directory_tree": tree, "status": "success"}, indent=2)

    return json.dumps({"error": "Project root is not configured and database is unavailable.", "status": "error_db_query"}, indent=2)


def list_files(directory_path: Optional[str] = None) -> str:
    """
    (Low-Cost) Lists all files in the workspace, optionally filtering by a specific subdirectory.
    Returns project-relative paths (e.g., 'folder/file.txt').

    @param directory_path (string): Optional project-relative subdirectory to filter by (e.g., "src/").
    """
    target = directory_path.strip() if directory_path else "."
    project_root, full_dir, rel_dir, err = _resolve_and_validate_path(target)
    if err:
        return json.dumps({"directory_path": directory_path, "error": err, "status": "error"}, indent=2)

    if project_root and full_dir:
        if not os.path.exists(full_dir):
            return json.dumps({"directory_path": directory_path, "files": [], "status": "success"}, indent=2)
        if not os.path.isdir(full_dir):
            return json.dumps({"directory_path": directory_path, "error": f"Path is not a directory: {directory_path}", "status": "error"}, indent=2)
        _, files = _walk_workspace(project_root, start_dir=full_dir)
        return json.dumps({"directory_path": rel_dir if directory_path else None, "files": files, "status": "success"}, indent=2)

    return json.dumps({"error": "Could not resolve project workspace.", "status": "error_db_query"}, indent=2)


def get_project_summary() -> str:
    """
    (Low-Cost) Provides a high-level summary of the project, including file counts by type and total lines of code.
    """
    project_root = _get_project_root()
    if project_root and os.path.isdir(project_root):
        _, files = _walk_workspace(project_root)
        summary = {
            "total_files": len(files),
            "total_lines": 0,
            "python_files": 0,
            "html_files": 0,
            "css_files": 0,
            "javascript_files": 0,
            "json_files": 0,
            "text_files": 0,
            "other_files": 0,
        }
        ext_map = {
            ".py": "python_files",
            ".html": "html_files",
            ".htm": "html_files",
            ".css": "css_files",
            ".js": "javascript_files",
            ".mjs": "javascript_files",
            ".json": "json_files",
            ".txt": "text_files",
            ".md": "text_files",
        }
        for rel_fp in files:
            ext = os.path.splitext(rel_fp)[1].lower()
            bucket = ext_map.get(ext, "other_files")
            summary[bucket] += 1
            full_fp = os.path.join(project_root, *rel_fp.split("/"))
            try:
                if os.path.getsize(full_fp) <= 1024 * 1024:
                    with open(full_fp, "rb") as fb:
                        if b"\x00" not in fb.read(2048):
                            fb.seek(0)
                            summary["total_lines"] += sum(1 for _ in fb)
            except OSError:
                pass
        return json.dumps({"summary": summary, "status": "success"}, indent=2)

    manager = _CodebaseManager()
    query = """
        SELECT
            COUNT(*) as total_files,
            SUM(CASE WHEN end_lineno IS NOT NULL THEN end_lineno ELSE 0 END) as total_lines,
            SUM(CASE WHEN type = 'python' THEN 1 ELSE 0 END) as python_files,
            SUM(CASE WHEN type = 'html' THEN 1 ELSE 0 END) as html_files,
            SUM(CASE WHEN type = 'css' THEN 1 ELSE 0 END) as css_files,
            SUM(CASE WHEN type = 'javascript' THEN 1 ELSE 0 END) as javascript_files,
            SUM(CASE WHEN type = 'json' THEN 1 ELSE 0 END) as json_files,
            SUM(CASE WHEN type = 'text' THEN 1 ELSE 0 END) as text_files,
            SUM(CASE WHEN type IS NULL THEN 1 ELSE 0 END) as other_files
        FROM files;
    """
    cursor = manager._execute_read_query(query)
    if not cursor:
        return json.dumps({"error": "Failed to query project summary.", "status": "error_db_query"}, indent=2)

    row = cursor.fetchone()
    summary_data = dict(row) if row else {}
    return json.dumps({"summary": summary_data, "status": "success"}, indent=2)


def get_current_project_root() -> str:
    """
    (Low-Cost) Returns the absolute path of the current project's root directory.
    This path is determined by the CODEBASE_DB_PATH environment variable.
    """
    try:
        root_path = _get_project_root()
        return json.dumps({"status": "success", "project_root": root_path})
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Failed to get project root: {e}"})


def list_available_tools() -> str:
    """
    (Low-Cost) Returns a list of all tools available in the system library.
    Each tool includes a name and a brief description of its purpose.
    Use this to identify which tools to assign to a new persona.
    """
    tools_list = []
    tools_dir = os.path.dirname(os.path.abspath(__file__))

    if not os.path.isdir(tools_dir):
        return json.dumps({"status": "error", "message": f"Directory '{tools_dir}' not found."})

    for filename in sorted(os.listdir(tools_dir)):
        if filename.endswith(".py") and not filename.startswith("__"):
            module_name = filename[:-3]
            module_path = f"my_tools.{module_name}"
            try:
                module = importlib.import_module(module_path)
                for name, func in inspect.getmembers(module, inspect.isfunction):
                    if not name.startswith("_") and func.__module__ == module.__name__:
                        doc = inspect.getdoc(func)
                        description = doc.split("\n")[0] if doc else "No description available."
                        tools_list.append({
                            "name": name,
                            "description": description,
                            "module": module_path,
                        })
            except Exception:
                continue

    return json.dumps({
        "status": "success",
        "total_tools": len(tools_list),
        "available_tools": tools_list,
    }, indent=2)
