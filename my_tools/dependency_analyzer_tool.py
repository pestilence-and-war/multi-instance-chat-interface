# my_tools/dependency_analyzer_tool.py

import json
import os
import subprocess
import sys
from typing import Any, Dict

from my_tools.path_security import (
    _build_venv_env,
    _resolve_and_validate_path,
)
from my_tools.security_scanner_tool import _extract_json_object, _run_safety_check


def analyze_dependencies(project_path: str = ".") -> str:
    """
    Analyzes active workspace dependencies for vulnerabilities, outdated packages, and broken constraints.
    Checks Python (requirements.txt, pyproject.toml, active venv packages) and Node.js (package.json).

    @param project_path (string): Project-relative path to inspect. Defaults to '.' (workspace root).
    """
    target = project_path.strip() if project_path else "."
    project_root, full_path, rel_path, err = _resolve_and_validate_path(target)
    if err or not project_root or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or "Project root not configured."}, indent=2)

    if not os.path.isdir(full_path):
        return json.dumps({"status": "error", "message": f"Directory not found: {project_path}"}, indent=2)

    run_env, venv_bin = _build_venv_env(project_root)
    results: Dict[str, Any] = {"target": rel_path, "python": None, "nodejs": None}

    # 1. Python Analysis (requirements.txt / pyproject.toml + venv outdated/check)
    req_path = os.path.join(full_path, "requirements.txt")
    pyproject_path = os.path.join(full_path, "pyproject.toml")
    has_req = os.path.isfile(req_path)
    has_pyproject = os.path.isfile(pyproject_path)

    if has_req or has_pyproject or venv_bin:
        py_info: Dict[str, Any] = {
            "manifests_found": [
                name
                for name, exists in (("requirements.txt", has_req), ("pyproject.toml", has_pyproject))
                if exists
            ],
        }
        if has_req:
            py_info["vulnerabilities"] = _run_safety_check(req_path, project_root, run_env)

        python_exe = sys.executable
        if venv_bin:
            venv_py = os.path.join(venv_bin, "python.exe" if sys.platform == "win32" else "python")
            if os.path.isfile(venv_py):
                python_exe = venv_py

        # Run offline-safe dependency consistency check (`pip check`)
        try:
            pip_check = subprocess.run(
                [python_exe, "-m", "pip", "check"],
                cwd=full_path,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                env=run_env,
            )
            py_info["pip_check"] = {
                "ok": pip_check.returncode == 0,
                "output": (pip_check.stdout or pip_check.stderr or "").strip(),
            }
        except Exception as e:
            py_info["pip_check"] = {"error": str(e)}

        # Check outdated packages in the active/project Python environment
        try:
            outdated_proc = subprocess.run(
                [python_exe, "-m", "pip", "list", "--outdated", "--format", "json"],
                cwd=full_path,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=run_env,
            )
            if outdated_proc.returncode == 0 and outdated_proc.stdout.strip():
                outdated_list = json.loads(outdated_proc.stdout)
                py_info["outdated_count"] = len(outdated_list)
                py_info["outdated_packages"] = outdated_list[:50]
                if len(outdated_list) > 50:
                    py_info["outdated_truncated"] = True
            else:
                py_info["outdated_packages"] = []
        except Exception as e:
            py_info["outdated_error"] = str(e)

        results["python"] = py_info

    # 2. Node.js Analysis (package.json)
    pkg_path = os.path.join(full_path, "package.json")
    if os.path.isfile(pkg_path):
        node_info: Dict[str, Any] = {"file": "package.json"}
        try:
            audit_proc = subprocess.run(
                ["npm", "audit", "--json"],
                cwd=full_path,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                shell=(sys.platform == "win32"),
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=run_env,
            )
            audit_data = _extract_json_object(audit_proc.stdout)
            if audit_data is not None:
                node_info["audit_metadata"] = audit_data.get("metadata", {})
                vulns = audit_data.get("vulnerabilities", {})
                if isinstance(vulns, dict):
                    node_info["vulnerability_packages"] = list(vulns.keys())[:50]
                else:
                    node_info["audit"] = audit_data
            else:
                node_info["audit"] = {
                    "message": "Parsing npm audit failed.",
                    "raw": (audit_proc.stdout or audit_proc.stderr or "")[:1000],
                }
        except subprocess.TimeoutExpired:
            node_info["audit_error"] = "npm audit timed out after 30 seconds."
        except Exception as e:
            node_info["audit_error"] = str(e)

        results["nodejs"] = node_info

    if results["python"] is None and results["nodejs"] is None:
        return json.dumps({
            "status": "error",
            "message": "No dependency files (requirements.txt, pyproject.toml, or package.json) or Python venv found.",
        }, indent=2)

    return json.dumps({"status": "success", "results": results}, indent=2)
