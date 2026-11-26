# my_tools/python_analyzer.py

import ast
import json
import os
from typing import Any, Dict, List, Optional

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


def _parse_live_python_ast(file_path: str) -> tuple[Optional[ast.Module], Optional[Dict[str, Any]]]:
    """Loads and parses a live Python file from disk inside the workspace."""
    _, full_path, rel_path, err = _resolve_and_validate_path(file_path)
    if err:
        return None, {"file_path": file_path, "error": err, "status": "error_security"}
    if not full_path or not os.path.isfile(full_path):
        return None, None
    try:
        with open(full_path, "r", encoding="utf-8", errors="replace") as f:
            source = f.read()
        tree = ast.parse(source)
        return tree, {"rel_path": rel_path}
    except SyntaxError as e:
        return None, {"file_path": rel_path or file_path, "error": f"SyntaxError: {e}", "status": "error_syntax"}
    except Exception as e:
        return None, {"file_path": rel_path or file_path, "error": str(e), "status": "error_read"}


def _helper_list_python_classes(manager: _CodebaseManager, file_path: str) -> Dict[str, Any]:
    norm_path = _normalize_rel_path(file_path)
    tree, meta = _parse_live_python_ast(file_path)
    if tree is not None:
        classes = [
            {
                "name": node.name,
                "start_lineno": node.lineno,
                "end_lineno": getattr(node, "end_lineno", node.lineno),
            }
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef)
        ]
        classes.sort(key=lambda c: c["start_lineno"])
        return {"file_path": meta["rel_path"], "classes": classes, "status": "success"}
    if meta and "error" in meta:
        return meta

    file_id = _helper_get_file_id(manager, norm_path)
    if file_id is None:
        return {"file_path": norm_path, "error": "File not found in workspace or database.", "status": "error_not_found"}

    cursor = manager._execute_read_query(
        "SELECT name, start_lineno, end_lineno FROM python_classes WHERE file_id = ? ORDER BY start_lineno",
        (file_id,),
    )
    if not cursor:
        return {"error": "DB query failed for classes.", "status": "error_db_query"}

    return {"file_path": norm_path, "classes": [dict(row) for row in cursor.fetchall()], "status": "success"}


def _helper_list_python_functions(manager: _CodebaseManager, file_path: str) -> Dict[str, Any]:
    norm_path = _normalize_rel_path(file_path)
    tree, meta = _parse_live_python_ast(file_path)
    if tree is not None:
        functions: List[Dict[str, Any]] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append({
                    "name": node.name,
                    "signature": ast.unparse(node.args),
                    "start_lineno": node.lineno,
                })
            elif isinstance(node, ast.ClassDef):
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        functions.append({
                            "name": f"{node.name}.{child.name}",
                            "signature": ast.unparse(child.args),
                            "start_lineno": child.lineno,
                        })
        functions.sort(key=lambda f: f["start_lineno"])
        return {
            "file_path": meta["rel_path"],
            "functions": [{"name": f["name"], "signature": f["signature"]} for f in functions],
            "status": "success",
        }
    if meta and "error" in meta:
        return meta

    file_id = _helper_get_file_id(manager, norm_path)
    if file_id is None:
        return {"file_path": norm_path, "error": "File not found in workspace or database.", "status": "error_not_found"}

    query = """
        SELECT pf.name, pf.signature, pc.name as class_name
        FROM python_functions pf
        LEFT JOIN python_classes pc ON pf.class_id = pc.id
        WHERE pf.file_id = ?
        ORDER BY pf.start_lineno
    """
    cursor = manager._execute_read_query(query, (file_id,))
    functions = []
    if cursor:
        for row in cursor.fetchall():
            full_name = f"{row['class_name']}.{row['name']}" if row["class_name"] else row["name"]
            functions.append({"name": full_name, "signature": row["signature"]})
    return {"file_path": norm_path, "functions": functions, "status": "success"}


