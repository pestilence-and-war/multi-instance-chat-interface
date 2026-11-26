# my_tools/parsing_utils.py
import ast
import sys


def _get_source_segment(source_code: str, node: ast.AST) -> str | None:
    """A compatibility wrapper for ast.get_source_segment."""
    if sys.version_info >= (3, 8):
        return ast.get_source_segment(source_code, node)
    lines = source_code.splitlines()
    start = node.lineno - 1
    end = getattr(node, "end_lineno", start)
    return "\n".join(lines[start:end])


def _extract_decorators(node: ast.AST) -> str | None:
    decorator_list = getattr(node, "decorator_list", None) or []
    if not decorator_list:
        return None
    parts = []
    for dec in decorator_list:
        try:
            parts.append(ast.unparse(dec).strip())
        except Exception:
            pass
    return ", ".join(parts) if parts else None


def _parse_python_file(filepath: str, content: str) -> dict:
    """
    Parses the content of a Python file and extracts structured data.
    """
    file_data = {
        "path": filepath,
        "type": "python",
        "imports": [],
        "classes": {},
        "functions": {},
        "full_content": content,
    }
    try:
        tree = ast.parse(content)
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                child.parent = node
        file_data["docstring"] = ast.get_docstring(tree)
    except SyntaxError as e:
        file_data.update({"type": "python_error", "error": str(e)})
        return file_data

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            file_data["imports"].append(ast.unparse(node).strip())
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func_name = node.name
            file_data["functions"][func_name] = {
                "name": func_name,
                "signature": ast.unparse(node.args),
                "docstring": ast.get_docstring(node),
                "decorators": _extract_decorators(node),
                "source_code": _get_source_segment(content, node),
                "start_lineno": node.lineno,
                "end_lineno": getattr(node, "end_lineno", node.lineno),
            }
        elif isinstance(node, ast.ClassDef):
            class_name = node.name
            file_data["classes"][class_name] = {
                "name": class_name,
                "docstring": ast.get_docstring(node),
                "source_code": _get_source_segment(content, node),
                "start_lineno": node.lineno,
                "end_lineno": getattr(node, "end_lineno", node.lineno),
                "methods": {},
            }
            for sub_node in node.body:
                if isinstance(sub_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    method_name = sub_node.name
                    file_data["classes"][class_name]["methods"][method_name] = {
                        "name": method_name,
                        "signature": ast.unparse(sub_node.args),
                        "docstring": ast.get_docstring(sub_node),
                        "decorators": _extract_decorators(sub_node),
                        "source_code": _get_source_segment(content, sub_node),
                        "start_lineno": sub_node.lineno,
                        "end_lineno": getattr(sub_node, "end_lineno", sub_node.lineno),
                    }
    return file_data


def _insert_file_data(cursor, file_details: dict):
    """
    Inserts structured file data into the database.
    """
    line_count = len(file_details.get("full_content", "").splitlines()) or 1
    cursor.execute(
        "INSERT INTO files (path, type, full_content, docstring, start_lineno, end_lineno) VALUES (?, ?, ?, ?, ?, ?)",
        (
            file_details["path"],
            file_details["type"],
            file_details.get("full_content"),
            file_details.get("docstring"),
            1,
            line_count,
        ),
    )
    file_id = cursor.lastrowid

    if file_details["type"] == "python":
        for imp in file_details.get("imports", []):
            cursor.execute("INSERT INTO python_imports (file_id, import_statement) VALUES (?, ?)", (file_id, imp))
        for class_data in file_details.get("classes", {}).values():
            cursor.execute(
                "INSERT INTO python_classes (file_id, name, docstring, source_code, start_lineno, end_lineno) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    file_id,
                    class_data["name"],
                    class_data["docstring"],
                    class_data["source_code"],
                    class_data["start_lineno"],
                    class_data["end_lineno"],
                ),
            )
            class_id = cursor.lastrowid
            for method_data in class_data.get("methods", {}).values():
                cursor.execute(
                    "INSERT INTO python_functions (file_id, class_id, name, signature, docstring, decorators, source_code, start_lineno, end_lineno) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        file_id,
                        class_id,
                        method_data["name"],
                        method_data["signature"],
                        method_data["docstring"],
                        method_data.get("decorators"),
                        method_data["source_code"],
                        method_data["start_lineno"],
                        method_data["end_lineno"],
                    ),
                )
        for func_data in file_details.get("functions", {}).values():
            cursor.execute(
                "INSERT INTO python_functions (file_id, name, signature, docstring, decorators, source_code, start_lineno, end_lineno) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    file_id,
                    func_data["name"],
                    func_data["signature"],
                    func_data["docstring"],
                    func_data.get("decorators"),
                    func_data["source_code"],
                    func_data["start_lineno"],
                    func_data["end_lineno"],
                ),
            )
