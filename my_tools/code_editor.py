# my_tools/code_editor.py

import ast
import json
import os
import textwrap
from typing import Any, Optional

from my_tools.codebase_manager import _CodebaseManager
from my_tools.parsing_utils import _insert_file_data, _parse_python_file
from my_tools.path_security import _normalize_rel_path, _resolve_and_validate_path


class _CodeTransformer(ast.NodeTransformer):
    """
    Fallback AST transformer that finds and replaces a specific class or function node.
    """

    def __init__(self, target_identifier: str, new_code: str):
        self.target_parts = target_identifier.split(".")
        self.new_nodes = ast.parse(textwrap.dedent(new_code)).body
        self.target_found_and_replaced = False

    def visit_FunctionDef(self, node: ast.FunctionDef) -> Any:
        if len(self.target_parts) == 1 and node.name == self.target_parts[0]:
            self.target_found_and_replaced = True
            return self.new_nodes
        return self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> Any:
        if len(self.target_parts) == 1 and node.name == self.target_parts[0]:
            self.target_found_and_replaced = True
            return self.new_nodes
        return self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> Any:
        if len(self.target_parts) == 1 and node.name == self.target_parts[0]:
            self.target_found_and_replaced = True
            return self.new_nodes
        elif len(self.target_parts) == 2 and node.name == self.target_parts[0]:
            method_found = False
            new_body = []
            for child_node in node.body:
                if isinstance(child_node, (ast.FunctionDef, ast.AsyncFunctionDef)) and child_node.name == self.target_parts[1]:
                    new_body.extend(self.new_nodes)
                    method_found = True
                else:
                    new_body.append(child_node)
            if method_found:
                node.body = new_body
                self.target_found_and_replaced = True
            return self.generic_visit(node)
        return self.generic_visit(node)


def _find_target_ast_node(tree: ast.Module, target_identifier: str) -> Optional[ast.AST]:
    """Locates the target ClassDef, FunctionDef, or AsyncFunctionDef AST node."""
    parts = target_identifier.split(".")
    if len(parts) == 1:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == parts[0]:
                return node
    elif len(parts) == 2:
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == parts[0]:
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == parts[1]:
                        return child
    return None