def _helper_get_python_class_details(manager: _CodebaseManager, file_path: str, class_name: str) -> Dict[str, Any]:
    norm_path = _normalize_rel_path(file_path)
    tree, meta = _parse_live_python_ast(file_path)
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == class_name:
                methods = [
                    {
                        "name": child.name,
                        "signature": ast.unparse(child.args),
                        "docstring": ast.get_docstring(child),
                        "start_lineno": child.lineno,
                        "end_lineno": getattr(child, "end_lineno", child.lineno),
                    }
                    for child in node.body
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                return {
                    "file_path": meta["rel_path"],
                    "class_name": class_name,
                    "details": {
                        "name": node.name,
                        "docstring": ast.get_docstring(node),
                        "start_lineno": node.lineno,
                        "end_lineno": getattr(node, "end_lineno", node.lineno),
                        "methods": methods,
                    },
                    "status": "success",
                }
        return {"file_path": meta["rel_path"], "class_name": class_name, "error": "Class not found in file.", "status": "error_not_found"}
    if meta and "error" in meta:
        return meta

    file_id = _helper_get_file_id(manager, norm_path)
    if file_id is None:
        return {"file_path": norm_path, "error": "File not found in workspace or database.", "status": "error_not_found"}

    class_cursor = manager._execute_read_query(
        "SELECT id, name, docstring, start_lineno, end_lineno FROM python_classes WHERE file_id = ? AND name = ?",
        (file_id, class_name),
    )
    if not class_cursor:
        return {"error": "DB query failed for class details.", "status": "error_db_query"}
    class_data = class_cursor.fetchone()
    if not class_data:
        return {"file_path": norm_path, "class_name": class_name, "error": "Class not found in file.", "status": "error_not_found"}

    class_details = dict(class_data)
    class_id = class_details.pop("id")
    methods_cursor = manager._execute_read_query(
        "SELECT name, signature, docstring, start_lineno, end_lineno FROM python_functions WHERE class_id = ? ORDER BY start_lineno",
        (class_id,),
    )
    class_details["methods"] = [dict(row) for row in methods_cursor.fetchall()] if methods_cursor else []
    return {"file_path": norm_path, "class_name": class_name, "details": class_details, "status": "success"}


def _helper_get_python_function_details(manager: _CodebaseManager, file_path: str, function_name: str) -> Dict[str, Any]:
    norm_path = _normalize_rel_path(file_path)
    target_class: Optional[str] = None
    target_func = function_name
    if "." in function_name:
        target_class, target_func = function_name.split(".", 1)

    tree, meta = _parse_live_python_ast(file_path)
    if tree is not None:
        results = []

        def _collect_func_detail(fn_node: ast.AST, cls_name: Optional[str]):
            nested = [
                {
                    "name": sub.name,
                    "signature": ast.unparse(sub.args),
                    "start_lineno": sub.lineno,
                    "end_lineno": getattr(sub, "end_lineno", sub.lineno),
                }
                for sub in getattr(fn_node, "body", [])
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            results.append({
                "name": fn_node.name,
                "signature": ast.unparse(fn_node.args),
                "docstring": ast.get_docstring(fn_node),
                "start_lineno": fn_node.lineno,
                "end_lineno": getattr(fn_node, "end_lineno", fn_node.lineno),
                "class_name": cls_name,
                "nested_functions": nested,
            })

        for node in tree.body:
            if target_class is None and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == target_func:
                _collect_func_detail(node, None)
            elif isinstance(node, ast.ClassDef) and (target_class is None or node.name == target_class):
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == target_func:
                        _collect_func_detail(child, node.name)

        if not results:
            return {"file_path": meta["rel_path"], "function_name": function_name, "error": "Function not found in file.", "status": "error_not_found"}
        return {"file_path": meta["rel_path"], "function_name": function_name, "details": results, "status": "success"}
    if meta and "error" in meta:
        return meta

    file_id = _helper_get_file_id(manager, norm_path)
    if file_id is None:
        return {"file_path": norm_path, "error": "File not found in workspace or database.", "status": "error_not_found"}

    if target_class:
        query = """
            SELECT f.id, f.name, f.signature, f.docstring, f.start_lineno, f.end_lineno, c.name as class_name
            FROM python_functions f
            LEFT JOIN python_classes c ON f.class_id = c.id
            WHERE f.file_id = ? AND f.name = ? AND c.name = ?
        """
        cursor = manager._execute_read_query(query, (file_id, target_func, target_class))
    else:
        query = """
            SELECT f.id, f.name, f.signature, f.docstring, f.start_lineno, f.end_lineno, c.name as class_name
            FROM python_functions f
            LEFT JOIN python_classes c ON f.class_id = c.id
            WHERE f.file_id = ? AND f.name = ?
        """
        cursor = manager._execute_read_query(query, (file_id, target_func))

    if not cursor:
        return {"error": "DB query failed for function details.", "status": "error_db_query"}

    func_data = cursor.fetchall()
    if not func_data:
        return {"file_path": norm_path, "function_name": function_name, "error": "Function not found in file.", "status": "error_not_found"}

    results = []
    for row in func_data:
        func_details = dict(row)
        function_id = func_details.pop("id")
        nested_cursor = manager._execute_read_query(
            "SELECT name, signature, start_lineno, end_lineno FROM python_functions WHERE parent_function_id = ? ORDER BY start_lineno",
            (function_id,),
        )
        func_details["nested_functions"] = [dict(r) for r in nested_cursor.fetchall()] if nested_cursor else []
        results.append(func_details)

    return {"file_path": norm_path, "function_name": function_name, "details": results, "status": "success"}


# --- Public Tool Functions ---

def list_python_classes(file_path: str) -> str:
    """
    (Low-Cost) Lists all classes declared in a given Python file.

    @param file_path (string): The project-relative path to the Python file to analyze. REQUIRED.
    """
    if not file_path:
        return json.dumps({"error": "Missing 'file_path' parameter.", "status": "error_missing_param"}, indent=2)
    manager = _CodebaseManager()
    return json.dumps(_helper_list_python_classes(manager, file_path), indent=2)


def list_python_functions(file_path: str) -> str:
    """
    (Low-Cost) Lists all top-level functions and class methods (formatted as 'ClassName.method_name') in a Python file.

    @param file_path (string): The project-relative path to the Python file to analyze. REQUIRED.
    """
    if not file_path:
        return json.dumps({"error": "Missing 'file_path' parameter.", "status": "error_missing_param"}, indent=2)
    manager = _CodebaseManager()
    return json.dumps(_helper_list_python_functions(manager, file_path), indent=2)


def get_python_class_details(file_path: str, class_name: str) -> str:
    """
    (Medium-Cost) Retrieves detailed information about a specific class, including its docstring and methods.

    @param file_path (string): The project-relative path to the Python file where the class is defined. REQUIRED.
    @param class_name (string): The name of the class to retrieve details for. REQUIRED.
    """
    if not file_path or not class_name:
        return json.dumps({"error": "Missing 'file_path' or 'class_name' parameter.", "status": "error_missing_param"}, indent=2)
    manager = _CodebaseManager()
    return json.dumps(_helper_get_python_class_details(manager, file_path, class_name), indent=2)


def get_python_function_details(file_path: str, function_name: str) -> str:
    """
    (Medium-Cost) Retrieves detailed information about a function or method (supports 'func_name' or 'ClassName.method_name').

    @param file_path (string): The project-relative path to the Python file where the function is defined. REQUIRED.
    @param function_name (string): The name of the function or 'ClassName.method_name'. REQUIRED.
    """
    if not file_path or not function_name:
        return json.dumps({"error": "Missing 'file_path' or 'function_name' parameter.", "status": "error_missing_param"}, indent=2)
    manager = _CodebaseManager()
    return json.dumps(_helper_get_python_function_details(manager, file_path, function_name), indent=2)
