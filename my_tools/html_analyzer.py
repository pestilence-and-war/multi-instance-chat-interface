# my_tools/html_analyzer.py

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


def _parse_html_live(content: str, element_type: Optional[str]) -> List[Dict[str, Any]]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(content, "lxml")
    elements: List[Dict[str, Any]] = []

    if element_type in (None, "form"):
        for form in soup.find_all("form"):
            elements.append({"type": "form", "details": {"action": form.get("action"), "method": form.get("method"), "id": form.get("id")}})

    if element_type in (None, "link"):
        for link in soup.find_all("link"):
            elements.append({"type": "link", "details": {"rel": link.get("rel"), "href": link.get("href")}})

    if element_type in (None, "script"):
        for script in soup.find_all("script"):
            elements.append({"type": "script", "details": {"src": script.get("src"), "type": script.get("type"), "inline": not bool(script.get("src"))}})

    if element_type in (None, "htmx"):
        for tag in soup.find_all(True):
            hx_attrs = {k: v for k, v in tag.attrs.items() if k.startswith(("hx-", "data-hx-"))}
            if hx_attrs:
                elements.append({"type": "htmx", "details": {"tag": tag.name, "id": tag.get("id"), "attributes": hx_attrs}})

    return elements


def _helper_list_html_elements(manager: _CodebaseManager, file_path: str, element_type: Optional[str]) -> Dict[str, Any]:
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
                "filter": element_type or "all",
                "elements": _parse_html_live(content, element_type),
                "status": "success",
            }
        except Exception as e:
            return {"file_path": rel_path, "error": str(e), "status": "error_read"}

    file_id = _helper_get_file_id(manager, norm_path)
    if file_id is None:
        return {"file_path": norm_path, "error": "File not found in workspace or database.", "status": "error_not_found"}

    query = "SELECT element_type, data FROM html_elements WHERE file_id = ?"
    params: List[Any] = [file_id]
    if element_type:
        query += " AND element_type = ?"
        params.append(element_type)

    cursor = manager._execute_read_query(query, tuple(params))
    if not cursor:
        return {"error": "DB query failed for HTML elements.", "status": "error_db_query"}

    elements = []
    for row in cursor.fetchall():
        try:
            elements.append({"type": row["element_type"], "details": json.loads(row["data"])})
        except (json.JSONDecodeError, TypeError):
            elements.append({"type": row["element_type"], "error": "Could not parse element data.", "raw_data": row["data"]})

    return {"file_path": norm_path, "filter": element_type or "all", "elements": elements, "status": "success"}


# --- Public Tool Function ---

def list_html_elements(file_path: str, element_type: Optional[str] = None) -> str:
    """
    Lists all structural elements or a specific type of element from an HTML file.

    Finds forms, links, scripts, or htmx-specific attributes within a given HTML file.

    @param file_path (string): The project-relative path to the HTML file to analyze. REQUIRED.
    @param element_type (string): Optional element filter: 'form', 'link', 'script', or 'htmx'.
    """
    if not file_path:
        return json.dumps({"error": "Missing required 'file_path' parameter.", "status": "error_missing_param"}, indent=2)

    valid_elements = {"form", "link", "script", "htmx", None}
    if element_type not in valid_elements:
        return json.dumps({
            "error": f"Invalid 'element_type' parameter. Must be one of {sorted(e for e in valid_elements if e is not None)}.",
            "status": "error_invalid_param",
        }, indent=2)

    manager = _CodebaseManager()
    return json.dumps(_helper_list_html_elements(manager, file_path, element_type), indent=2)
