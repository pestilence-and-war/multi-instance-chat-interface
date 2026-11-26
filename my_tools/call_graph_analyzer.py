# my_tools/call_graph_analyzer.py

import ast
import json
import os
from typing import Any, Dict, List, Optional

from my_tools.codebase_manager import _CodebaseManager
from my_tools.path_security import (
    EXCLUDED_DIRS,
    _get_project_root,
    _normalize_rel_path,
    _resolve_and_validate_path,
)


def _extract_call_name(node: ast.Call) -> Optional[str]:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _collect_live_callees(tree: ast.Module, function_name: str) -> Optional[List[Dict[str, str]]]:
    target_class, target_func = function_name.split(".", 1) if "." in function_name else (None, function_name)
    target_node = None

    for node in tree.body:
        if target_class is None and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == target_func:
            target_node = node
            break
        if isinstance(node, ast.ClassDef) and (target_class is None or node.name == target_class):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == target_func:
                    target_node = child
                    break
            if target_node is not None:
                break

    if target_node is None:
        return None

    seen = set()
    callees = []
    for sub in ast.walk(target_node):
        if isinstance(sub, ast.Call):
            name = _extract_call_name(sub)
            if name and name not in seen:
                seen.add(name)
                callees.append({"callee_name": name})
    return callees


def _collect_live_callers(project_root: str, function_name: str) -> List[Dict[str, Optional[str]]]:
    target_func = function_name.split(".", 1)[-1]
    safe_root = os.path.realpath(project_root)
    callers: List[Dict[str, Optional[str]]] = []

    for subdir, dirs, files_in_dir in os.walk(safe_root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS]
        for fname in files_in_dir:
            if not fname.endswith(".py"):
                continue
            full_fp = os.path.join(subdir, fname)
            rel_fp = os.path.relpath(full_fp, safe_root).replace("\\", "/")
            try:
                with open(full_fp, "r", encoding="utf-8", errors="replace") as f:
                    tree = ast.parse(f.read())
            except Exception:
                continue

            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Call) and _extract_call_name(sub) == target_func:
                            callers.append({
                                "caller_name": node.name,
                                "caller_file_path": rel_fp,
                                "caller_class_name": None,
                            })
                            break
                elif isinstance(node, ast.ClassDef):
                    for child in node.body:
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            for sub in ast.walk(child):
                                if isinstance(sub, ast.Call) and _extract_call_name(sub) == target_func:
                                    callers.append({
                                        "caller_name": child.name,
                                        "caller_file_path": rel_fp,
                                        "caller_class_name": node.name,
                                    })
                                    break
    return callers


class _CallGraphHelper:
    """Encapsulates database and live-AST queries for call graph analysis."""

    def _get_function_id(self, manager: _CodebaseManager, file_path: str, function_name: str) -> Optional[int]:
        norm = _normalize_rel_path(file_path)
        if "." in function_name:
            cls_name, fn_name = function_name.split(".", 1)
            query = """
                SELECT pf.id FROM python_functions pf
                JOIN files f ON pf.file_id = f.id
                JOIN python_classes pc ON pf.class_id = pc.id
                WHERE f.path = ? AND pc.name = ? AND pf.name = ?
            """
            cursor = manager._execute_read_query(query, (norm, cls_name, fn_name))
        else:
            query = """
                SELECT pf.id FROM python_functions pf
                JOIN files f ON pf.file_id = f.id
                WHERE f.path = ? AND pf.name = ?
            """
            cursor = manager._execute_read_query(query, (norm, function_name))
        if cursor:
            row = cursor.fetchone()
            return row["id"] if row else None
        return None

    def _get_callers(self, manager: _CodebaseManager, file_path: str, function_name: str) -> Dict[str, Any]:
        norm = _normalize_rel_path(file_path)
        target_name = function_name.split(".", 1)[-1]

        if manager.db_exists():
            query = """
                SELECT
                    pf.name as caller_name,
                    f.path as caller_file_path,
                    pc.name as caller_class_name
                FROM python_function_calls pfc
                JOIN python_functions pf ON pfc.caller_function_id = pf.id
                JOIN files f ON pf.file_id = f.id
                LEFT JOIN python_classes pc ON pf.class_id = pc.id
                WHERE pfc.callee_name = ?
            """
            cursor = manager._execute_read_query(query, (target_name,))
            if cursor:
                callers = [dict(row) for row in cursor.fetchall()]
                return {"file_path": norm, "function_name": function_name, "callers": callers, "status": "success"}

        project_root = _get_project_root()
        if project_root:
            callers = _collect_live_callers(project_root, function_name)
            return {"file_path": norm, "function_name": function_name, "callers": callers, "status": "success"}

        return {"error": "Project root not configured and database unavailable.", "status": "error_db_query"}

    def _get_callees(self, manager: _CodebaseManager, file_path: str, function_name: str) -> Dict[str, Any]:
        norm = _normalize_rel_path(file_path)
        _, full_path, rel_path, err = _resolve_and_validate_path(file_path)
        if err:
            return {"file_path": norm, "function_name": function_name, "error": err, "status": "error_security"}

        if full_path and os.path.isfile(full_path):
            try:
                with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                    tree = ast.parse(f.read())
                callees = _collect_live_callees(tree, function_name)
                if callees is None:
                    return {"file_path": rel_path, "function_name": function_name, "error": "Function not found.", "status": "error_not_found"}
                return {"file_path": rel_path, "function_name": function_name, "callees": callees, "status": "success"}
            except SyntaxError as e:
                return {"file_path": rel_path, "function_name": function_name, "error": f"SyntaxError: {e}", "status": "error_syntax"}

        if manager.db_exists():
            function_id = self._get_function_id(manager, norm, function_name)
            if not function_id:
                return {"file_path": norm, "function_name": function_name, "error": "Function not found.", "status": "error_not_found"}
            cursor = manager._execute_read_query(
                "SELECT callee_name FROM python_function_calls WHERE caller_function_id = ?",
                (function_id,),
            )
            if not cursor:
                return {"error": "DB query failed for callees.", "status": "error_db_query"}
            callees = [dict(row) for row in cursor.fetchall()]
            return {"file_path": norm, "function_name": function_name, "callees": callees, "status": "success"}

        return {"file_path": norm, "function_name": function_name, "error": "File not found.", "status": "error_not_found"}


# --- Public Tool Functions ---

def get_function_callers(file_path: str, function_name: str) -> str:
    """
    (Low-Cost) Identifies PARENT functions (Upstream) that call this function across the codebase.

    @param file_path (string): The project-relative file containing the function. REQUIRED.
    @param function_name (string): The name of the function (or 'ClassName.method_name'). REQUIRED.
    """
    if not file_path or not function_name:
        return json.dumps({"error": "Missing 'file_path' or 'function_name' parameter.", "status": "error_missing_param"}, indent=2)

    manager = _CodebaseManager()
    helper = _CallGraphHelper()
    return json.dumps(helper._get_callers(manager, file_path, function_name), indent=2)


def get_function_callees(file_path: str, function_name: str) -> str:
    """
    (Low-Cost) Identifies CHILD functions (Downstream) called BY this function.

    @param file_path (string): The project-relative file containing the function. REQUIRED.
    @param function_name (string): The name of the function (or 'ClassName.method_name'). REQUIRED.
    """
    if not file_path or not function_name:
        return json.dumps({"error": "Missing 'file_path' or 'function_name' parameter.", "status": "error_missing_param"}, indent=2)

    manager = _CodebaseManager()
    helper = _CallGraphHelper()
    return json.dumps(helper._get_callees(manager, file_path, function_name), indent=2)