def _sync_db_after_file_creation(relative_path: str) -> str:
    """
    (Internal) Updates the DB after a file is created/updated.
    Skips gracefully if project_context.db is not initialized.
    """
    _, full_path, norm_rel, err = _resolve_and_validate_path(relative_path)
    if err or not full_path or not norm_rel:
        return json.dumps({"status": "error", "message": err or "Invalid path."})

    if not os.path.isfile(full_path):
        return json.dumps({"status": "error", "message": f"File not found: {full_path}"})

    manager = _CodebaseManager()
    if not manager.db_exists():
        return json.dumps({"status": "skipped", "message": "Project database not initialized; file saved to disk."})

    try:
        manager._execute_write_query("DELETE FROM files WHERE path = ?", (norm_rel,))

        with open(full_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        _, ext = os.path.splitext(full_path)
        file_type = ext[1:].lower() or "text"

        file_details = (
            _parse_python_file(norm_rel, content)
            if file_type == "py"
            else {
                "path": norm_rel,
                "type": file_type,
                "full_content": content,
                "start_lineno": 1,
                "end_lineno": len(content.splitlines()),
                "docstring": None,
            }
        )

        write_conn = manager._get_write_connection()
        if not write_conn:
            return json.dumps({"status": "error", "message": "Could not get write-enabled DB connection."})

        _insert_file_data(write_conn.cursor(), file_details)
        write_conn.commit()
        return json.dumps({"status": "success", "message": f"DB sync successful for '{norm_rel}'."})
    except Exception as e:
        return json.dumps({"status": "error", "message": f"DB sync failed for {norm_rel}: {e}"})


def _sync_db_after_file_delete(relative_path: str) -> str:
    """(Internal) Updates the DB after a file is deleted."""
    norm_rel = _normalize_rel_path(relative_path)
    manager = _CodebaseManager()
    if not manager.db_exists():
        return json.dumps({"status": "skipped", "message": "Project database not initialized."})
    cursor = manager._execute_write_query("DELETE FROM files WHERE path = ?", (norm_rel,))
    if not cursor:
        return json.dumps({"status": "error", "message": f"Failed to delete DB record for '{norm_rel}'."})
    return json.dumps({"status": "success", "message": f"DB record for '{norm_rel}' deleted."})


def _sync_db_after_file_move(old_relative_path: str, new_relative_path: str) -> str:
    """(Internal) Updates the DB after a file is moved."""
    delete_status = json.loads(_sync_db_after_file_delete(old_relative_path))
    refresh_status = json.loads(_sync_db_after_file_creation(new_relative_path))
    return json.dumps({
        "delete_old_record": delete_status,
        "refresh_new_record": refresh_status,
    })


def _refresh_file_representation(file_path: str) -> str:
    """(Internal) Updates the database representation for a single file."""
    return _sync_db_after_file_creation(file_path)


def _format_db_write_response(base_msg: str, sync_json: str, extra: Optional[dict] = None) -> str:
    status_data = json.loads(sync_json)
    db_status = status_data.get("status")
    payload = {}
    if db_status == "success":
        payload = {"status": "success", "message": f"{base_msg} and updated the project database."}
    elif db_status == "skipped":
        payload = {"status": "success", "message": base_msg, "database_sync": "skipped (no project_context.db)"}
    else:
        payload = {
            "status": "warning",
            "message": f"{base_msg}, but failed to update the project database. Reason: {status_data.get('message', 'Unknown')}",
        }
    if extra:
        payload.update(extra)
    return json.dumps(payload, indent=2)


# --- PUBLIC-FACING TOOLS ---

def apply_code_modification(file_path: str, target_identifier: str, new_code: str) -> str:
    """
    (High-Cost) Modifies a Python file by replacing a function, method, or class with new code while preserving surrounding comments and formatting.

    Parses the file into an Abstract Syntax Tree (AST) to locate the target node
    (e.g., "MyClass" or "MyClass.my_method"), surgically replaces its source lines,
    validates syntax, and updates the project database if initialized.

    @param file_path (string): The project-relative path to the Python file to modify. REQUIRED.
    @param target_identifier (string): The identifier of the code to replace (e.g., "my_func", "MyClass", or "MyClass.my_method"). REQUIRED.
    @param new_code (string): The new Python code block to insert. Must be a valid, complete definition. REQUIRED.

    Returns:
        string: A JSON string with the status of the operation (success, warning, or error) and a descriptive message.
    """
    _, full_file_path, rel_path, err = _resolve_and_validate_path(file_path)
    if err or not full_file_path or not rel_path:
        return json.dumps({"status": "error", "message": err or "Invalid path."})

    if not os.path.isfile(full_file_path):
        return json.dumps({"status": "error", "message": f"File not found: {file_path}"})

    dedented_new_code = textwrap.dedent(new_code).strip("\n")
    try:
        ast.parse(dedented_new_code)
    except SyntaxError as e:
        return json.dumps({"status": "error", "message": f"Syntax error in new_code: {e}"})

    try:
        with open(full_file_path, "r", encoding="utf-8") as f:
            source_code = f.read()
        original_tree = ast.parse(source_code)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Failed to read or parse {file_path}: {e}"})

    target_node = _find_target_ast_node(original_tree, target_identifier)
    if not target_node:
        return json.dumps({"status": "error", "message": f"Target '{target_identifier}' not found in {file_path}."})

    line_ending = "\r\n" if "\r\n" in source_code else "\n"
    lines = source_code.splitlines(keepends=True)

    decorator_lines = [d.lineno for d in getattr(target_node, "decorator_list", []) if hasattr(d, "lineno")]
    start_lineno = min(decorator_lines) if decorator_lines else target_node.lineno
    end_lineno = getattr(target_node, "end_lineno", target_node.lineno)

    # Preserve exact indentation of the target definition
    def_line = lines[target_node.lineno - 1]
    indent = def_line[: len(def_line) - len(def_line.lstrip(" \t"))]

    indented_block_lines = [
        (indent + ln if ln.strip() else "") + line_ending
        for ln in dedented_new_code.splitlines()
    ]
    # Keep trailing newline parity if replacing up to EOF without trailing newline
    if end_lineno == len(lines) and not source_code.endswith(("\n", "\r")):
        indented_block_lines[-1] = indented_block_lines[-1].rstrip("\r\n")

    modified_code = "".join(lines[: start_lineno - 1] + indented_block_lines + lines[end_lineno:])

    if modified_code == source_code:
        return json.dumps({
            "status": "error",
            "message": "Code modification resulted in no changes.",
        })

    try:
        ast.parse(modified_code)
    except SyntaxError as e:
        return json.dumps({"status": "error", "message": f"Modified file failed syntax validation: {e}"})

    try:
        with open(full_file_path, "w", encoding="utf-8", newline="") as f:
            f.write(modified_code)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Failed to write modified code to {file_path}: {e}"})

    sync_json = _sync_db_after_file_creation(rel_path)
    return _format_db_write_response(f"Successfully modified '{rel_path}'", sync_json)


def find_and_replace_code_block(
    file_path: str,
    start_line_content: str,
    end_line_content: str,
    new_code_block: str,
) -> str:
    """
    (Medium-Cost) Finds a code block by its start and end lines and replaces it.

    Reads a file and searches for the first line matching 'start_line_content' (stripped),
    then the first subsequent line matching 'end_line_content' (stripped), and replaces the
    inclusive range with 'new_code_block'.

    @param file_path (string): The project-relative path to the file to modify. REQUIRED.
    @param start_line_content (string): The exact text of the line where the block to replace begins. REQUIRED.
    @param end_line_content (string): The exact text of the line where the block to replace ends. REQUIRED.
    @param new_code_block (string): The new code to insert in place of the old block. REQUIRED.

    Returns:
        string: A JSON string with the status of the operation and a descriptive message.
    """
    if not start_line_content or not start_line_content.strip():
        return json.dumps({"status": "error", "message": "start_line_content must be non-empty."})
    if not end_line_content or not end_line_content.strip():
        return json.dumps({"status": "error", "message": "end_line_content must be non-empty."})

    _, full_file_path, rel_path, err = _resolve_and_validate_path(file_path)
    if err or not full_file_path or not rel_path:
        return json.dumps({"status": "error", "message": err or "Invalid path."})

    if not os.path.isfile(full_file_path):
        return json.dumps({"status": "error", "message": f"File not found: {file_path}."})

    try:
        with open(full_file_path, "r", encoding="utf-8") as f:
            raw_content = f.read()
        line_ending = "\r\n" if "\r\n" in raw_content else "\n"
        lines = raw_content.splitlines(keepends=True)

        start_index = next((i for i, line in enumerate(lines) if start_line_content.strip() == line.strip()), -1)
        if start_index == -1:
            return json.dumps({"status": "error", "message": f'Could not find the start line: "{start_line_content}"'})

        end_index = next(
            (i for i, line in enumerate(lines[start_index:], start=start_index) if end_line_content.strip() == line.strip()),
            -1,
        )
        if end_index == -1:
            return json.dumps(
                {"status": "error", "message": f'Could not find the end line: "{end_line_content}" after the start line.'}
            )

        replacement = new_code_block
        if replacement and not replacement.endswith(("\n", "\r")):
            replacement += line_ending

        new_content = "".join(lines[:start_index]) + replacement + "".join(lines[end_index + 1 :])

        with open(full_file_path, "w", encoding="utf-8", newline="") as f:
            f.write(new_content)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"An unexpected error occurred during find and replace: {e}"})

    sync_json = _sync_db_after_file_creation(rel_path)
    return _format_db_write_response(f"Successfully replaced code block in '{rel_path}'", sync_json)


