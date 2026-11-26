# my_tools/file_reader.py

import ast
import json
import os
from typing import Any, Dict, Optional

from my_tools.codebase_manager import _CodebaseManager
from my_tools.path_security import _normalize_rel_path, _resolve_and_validate_path


def _helper_get_file_id(manager: _CodebaseManager, file_path: str) -> Optional[int]:
    """Given a file path, queries the DB for its unique ID."""
    norm = _normalize_rel_path(file_path)
    cursor = manager._execute_read_query("SELECT id FROM files WHERE path = ?", (norm,))
    if cursor:
        row = cursor.fetchone()
        return row["id"] if row else None
    return None


def _is_binary_file(full_path: str) -> bool:
    try:
        with open(full_path, "rb") as f:
            return b"\x00" in f.read(4096)
    except OSError:
        return False


def _detect_file_type(file_path: str) -> str:
    ext = os.path.splitext(file_path)[1].lower()
    mapping = {
        ".py": "python",
        ".html": "html",
        ".htm": "html",
        ".css": "css",
        ".js": "javascript",
        ".mjs": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".jsx": "javascript",
        ".json": "json",
        ".md": "markdown",
        ".txt": "text",
        ".yml": "yaml",
        ".yaml": "yaml",
        ".toml": "toml",
    }
    return mapping.get(ext, ext[1:] if ext else "text")


def _live_python_structure(content: str) -> Dict[str, Any]:
    tree = ast.parse(content)
    functions = []
    classes = []
    import_count = 0

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            import_count += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decs = [ast.unparse(d) for d in node.decorator_list] if node.decorator_list else []
            display = f"{node.name} [{', '.join(decs)}]" if decs else node.name
            functions.append(display)
        elif isinstance(node, ast.ClassDef):
            classes.append(node.name)
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    decs = [ast.unparse(d) for d in child.decorator_list] if child.decorator_list else []
                    display = f"{node.name}.{child.name}"
                    if decs:
                        display += f" [{', '.join(decs)}]"
                    functions.append(display)

    return {
        "import_count": import_count,
        "class_summary_count": len(classes),
        "function_summary_count": len(functions),
        "structure_preview": {
            "functions": functions,
            "classes": classes,
        },
    }


# --- Public Tool Functions ---

def get_file_content(
    file_path: str,
    start_line: Optional[int] = None,
    end_line: Optional[int] = None,
) -> str:
    """
    (High-Cost) Retrieves the raw content of a specific file (or an optional line range).

    Reads directly from the active workspace disk (falling back to the project database if needed),
    ensuring live, up-to-date contents.

    @param file_path (string): The project-relative path to the file you want to read. REQUIRED.
    @param start_line (integer): Optional 1-indexed start line (inclusive).
    @param end_line (integer): Optional 1-indexed end line (inclusive).
    """
    if not file_path:
        return json.dumps({"error": "Missing 'file_path' parameter.", "status": "error_missing_param"}, indent=2)

    _, full_path, rel_path, err = _resolve_and_validate_path(file_path)
    if err and "Security Error" in err:
        return json.dumps({"file_path": file_path, "error": err, "status": "error_security"}, indent=2)

    content = None
    resolved_path = rel_path or _normalize_rel_path(file_path)

    # 1. Prefer live disk file so edits made outside DB tools are immediately visible
    if full_path and os.path.isfile(full_path):
        if _is_binary_file(full_path):
            return json.dumps({
                "file_path": resolved_path,
                "error": "File is binary and cannot be read as text.",
                "status": "no_content",
            }, indent=2)
        try:
            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except Exception as e:
            return json.dumps({"file_path": resolved_path, "error": f"Failed to read file: {e}", "status": "error_read"}, indent=2)
    else:
        # 2. Fallback to project_context.db
        manager = _CodebaseManager()
        cursor = manager._execute_read_query(
            "SELECT full_content, message, error FROM files WHERE path = ?",
            (resolved_path,),
        )
        if cursor:
            row = cursor.fetchone()
            if not row:
                return json.dumps({"file_path": resolved_path, "error": "File not found in workspace or codebase database.", "status": "error_not_found"}, indent=2)
            content = row["full_content"]
            if content is None:
                message = row["message"] or "Content not available or file is binary/managed."
                if row["error"]:
                    message = f"Error state for file: {row['error']}"
                return json.dumps({"file_path": resolved_path, "error": message, "status": "no_content"}, indent=2)
        else:
            return json.dumps({"file_path": resolved_path, "error": f"File not found: {file_path}", "status": "error_not_found"}, indent=2)

    lines = content.splitlines(keepends=True)
    total_lines = len(lines)

    if start_line is not None or end_line is not None:
        s = max(1, int(start_line)) if start_line is not None else 1
        e = min(total_lines, int(end_line)) if end_line is not None else total_lines
        if total_lines > 0 and s > total_lines:
            return json.dumps({
                "file_path": resolved_path,
                "start_line": s,
                "end_line": e,
                "total_lines": total_lines,
                "error": f"start_line ({s}) exceeds total_lines ({total_lines}).",
                "status": "error_out_of_bounds",
            }, indent=2)
        sliced = "".join(lines[s - 1 : e]) if total_lines > 0 else ""
        return json.dumps({
            "file_path": resolved_path,
            "start_line": s,
            "end_line": e,
            "total_lines": total_lines,
            "content": sliced,
            "status": "success",
        }, indent=2)

    return json.dumps({
        "file_path": resolved_path,
        "total_lines": total_lines,
        "content": content,
        "status": "success",
    }, indent=2)


