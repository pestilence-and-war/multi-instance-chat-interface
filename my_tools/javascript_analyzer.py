# my_tools/javascript_analyzer.py

import json
import os
import re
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


def _parse_js_live(content: str, construct_type: Optional[str]) -> List[Dict[str, Any]]:
    """Extracts JS constructs via esprima when possible, with regex fallback for modern ES syntax."""
    constructs: List[Dict[str, Any]] = []

    try:
        import esprima

        tree = esprima.parseModule(content, {"loc": True, "tolerant": True})
        for node in getattr(tree, "body", []) or []:
            loc = getattr(node, "loc", None)
            start = loc.start.line if loc else 1
            end = loc.end.line if loc else start
            ntype = getattr(node, "type", "")

            if ntype == "FunctionDeclaration" and getattr(node, "id", None):
                constructs.append({"name": node.id.name, "construct_type": "function", "start_lineno": start, "end_lineno": end})
            elif ntype == "ClassDeclaration" and getattr(node, "id", None):
                constructs.append({"name": node.id.name, "construct_type": "class", "start_lineno": start, "end_lineno": end})
            elif ntype == "ImportDeclaration":
                src = getattr(getattr(node, "source", None), "value", "module")
                constructs.append({"name": src, "construct_type": "import", "start_lineno": start, "end_lineno": end})
            elif ntype in ("ExportNamedDeclaration", "ExportDefaultDeclaration", "ExportAllDeclaration"):
                decl = getattr(node, "declaration", None)
                name = getattr(getattr(decl, "id", None), "name", None) or "default"
                constructs.append({"name": name, "construct_type": "export", "start_lineno": start, "end_lineno": end})
    except Exception:
        # Lightweight line-based fallback for ES2022+ syntax esprima cannot parse
        patterns = [
            ("function", re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)")),
            ("function", re.compile(r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>")),
            ("class", re.compile(r"^(?:export\s+)?class\s+([A-Za-z_$][\w$]*)")),
            ("import", re.compile(r"^import\s+.*?\s+from\s+['\"]([^'\"]+)['\"]")),
            ("export", re.compile(r"^export\s+(?:default\s+)?(?:function|class|const|let|var)?\s*([A-Za-z_$][\w$]*)")),
        ]
        for idx, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            for ctype, pat in patterns:
                m = pat.match(stripped)
                if m:
                    constructs.append({
                        "name": m.group(1) or "default",
                        "construct_type": ctype,
                        "start_lineno": idx,
                        "end_lineno": idx,
                    })
                    break

    if construct_type:
        constructs = [c for c in constructs if c["construct_type"] == construct_type]
    return constructs


def _helper_list_javascript_constructs(
    manager: _CodebaseManager,
    file_path: str,
    construct_type: Optional[str],
) -> Dict[str, Any]:
    norm_path = _normalize_rel_path(file_path)
    _, full_path, rel_path, err = _resolve_and_validate_path(file_path)
    if err and "Security Error" in err:
        return {"file_path": norm_path, "error": err, "status": "error_security"}

    if full_path and os.path.isfile(full_path):
        try:
            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            return {
                "file_path": rel_path,
                "filter": construct_type or "all",
                "constructs": _parse_js_live(content, construct_type),
                "status": "success",
            }
        except Exception as e:
            return {"file_path": rel_path, "error": str(e), "status": "error_read"}

    file_id = _helper_get_file_id(manager, norm_path)
    if file_id is None:
        return {"file_path": norm_path, "error": "File not found in workspace or database.", "status": "error_not_found"}

    query = "SELECT name, construct_type, start_lineno, end_lineno FROM javascript_constructs WHERE file_id = ?"
    params: List[Any] = [file_id]
    if construct_type:
        query += " AND construct_type = ?"
        params.append(construct_type)
    query += " ORDER BY start_lineno"

    cursor = manager._execute_read_query(query, tuple(params))
    if not cursor:
        return {"error": "DB query failed for JavaScript constructs.", "status": "error_db_query"}

    return {
        "file_path": norm_path,
        "filter": construct_type or "all",
        "constructs": [dict(row) for row in cursor.fetchall()],
        "status": "success",
    }


# --- Public Tool Function ---

def list_javascript_constructs(file_path: str, construct_type: Optional[str] = None) -> str:
    """
    Lists all programming constructs or a specific type of construct from a JavaScript file.

    Finds functions, classes, imports, or exports within a given JavaScript file.

    @param file_path (string): The project-relative path to the JavaScript file to analyze. REQUIRED.
    @param construct_type (string): Optional construct filter: 'function', 'class', 'import', or 'export'.
    """
    if not file_path:
        return json.dumps({"error": "Missing required 'file_path' parameter.", "status": "error_missing_param"}, indent=2)

    valid_constructs = {"function", "class", "import", "export", None}
    if construct_type not in valid_constructs:
        return json.dumps({
            "error": f"Invalid 'construct_type' parameter. Must be one of {sorted(c for c in valid_constructs if c is not None)}.",
            "status": "error_invalid_param",
        }, indent=2)

    manager = _CodebaseManager()
    return json.dumps(_helper_list_javascript_constructs(manager, file_path, construct_type), indent=2)
