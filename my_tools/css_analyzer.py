# my_tools/css_analyzer.py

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


def _parse_css_live(content: str) -> List[Dict[str, Any]]:
    """Lightweight CSS rule & selector extractor."""
    cleaned = re.sub(r"/\*.*?\*/", "", content, flags=re.DOTALL)
    rules: List[Dict[str, Any]] = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", cleaned):
        selector_block = match.group(1).strip()
        if not selector_block:
            continue
        start_lineno = content[: match.start()].count("\n") + 1
        end_lineno = content[: match.end()].count("\n") + 1
        selectors = [s.strip() for s in selector_block.split(",") if s.strip()]
        rules.append({
            "selectors": selectors,
            "source_code": match.group(0).strip(),
            "start_lineno": start_lineno,
            "end_lineno": end_lineno,
        })
    return rules


def _helper_list_css_rules(manager: _CodebaseManager, file_path: str) -> Dict[str, Any]:
    norm_path = _normalize_rel_path(file_path)
    _, full_path, rel_path, err = _resolve_and_validate_path(file_path)
    if err and "Security Error" in err:
        return {"file_path": norm_path, "error": err, "status": "error_security"}

    if full_path and os.path.isfile(full_path):
        try:
            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            return {"file_path": rel_path, "rules": _parse_css_live(content), "status": "success"}
        except Exception as e:
            return {"file_path": rel_path, "error": str(e), "status": "error_read"}

    file_id = _helper_get_file_id(manager, norm_path)
    if file_id is None:
        return {"file_path": norm_path, "error": "File not found in workspace or database.", "status": "error_not_found"}

    rules_cursor = manager._execute_read_query(
        "SELECT id, source_code, start_lineno, end_lineno FROM css_rules WHERE file_id = ? ORDER BY start_lineno",
        (file_id,),
    )
    if not rules_cursor:
        return {"error": "DB query failed for CSS rules.", "status": "error_db_query"}

    rules = []
    for rule_row in rules_cursor.fetchall():
        rule_data = dict(rule_row)
        rule_id = rule_data.pop("id")
        selectors_cursor = manager._execute_read_query("SELECT selector_text FROM css_selectors WHERE rule_id = ?", (rule_id,))
        rule_data["selectors"] = [s_row["selector_text"] for s_row in selectors_cursor.fetchall()] if selectors_cursor else []
        rules.append(rule_data)

    return {"file_path": norm_path, "rules": rules, "status": "success"}


# --- Public Tool Function ---

def list_css_rules(file_path: str) -> str:
    """
    (Low-Cost) Lists all rules and their selectors from a given CSS file.

    @param file_path (string): The project-relative path to the CSS file to analyze. REQUIRED.
    """
    if not file_path:
        return json.dumps({"error": "Missing required 'file_path' parameter.", "status": "error_missing_param"}, indent=2)

    manager = _CodebaseManager()
    return json.dumps(_helper_list_css_rules(manager, file_path), indent=2)