def get_code_block(file_path: str, start_line: int, end_line: int) -> str:
    """
    (Mid-Cost) Reads a specific line range from a file.

    Automatically clamps end_line if it exceeds the end of the file (as long as start_line is within bounds).

    @param file_path (string): The project-relative path to the file. REQUIRED.
    @param start_line (integer): The starting line number of the block to retrieve (1-indexed, inclusive). REQUIRED.
    @param end_line (integer): The ending line number of the block to retrieve (1-indexed, inclusive). REQUIRED.
    """
    if not file_path:
        return json.dumps({"error": "Missing 'file_path' parameter.", "status": "error_missing_param"}, indent=2)
    if not (isinstance(start_line, int) and isinstance(end_line, int) and 1 <= start_line <= end_line):
        return json.dumps({
            "file_path": file_path,
            "error": "Invalid 'start_line' or 'end_line'. Must be positive integers with start <= end.",
            "status": "error_invalid_input",
        }, indent=2)

    content_response_str = get_file_content(file_path)
    content_response = json.loads(content_response_str)

    if content_response.get("status") != "success":
        return content_response_str

    content = content_response.get("content", "")
    lines = content.splitlines(keepends=True)
    total_lines = len(lines)

    if total_lines == 0:
        return json.dumps({
            "file_path": content_response.get("file_path", file_path),
            "start_line": 1,
            "end_line": 0,
            "total_lines": 0,
            "code_block": "",
            "status": "success",
        }, indent=2)

    if start_line > total_lines:
        return json.dumps({
            "file_path": content_response.get("file_path", file_path),
            "start_line": start_line,
            "end_line": end_line,
            "total_lines": total_lines,
            "error": f"Line numbers out of bounds (file has {total_lines} lines).",
            "status": "error_out_of_bounds",
        }, indent=2)

    clamped = end_line > total_lines
    actual_end = min(end_line, total_lines)
    code_block = "".join(lines[start_line - 1 : actual_end])

    payload = {
        "file_path": content_response.get("file_path", file_path),
        "start_line": start_line,
        "end_line": actual_end,
        "total_lines": total_lines,
        "code_block": code_block,
        "status": "success",
    }
    if clamped:
        payload["clamped"] = True
    return json.dumps(payload, indent=2)


def get_line_content(file_path: str, line_number: int) -> str:
    """
    (Low-Cost) Retrieves a single line of content from a file.

    @param file_path (string): The project-relative path to the file. REQUIRED.
    @param line_number (integer): The specific 1-indexed line number to retrieve. REQUIRED.
    """
    return get_code_block(file_path=file_path, start_line=line_number, end_line=line_number)


