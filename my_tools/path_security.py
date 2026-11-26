# my_tools/path_security.py
import os
import shutil
import sys
from typing import Dict, Optional, Tuple

EXCLUDED_DIRS = frozenset({
    "__pycache__",
    ".git",
    ".svn",
    ".hg",
    "node_modules",
    "venv",
    ".venv",
    "env",
    "__pypackages__",
    "vendor",
    "dist",
    "build",
    ".idea",
    ".vscode",
    "__pydevd_remote_debug_server__",
    "chat_sessions",
    "chat_logs",
    "instance_data",
    "chroma_db",
})


def _get_project_root() -> Optional[str]:
    """
    Determines the project's root workspace directory based on the
    CODEBASE_DB_PATH environment variable.
    """
    workspace_path = os.environ.get("CODEBASE_DB_PATH")
    if not workspace_path:
        return None

    absolute_workspace_path = os.path.abspath(workspace_path)
    if not os.path.isdir(absolute_workspace_path):
        return None

    return absolute_workspace_path


def _is_path_safe(path_to_check: str) -> bool:
    """
    Ensures the path is within the project directory defined by _get_project_root()
    and prevents directory traversal attacks.
    """
    project_root = _get_project_root()
    if not project_root:
        return False

    requested_path = os.path.realpath(os.path.abspath(path_to_check))
    safe_root = os.path.realpath(project_root)
    try:
        return os.path.commonpath([safe_root, requested_path]) == safe_root
    except ValueError:
        # Different drives on Windows (e.g., C:\ vs D:\)
        return False


def _normalize_rel_path(path: str) -> str:
    """
    Normalizes a project-relative path to forward slashes with no leading './'.
    """
    if not path:
        return "."
    norm = path.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.strip("/")
    return norm or "."


def _resolve_and_validate_path(path: str = ".") -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """
    Resolves a project-relative (or already inside-workspace absolute) path against
    the active project root and validates jail safety.

    Returns:
        (project_root, full_path, rel_path, error_message)
    """
    project_root = _get_project_root()
    if not project_root:
        return None, None, None, "Project root not configured (CODEBASE_DB_PATH is unset or invalid)."

    raw_path = (path or ".").strip()
    if raw_path in ("", "."):
        full_path = os.path.realpath(project_root)
        return project_root, full_path, ".", None

    # Support either relative paths (with / or \) or absolute paths inside project_root
    if os.path.isabs(raw_path):
        candidate = os.path.abspath(raw_path)
    else:
        rel_clean = raw_path.replace("\\", "/").lstrip("/")
        candidate = os.path.abspath(os.path.join(project_root, *rel_clean.split("/")))

    if not _is_path_safe(candidate):
        return project_root, None, None, f'Security Error: Path "{path}" is outside the workspace.'

    full_path = os.path.realpath(candidate)
    safe_root = os.path.realpath(project_root)
    rel_path = os.path.relpath(full_path, safe_root).replace("\\", "/")
    return project_root, full_path, rel_path, None


def _resolve_venv_bin(project_root: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """
    Locates a virtual environment inside project_root ('venv', '.venv', or 'env')
    and returns (venv_dir, venv_bin_dir).
    """
    if not project_root:
        return None, None

    for venv_name in ("venv", ".venv", "env"):
        potential_venv = os.path.join(project_root, venv_name)
        if os.path.isdir(potential_venv):
            bin_sub = "Scripts" if sys.platform == "win32" else "bin"
            venv_bin = os.path.join(potential_venv, bin_sub)
            if os.path.isdir(venv_bin):
                return potential_venv, venv_bin
    return None, None


def _build_venv_env(project_root: Optional[str]) -> Tuple[Dict[str, str], Optional[str]]:
    """
    Builds a subprocess environment dictionary with the project's virtual environment
    injected at the front of PATH (if present) and PYTHONPATH cleared for isolation.
    """
    run_env = os.environ.copy()
    venv_dir, venv_bin = _resolve_venv_bin(project_root)
    if venv_dir and venv_bin:
        run_env["VIRTUAL_ENV"] = venv_dir
        run_env["PATH"] = venv_bin + os.pathsep + run_env.get("PATH", "")
        run_env.pop("PYTHONPATH", None)
    return run_env, venv_bin


def _find_cli_executable(name: str, project_root: Optional[str] = None, is_node: bool = False) -> Optional[str]:
    """
    Resolves a CLI executable cleanly across target workspace venv / node_modules,
    the host Python environment's bin directory, and system PATH.
    """
    candidates = []

    if is_node:
        bin_names = [f"{name}.cmd", f"{name}.exe", name] if sys.platform == "win32" else [name]
        if project_root:
            node_bin = os.path.join(project_root, "node_modules", ".bin")
            for b in bin_names:
                candidates.append(os.path.join(node_bin, b))
        for b in bin_names:
            found = shutil.which(b)
            if found:
                candidates.append(found)
    else:
        exe_names = [f"{name}.exe", name] if sys.platform == "win32" else [name]
        _, proj_venv_bin = _resolve_venv_bin(project_root)
        if proj_venv_bin:
            for e in exe_names:
                candidates.append(os.path.join(proj_venv_bin, e))

        host_bin = os.path.dirname(sys.executable)
        for e in exe_names:
            candidates.append(os.path.join(host_bin, e))

        for e in exe_names:
            found = shutil.which(e)
            if found:
                candidates.append(found)

    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate

    return None


def get_db_path() -> Optional[str]:
    """Gets the absolute path to the project database."""
    project_root = _get_project_root()
    if not project_root:
        return None
    return os.path.join(project_root, "project_context.db")