def replace_in_file(file_path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
    """
    (Low-Cost) Performs an exact text search-and-replace inside an existing file without rewriting the whole file.

    Ideal for targeted edits in any language (.py, .js, .html, .css, .json, .md).
    By default, requires 'old_text' to match uniquely (exactly once) to prevent accidental edits.

    @param file_path (string): The project-relative path to the file to modify. REQUIRED.
    @param old_text (string): The exact existing snippet to replace. Must be non-empty. REQUIRED.
    @param new_text (string): The replacement text (can be empty string to delete 'old_text'). REQUIRED.
    @param replace_all (boolean): If True, replaces all occurrences instead of requiring a unique match. Defaults to False.
    """
    if not old_text:
        return json.dumps({"status": "error", "message": "'old_text' must be a non-empty string."})

    _, full_file_path, rel_path, err = _resolve_and_validate_path(file_path)
    if err or not full_file_path or not rel_path:
        return json.dumps({"status": "error", "message": err or "Invalid path."})

    if not os.path.isfile(full_file_path):
        return json.dumps({"status": "error", "message": f"File not found: {file_path}"})

    try:
        with open(full_file_path, "r", encoding="utf-8") as f:
            original_content = f.read()

        line_ending = "\r\n" if "\r\n" in original_content else "\n"
        norm_content = original_content.replace("\r\n", "\n")
        norm_old = old_text.replace("\r\n", "\n")
        norm_new = new_text.replace("\r\n", "\n")

        match_count = norm_content.count(norm_old)
        if match_count == 0:
            return json.dumps({
                "status": "error",
                "message": f"Target snippet not found in '{rel_path}'. Ensure exact whitespace and indentation match.",
            })
        if match_count > 1 and not replace_all:
            return json.dumps({
                "status": "error",
                "message": f"Target snippet matched {match_count} times in '{rel_path}'. Provide more surrounding context for a unique match or set replace_all=True.",
            })

        updated_norm = norm_content.replace(norm_old, norm_new) if replace_all else norm_content.replace(norm_old, norm_new, 1)
        updated_content = updated_norm.replace("\n", line_ending) if line_ending == "\r\n" else updated_norm

        if rel_path.endswith(".py"):
            try:
                ast.parse(updated_content)
            except SyntaxError as e:
                return json.dumps({"status": "error", "message": f"Edit aborted: resulting Python code has a syntax error: {e}"})

        with open(full_file_path, "w", encoding="utf-8", newline="") as f:
            f.write(updated_content)

        replacements = match_count if replace_all else 1
        sync_json = _sync_db_after_file_creation(rel_path)
        return _format_db_write_response(
            f"Successfully applied {replacements} replacement(s) in '{rel_path}'",
            sync_json,
            extra={"replacements": replacements},
        )
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Failed to edit '{file_path}': {e}"})


def create_or_update_file_safely(file_path: str, content: str, overwrite: bool = False) -> str:
    """
    (High-Cost) Safely creates a new file or updates an existing one with provided content.

    Checks workspace jail safety, prevents accidental overwrite unless overwrite=True,
    validates Python syntax for .py files, and syncs with the project database if initialized.

    @param file_path (string): The project-relative path to the file to create or update. REQUIRED.
    @param content (string): The full content to write to the file. REQUIRED.
    @param overwrite (boolean): Set to True to allow overwriting an existing file. Defaults to False.

    Returns:
        string: A JSON string with the status of the operation and a descriptive message.
    """
    _, full_file_path, rel_path, err = _resolve_and_validate_path(file_path)
    if err or not full_file_path or not rel_path:
        return json.dumps({"status": "error", "message": err or "Invalid path."})

    if os.path.exists(full_file_path) and not overwrite:
        return json.dumps({"status": "error", "message": f'File "{file_path}" already exists. Set overwrite=True to allow modification.'})

    if rel_path.endswith(".py"):
        try:
            ast.parse(content)
        except SyntaxError as e:
            return json.dumps({"status": "error", "message": f"Syntax error in new Python code: {e}"})

    try:
        os.makedirs(os.path.dirname(full_file_path), exist_ok=True)
        with open(full_file_path, "w", encoding="utf-8") as f:
            f.write(content)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"An unexpected error occurred during file write: {e}"})

    sync_json = _sync_db_after_file_creation(rel_path)
    return _format_db_write_response(f"Successfully wrote to '{rel_path}'", sync_json)
