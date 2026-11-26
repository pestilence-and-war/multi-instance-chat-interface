# my_tools/code_searcher.py

import json
import os
import re
from typing import Any, Dict, List, Optional

from my_tools.path_security import EXCLUDED_DIRS, _resolve_and_validate_path

_MAX_SEARCHABLE_FILE_BYTES = 1024 * 1024  # 1 MB


def _iter_searchable_files(project_root: str, target_full_path: str) -> List[tuple[str, str]]:
    """Yields (rel_path, full_path) for live text files under target_full_path."""
    safe_root = os.path.realpath(project_root)
    results = []

    if os.path.isfile(target_full_path):
        rel = os.path.relpath(target_full_path, safe_root).replace("\\", "/")
        return [(rel, target_full_path)]

    if not os.path.isdir(target_full_path):
        return []

    for subdir, dirs, files_in_dir in os.walk(target_full_path, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS)
        for fname in sorted(files_in_dir):
            full_fp = os.path.join(subdir, fname)
            rel_fp = os.path.relpath(full_fp, safe_root).replace("\\", "/")
            results.append((rel_fp, full_fp))
    return results


def _search_live_files(
    project_root: str,
    target_full_path: str,
    search_query: str,
    file_path_filter: Optional[str],
    case_sensitive: bool,
    use_regex: bool,
    max_results: int,
) -> Dict[str, Any]:
    pattern = None
    if use_regex:
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            pattern = re.compile(search_query, flags)
        except re.error as e:
            return {"error": f"Invalid regex pattern: {e}", "status": "error_invalid_regex"}

    needle = search_query if case_sensitive else search_query.lower()
    results = []
    total_matches = 0
    cap = max(1, int(max_results)) if max_results else 100

    for rel_fp, full_fp in _iter_searchable_files(project_root, target_full_path):
        try:
            if os.path.getsize(full_fp) > _MAX_SEARCHABLE_FILE_BYTES:
                continue
            with open(full_fp, "rb") as fb:
                if b"\x00" in fb.read(2048):
                    continue
            with open(full_fp, "r", encoding="utf-8", errors="replace") as f:
                for i, line_text in enumerate(f):
                    matched = (
                        bool(pattern.search(line_text))
                        if pattern is not None
                        else (needle in (line_text if case_sensitive else line_text.lower()))
                    )
                    if matched:
                        total_matches += 1
                        if len(results) < cap:
                            results.append({
                                "file_path": rel_fp,
                                "line_number": i + 1,
                                "line_content": line_text.strip(),
                            })
        except OSError:
            continue

    payload: Dict[str, Any] = {
        "query": search_query,
        "file_path_filter": file_path_filter,
        "case_sensitive": case_sensitive,
        "use_regex": use_regex,
        "total_matches": total_matches,
        "results": results,
        "status": "success",
    }
    if total_matches > len(results):
        payload["truncated"] = True
    return payload


# --- Public Tool Function ---

def search_code(
    search_query: str,
    file_path: Optional[str] = None,
    case_sensitive: bool = False,
    use_regex: bool = False,
    max_results: int = 100,
) -> str:
    """
    Performs a live text or regex search across workspace files, returning matching lines.

    Ideal for finding strings, keywords, function calls, imports, or patterns across
    the entire codebase or within a specific file or subdirectory.

    @param search_query (string): The text string or regex pattern to search for. REQUIRED.
    @param file_path (string): Optional project-relative file or directory path to restrict the search to (e.g., "src/main.py" or "src/").
    @param case_sensitive (boolean): Specifies if the search is case-sensitive. Defaults to False.
    @param use_regex (boolean): If True, treats search_query as a Python regular expression. Defaults to False.
    @param max_results (integer): Maximum number of matching lines to return. Defaults to 100.
    """
    if not search_query:
        return json.dumps({"error": "Missing required parameter 'search_query'.", "status": "error_missing_param"}, indent=2)

    target = file_path.strip() if file_path else "."
    project_root, full_target, rel_target, err = _resolve_and_validate_path(target)
    if err or not project_root or not full_target:
        return json.dumps({"error": err or "Project root not configured.", "status": "error"}, indent=2)

    if not os.path.exists(full_target):
        return json.dumps({"file_path": file_path, "error": "File or directory not found in workspace.", "status": "error_not_found"}, indent=2)

    result_dict = _search_live_files(
        project_root=project_root,
        target_full_path=full_target,
        search_query=search_query,
        file_path_filter=rel_target if file_path else None,
        case_sensitive=case_sensitive,
        use_regex=use_regex,
        max_results=max_results,
    )
    return json.dumps(result_dict, indent=2)
