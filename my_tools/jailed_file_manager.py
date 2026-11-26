# my_tools/jailed_file_manager.py (Python-Native & Cross-Platform)

import json
import os
import shutil
from typing import Optional

from my_tools.code_editor import (
    _sync_db_after_file_creation,
    _sync_db_after_file_delete,
    _sync_db_after_file_move,
)
from my_tools.codebase_manager import _CodebaseManager
from my_tools.path_security import _resolve_and_validate_path


def _is_binary_bytes(sample: bytes) -> bool:
    return b"\x00" in sample


# --- Public Tool Functions ---

def jailed_create_directory(path: str) -> str:
    """(Low-Cost) Safely creates a new directory within the sandboxed project workspace.
    Uses Python's native os module to ensure cross-platform compatibility.

    @param path (string): The project-relative path for the new directory. REQUIRED.
    """
    _, full_path, rel_path, err = _resolve_and_validate_path(path)
    if err or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or f'Invalid path "{path}".'}, indent=2)

    try:
        os.makedirs(full_path, exist_ok=True)

        manager = _CodebaseManager()
        if not manager.db_exists():
            db_sync = {"status": "skipped", "message": "Project database not initialized."}
        elif rel_path == ".":
            db_sync = {"status": "skipped", "message": "Workspace root does not require a directory entry."}
        else:
            db_path_str = rel_path.strip("/") + "/"
            cursor = manager._execute_write_query("INSERT OR IGNORE INTO directories (path) VALUES (?)", (db_path_str,))
            db_sync = {
                "status": "success" if cursor else "error",
                "message": "Directory registered in database." if cursor else "Failed to register directory in database.",
            }

        return json.dumps({
            "status": "success",
            "message": f"Directory created: {rel_path}",
            "database_sync_status": db_sync,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error creating directory: {e}"}, indent=2)


def jailed_delete_directory(path: str) -> str:
    """
    (High-Risk) Safely deletes a directory and all its contents within the workspace.

    @param path (string): The project-relative path of the directory to delete. REQUIRED.
    """
    project_root, full_path, rel_path, err = _resolve_and_validate_path(path)
    if err or not full_path or not rel_path or not project_root:
        return json.dumps({"status": "error", "message": err or f'Invalid path "{path}".'}, indent=2)

    if os.path.realpath(full_path) == os.path.realpath(project_root):
        return json.dumps({"status": "error", "message": "Security Error: Cannot delete the project root directory itself."}, indent=2)

    if not os.path.exists(full_path):
        return json.dumps({"status": "error", "message": f"Directory not found: {path}"}, indent=2)
    if not os.path.isdir(full_path):
        return json.dumps({"status": "error", "message": f"Path is not a directory: {path}"}, indent=2)

    try:
        shutil.rmtree(full_path)

        manager = _CodebaseManager()
        if not manager.db_exists():
            db_sync = {"status": "skipped", "message": "Project database not initialized."}
        else:
            db_path_str = rel_path.strip("/") + "/"
            dir_cursor = manager._execute_write_query("DELETE FROM directories WHERE path = ? OR path LIKE ?", (db_path_str, db_path_str + "%"))
            files_cursor = manager._execute_write_query("DELETE FROM files WHERE path LIKE ?", (db_path_str + "%",))
            ok = bool(dir_cursor and files_cursor)
            db_sync = {"status": "success" if ok else "error", "message": "Database updated." if ok else "Database update failed."}

        return json.dumps({
            "status": "success",
            "message": f"Directory deleted: {rel_path}",
            "database_sync_status": db_sync,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error deleting directory: {e}"}, indent=2)


def jailed_create_file(path: str, content: str = "") -> str:
    """(Medium-Cost) Safely creates or overwrites a file with content.

    @param path (string): The project-relative path of the file (e.g., 'folder/file.txt'). REQUIRED.
    @param content (string): The content to write. Optional.
    """
    _, full_path, rel_path, err = _resolve_and_validate_path(path)
    if err or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or f'Invalid path "{path}".'}, indent=2)

    try:
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w", encoding="utf-8") as f:
            f.write(content)

        db_sync_result = json.loads(_sync_db_after_file_creation(rel_path))
        return json.dumps({
            "status": "success",
            "message": f"File written: {rel_path}",
            "database_sync_status": db_sync_result,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error writing file: {e}"}, indent=2)


def jailed_append_file(path: str, content: str = "") -> str:
    """(Medium-Cost) Safely appends content to a file. Creates the file if it doesn't exist.

    @param path (string): The project-relative path of the file (e.g., 'folder/file.txt'). REQUIRED.
    @param content (string): The content to append. REQUIRED.
    """
    _, full_path, rel_path, err = _resolve_and_validate_path(path)
    if err or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or f'Invalid path "{path}".'}, indent=2)

    try:
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "a", encoding="utf-8") as f:
            f.write(content)

        db_sync_result = json.loads(_sync_db_after_file_creation(rel_path))
        return json.dumps({
            "status": "success",
            "message": f"Content appended to: {rel_path}",
            "database_sync_status": db_sync_result,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error appending to file: {e}"}, indent=2)


def jailed_delete_file(path: str) -> str:
    """(Low-Cost) Safely deletes a file.

    @param path (string): The project-relative path of the file (e.g., 'folder/file.txt'). REQUIRED.
    """
    _, full_path, rel_path, err = _resolve_and_validate_path(path)
    if err or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or f'Invalid path "{path}".'}, indent=2)

    if not os.path.exists(full_path):
        return json.dumps({"status": "error", "message": f"File not found: {path}"}, indent=2)
    if not os.path.isfile(full_path):
        return json.dumps({"status": "error", "message": f"Path is not a file: {path}"}, indent=2)

    try:
        os.remove(full_path)
        db_sync_result = json.loads(_sync_db_after_file_delete(rel_path))
        return json.dumps({
            "status": "success",
            "message": f"File deleted: {rel_path}",
            "database_sync_status": db_sync_result,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error deleting file: {e}"}, indent=2)


def jailed_copy_file(source_path: str, destination_path: str) -> str:
    """(Low-Cost) Safely copies a file to another location within the workspace.

    @param source_path (string): Current project-relative file path. REQUIRED.
    @param destination_path (string): Target project-relative file path. REQUIRED.
    """
    _, full_src, rel_src, err_src = _resolve_and_validate_path(source_path)
    _, full_dest, rel_dest, err_dest = _resolve_and_validate_path(destination_path)

    if err_src or not full_src or not rel_src:
        return json.dumps({"status": "error", "message": err_src or f'Invalid source path "{source_path}".'}, indent=2)
    if err_dest or not full_dest or not rel_dest:
        return json.dumps({"status": "error", "message": err_dest or f'Invalid destination path "{destination_path}".'}, indent=2)

    if not os.path.isfile(full_src):
        return json.dumps({"status": "error", "message": f"Source file not found: {source_path}"}, indent=2)

    try:
        os.makedirs(os.path.dirname(full_dest), exist_ok=True)
        shutil.copy2(full_src, full_dest)
        db_sync_result = json.loads(_sync_db_after_file_creation(rel_dest))
        return json.dumps({
            "status": "success",
            "message": f"Copied {rel_src} to {rel_dest}",
            "database_sync_status": db_sync_result,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error copying file: {e}"}, indent=2)


def jailed_move_file(source_path: str, destination_path: str) -> str:
    """(Low-Cost) Safely moves or renames a file or directory within the workspace.

    @param source_path (string): Current project-relative path. REQUIRED.
    @param destination_path (string): New project-relative path. REQUIRED.
    """
    project_root, full_src, rel_src, err_src = _resolve_and_validate_path(source_path)
    _, full_dest, rel_dest, err_dest = _resolve_and_validate_path(destination_path)

    if err_src or not full_src or not rel_src or not project_root:
        return json.dumps({"status": "error", "message": err_src or f'Invalid source path "{source_path}".'}, indent=2)
    if err_dest or not full_dest or not rel_dest:
        return json.dumps({"status": "error", "message": err_dest or f'Invalid destination path "{destination_path}".'}, indent=2)

    if os.path.realpath(full_src) == os.path.realpath(project_root):
        return json.dumps({"status": "error", "message": "Security Error: Cannot move the project root directory."}, indent=2)
    if not os.path.exists(full_src):
        return json.dumps({"status": "error", "message": f"Source path not found: {source_path}"}, indent=2)

    try:
        was_dir = os.path.isdir(full_src)
        os.makedirs(os.path.dirname(full_dest), exist_ok=True)
        shutil.move(full_src, full_dest)

        if was_dir:
            manager = _CodebaseManager()
            if not manager.db_exists():
                db_sync_result = {"status": "skipped", "message": "Project database not initialized."}
            else:
                old_prefix = rel_src.strip("/") + "/"
                new_prefix = rel_dest.strip("/") + "/"
                manager._execute_write_query("DELETE FROM directories WHERE path = ? OR path LIKE ?", (old_prefix, old_prefix + "%"))
                manager._execute_write_query("DELETE FROM files WHERE path LIKE ?", (old_prefix + "%",))
                manager._execute_write_query("INSERT OR IGNORE INTO directories (path) VALUES (?)", (new_prefix,))
                db_sync_result = {"status": "success", "message": f"Directory DB records updated from '{old_prefix}' to '{new_prefix}'."}
        else:
            db_sync_result = json.loads(_sync_db_after_file_move(rel_src, rel_dest))

        return json.dumps({
            "status": "success",
            "message": f"Moved {rel_src} to {rel_dest}",
            "database_sync_status": db_sync_result,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error moving file: {e}"}, indent=2)


def jailed_file_exists(path: str) -> str:
    """(Low-Cost) Checks if a file or directory exists within the sandboxed project workspace.

    @param path (string): The project-relative path to check. REQUIRED.
    """
    _, full_path, rel_path, err = _resolve_and_validate_path(path)
    if err or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or f'Invalid path "{path}".'}, indent=2)

    return json.dumps({
        "status": "success",
        "exists": os.path.exists(full_path),
        "is_file": os.path.isfile(full_path),
        "is_dir": os.path.isdir(full_path),
        "path": rel_path,
    }, indent=2)


def jailed_read_file(path: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> str:
    """(Medium-Cost) Safely reads the content of a file (or a line range) within the sandboxed project workspace.

    @param path (string): The project-relative path of the file to read. REQUIRED.
    @param start_line (integer): Optional 1-indexed starting line number (inclusive).
    @param end_line (integer): Optional 1-indexed ending line number (inclusive).
    """
    _, full_path, rel_path, err = _resolve_and_validate_path(path)
    if err or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or f'Invalid path "{path}".'}, indent=2)

    if not os.path.exists(full_path):
        return json.dumps({"status": "error", "message": f"File not found: {path}"}, indent=2)
    if not os.path.isfile(full_path):
        return json.dumps({"status": "error", "message": f"Path is not a file: {path}"}, indent=2)

    try:
        with open(full_path, "rb") as fb:
            if _is_binary_bytes(fb.read(4096)):
                return json.dumps({
                    "status": "error",
                    "message": f"File '{rel_path}' appears to be binary ({os.path.getsize(full_path)} bytes).",
                }, indent=2)

        with open(full_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()

        lines = content.splitlines(keepends=True)
        total_lines = len(lines)

        if start_line is not None or end_line is not None:
            s = max(1, int(start_line)) if start_line is not None else 1
            e = min(total_lines, int(end_line)) if end_line is not None else total_lines
            if total_lines > 0 and s > total_lines:
                return json.dumps({
                    "status": "error",
                    "message": f"start_line ({s}) exceeds total_lines ({total_lines}).",
                    "total_lines": total_lines,
                }, indent=2)
            sliced = "".join(lines[s - 1 : e]) if total_lines > 0 else ""
            return json.dumps({
                "status": "success",
                "path": rel_path,
                "start_line": s,
                "end_line": e,
                "total_lines": total_lines,
                "content": sliced,
            }, indent=2)

        return json.dumps({
            "status": "success",
            "path": rel_path,
            "total_lines": total_lines,
            "content": content,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error reading file: {e}"}, indent=2)


def jailed_word_count(path: str) -> str:
    """(Low-Cost) Returns an objective word, line, and character count for a file in the workspace.

    @param path (string): The project-relative path of the file (e.g., 'folder/file.txt'). REQUIRED.
    """
    _, full_path, rel_path, err = _resolve_and_validate_path(path)
    if err or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or f'Invalid path "{path}".'}, indent=2)

    if not os.path.isfile(full_path):
        return json.dumps({"status": "error", "message": f"File not found: {path}"}, indent=2)

    try:
        with open(full_path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        return json.dumps({
            "status": "success",
            "word_count": len(text.split()),
            "line_count": len(text.splitlines()),
            "char_count": len(text),
            "path": rel_path,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error counting words: {e}"}, indent=2)


def jailed_tail_file(path: str, lines: int = 10) -> str:
    """(Low-Cost) Reads the last few lines of a file. Use this for verifying draft or log progress without reading the entire file.

    @param path (string): The project-relative path of the file (e.g., 'folder/file.txt'). REQUIRED.
    @param lines (integer): Number of lines to read from the end. Defaults to 10.
    """
    _, full_path, rel_path, err = _resolve_and_validate_path(path)
    if err or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or f'Invalid path "{path}".'}, indent=2)

    if not os.path.isfile(full_path):
        return json.dumps({"status": "error", "message": f"File not found: {path}"}, indent=2)

    try:
        count = max(0, int(lines))
        with open(full_path, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
        tail = all_lines[-count:] if count > 0 else []
        return json.dumps({
            "status": "success",
            "path": rel_path,
            "total_lines": len(all_lines),
            "lines_read": len(tail),
            "content": "".join(tail),
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error tailing file: {e}"}, indent=2)


def harvest_to_file(source_tool: str, query_or_url: str, target_path: str, milestone_name: str = "Unknown") -> str:
    """(High-Cost) Directly pipes raw tool output from a search or read tool into a research artifact file.
    This prevents the model from having to transcribe large amounts of text, saving context and preventing truncation.

    @param source_tool (string): The name of the tool to harvest from ('tavily_search' or 'grokipedia_read'). REQUIRED.
    @param query_or_url (string): The search query or the article URL/slug to fetch. REQUIRED.
    @param target_path (string): The project-relative path (e.g., 'research/milestone_1950.json') to save the artifact. REQUIRED.
    @param milestone_name (string): A friendly name for the milestone being researched. Optional.
    """
    from my_tools.grokipedia_tool import grokipedia_read
    from my_tools.tavily_search_tool import tavily_search

    _, full_path, rel_path, err = _resolve_and_validate_path(target_path)
    if err or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or "Security Error: Path is outside workspace."}, indent=2)

    raw_content = ""
    source_info = query_or_url

    try:
        if source_tool == "tavily_search":
            result_json = tavily_search(query=query_or_url, search_depth="advanced", max_results=1)
            data = json.loads(result_json)
            if data.get("status") == "success" and data.get("results"):
                first_res = data["results"][0]
                raw_content = first_res.get("content", "")
                source_info = first_res.get("url", query_or_url)
            else:
                return json.dumps({"status": "error", "message": f"Tavily search failed or returned no results: {result_json}"}, indent=2)
        elif source_tool == "grokipedia_read":
            raw_content = grokipedia_read(url_or_slug=query_or_url)
            if not raw_content.startswith("TITLE: "):
                return json.dumps({"status": "error", "message": f"Grokipedia read failed: {raw_content}"}, indent=2)
        else:
            return json.dumps({"status": "error", "message": f"Unsupported source tool: {source_tool}"}, indent=2)

        if not raw_content:
            return json.dumps({"status": "error", "message": "Harvested content is empty."}, indent=2)

        artifact = {
            "milestone": milestone_name,
            "source_tool": source_tool,
            "source_url": source_info,
            "raw_blurb": raw_content,
        }

        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w", encoding="utf-8") as f:
            json.dump(artifact, f, indent=2)

        db_sync_result = json.loads(_sync_db_after_file_creation(rel_path))
        return json.dumps({
            "status": "success",
            "message": f"Successfully harvested {source_tool} output to {rel_path}",
            "word_count_estimate": len(raw_content.split()),
            "database_sync_status": db_sync_result,
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Harvesting error: {e}"}, indent=2)


def setup_digital_office_structure() -> str:
    """
    (Low-Cost) Creates the standard "Digital Office" directory structure for AATFS.
    This tool is idempotent; it will not fail if the directories already exist.
    """
    directories_to_create = [
        "personas",
        "tasks",
        "archive",
        "tasks/0_pending",
        "tasks/1_assigned",
        "tasks/2_in_progress",
        "tasks/3_review",
        "tasks/4_done",
        "tasks/5_failed",
        "archive/deliverables",
    ]

    results = []
    overall_status = "success"

    for directory in directories_to_create:
        result_str = jailed_create_directory(directory)
        try:
            result = json.loads(result_str)
            results.append({
                "directory": directory,
                "status": result.get("status"),
                "details": result,
            })
        except json.JSONDecodeError:
            results.append({"directory": directory, "status": "error", "message": "Failed to decode JSON response."})
            overall_status = "partial_failure"

    return json.dumps({
        "tool": "setup_digital_office_structure",
        "overall_status": overall_status,
        "operations": results,
    }, indent=2)