def get_file_metadata(file_path: str) -> str:
    """
    (Low-Cost) Returns file stats and a preview of the code structure (function/class names, line counts).

    Works both with the project database and directly on live workspace files.

    @param file_path (string): The project-relative path to the file. REQUIRED.
    """
    if not file_path:
        return json.dumps({"error": "Missing 'file_path' parameter.", "status": "error_missing_param"}, indent=2)

    _, full_path, rel_path, err = _resolve_and_validate_path(file_path)
    if err and "Security Error" in err:
        return json.dumps({"file_path": file_path, "error": err, "status": "error_security"}, indent=2)

    norm_path = rel_path or _normalize_rel_path(file_path)

    # Prefer DB when available and file is indexed (and matches disk line count if on disk)
    manager = _CodebaseManager()
    file_id = _helper_get_file_id(manager, norm_path) if manager.db_exists() else None

    if file_id:
        query = """
            SELECT
                f.path, f.type, f.start_lineno, f.end_lineno, f.message, f.error,
                (SELECT COUNT(*) FROM python_imports WHERE file_id = f.id) as import_count,
                (SELECT COUNT(*) FROM python_classes WHERE file_id = f.id) as class_summary_count,
                (SELECT COUNT(*) FROM python_functions WHERE file_id = f.id) as function_summary_count,
                (SELECT COUNT(*) FROM html_elements WHERE file_id = f.id) as html_element_count,
                (SELECT COUNT(*) FROM css_rules WHERE file_id = f.id) as css_rule_count,
                (SELECT COUNT(*) FROM javascript_constructs WHERE file_id = f.id) as javascript_construct_count
            FROM files f
            WHERE f.id = ?
        """
        cursor = manager._execute_read_query(query, (file_id,))
        row = cursor.fetchone() if cursor else None
        if row:
            metadata = dict(row)
            if metadata.get("type") == "python":
                try:
                    func_cursor = manager._execute_read_query(
                        """
                        SELECT pf.name, pf.decorators, pc.name as class_name
                        FROM python_functions pf
                        LEFT JOIN python_classes pc ON pf.class_id = pc.id
                        WHERE pf.file_id = ?
                        """,
                        (file_id,),
                    )
                    functions = []
                    if func_cursor:
                        for f_row in func_cursor.fetchall():
                            display_name = f"{f_row['class_name']}.{f_row['name']}" if f_row["class_name"] else f_row["name"]
                            if f_row["decorators"]:
                                display_name += f" [{f_row['decorators']}]"
                            functions.append(display_name)
                    class_cursor = manager._execute_read_query("SELECT name FROM python_classes WHERE file_id = ?", (file_id,))
                    classes = [c["name"] for c in class_cursor.fetchall()] if class_cursor else []
                    metadata["structure_preview"] = {"functions": functions, "classes": classes}
                except Exception as e:
                    metadata["structure_preview_error"] = str(e)
            return json.dumps({"file_path": norm_path, "metadata": metadata, "status": "success"}, indent=2)

    # Fallback: live disk inspection
    if full_path and os.path.isfile(full_path):
        file_type = _detect_file_type(full_path)
        size_bytes = os.path.getsize(full_path)
        if _is_binary_file(full_path):
            return json.dumps({
                "file_path": norm_path,
                "metadata": {"path": norm_path, "type": "binary", "size_bytes": size_bytes},
                "status": "success",
            }, indent=2)

        with open(full_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        line_count = len(content.splitlines())
        metadata = {
            "path": norm_path,
            "type": file_type,
            "size_bytes": size_bytes,
            "start_lineno": 1,
            "end_lineno": line_count,
        }
        if file_type == "python":
            try:
                metadata.update(_live_python_structure(content))
            except SyntaxError as e:
                metadata["error"] = f"SyntaxError: {e}"
        return json.dumps({"file_path": norm_path, "metadata": metadata, "status": "success"}, indent=2)

    return json.dumps({"file_path": norm_path, "error": "File not found.", "status": "error_not_found"}, indent=2)
