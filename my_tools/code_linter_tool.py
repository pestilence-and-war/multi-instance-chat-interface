# my_tools/code_linter_tool.py

import json
import os
import subprocess
import sys

from my_tools.path_security import (
    _build_venv_env,
    _find_cli_executable,
    _resolve_and_validate_path,
)


def _extract_json_array_or_object(raw: str):
    """Extracts the first valid JSON object/array from stdout."""
    if not raw:
        return None
    for idx, ch in enumerate(raw):
        if ch in ("[", "{"):
            try:
                parsed, _ = json.JSONDecoder().raw_decode(raw, idx)
                return parsed
            except json.JSONDecodeError:
                continue
    return None


def lint_code(file_path: str = ".", fix: bool = False) -> str:
    """
    Runs a modern linter (ruff for Python, eslint for JavaScript/TypeScript) on a file or directory in the active workspace.
    Returns structured JSON issues and optional auto-fix status.

    @param file_path (string): Project-relative path to a file or directory to lint. Defaults to '.' (workspace root).
    @param fix (boolean): If True, applies safe auto-fixes (ruff --fix / eslint --fix) before reporting remaining issues. Defaults to False.
    """
    target = file_path.strip() if file_path else "."
    project_root, full_path, rel_path, err = _resolve_and_validate_path(target)
    if err or not project_root or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or "Project root not configured."}, indent=2)

    if not os.path.exists(full_path):
        return json.dumps({"status": "error", "message": f"File or directory not found: {file_path}"}, indent=2)

    is_dir = os.path.isdir(full_path)
    ext = os.path.splitext(full_path)[1].lower() if not is_dir else ""
    run_env, _ = _build_venv_env(project_root)

    try:
        if ext == ".py" or is_dir:
            ruff_exe = _find_cli_executable("ruff", project_root=project_root)
            ruff_base = [ruff_exe] if ruff_exe else [sys.executable, "-m", "ruff"]

            if fix:
                subprocess.run(
                    [*ruff_base, "check", full_path, "--fix"],
                    cwd=project_root,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    env=run_env,
                )

            result = subprocess.run(
                [*ruff_base, "check", full_path, "--output-format", "json"],
                cwd=project_root,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=run_env,
            )

            issues = _extract_json_array_or_object(result.stdout)
            if issues is not None:
                return json.dumps({
                    "status": "success",
                    "linter": "ruff",
                    "target": rel_path,
                    "fix_applied": fix,
                    "issue_count": len(issues),
                    "issues": issues,
                }, indent=2)

            if result.returncode == 0:
                return json.dumps({
                    "status": "success",
                    "linter": "ruff",
                    "target": rel_path,
                    "fix_applied": fix,
                    "issue_count": 0,
                    "issues": [],
                    "message": "No issues found.",
                }, indent=2)

            return json.dumps({
                "status": "error",
                "linter": "ruff",
                "target": rel_path,
                "message": (result.stderr or result.stdout or "Ruff execution failed.").strip(),
            }, indent=2)

        elif ext in (".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"):
            eslint_exe = _find_cli_executable("eslint", project_root=project_root, is_node=True)
            if not eslint_exe:
                return json.dumps({
                    "status": "error",
                    "linter": "eslint",
                    "message": "eslint executable not found in workspace node_modules/.bin or system PATH.",
                }, indent=2)

            cmd = [eslint_exe, full_path, "--format", "json"]
            if fix:
                cmd.append("--fix")

            result = subprocess.run(
                cmd,
                cwd=project_root,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=run_env,
            )

            issues = _extract_json_array_or_object(result.stdout)
            if issues is not None:
                total_messages = sum(len(f.get("messages", [])) for f in issues if isinstance(f, dict))
                return json.dumps({
                    "status": "success",
                    "linter": "eslint",
                    "target": rel_path,
                    "fix_applied": fix,
                    "issue_count": total_messages,
                    "issues": issues,
                }, indent=2)

            if result.returncode == 0:
                return json.dumps({
                    "status": "success",
                    "linter": "eslint",
                    "target": rel_path,
                    "fix_applied": fix,
                    "issue_count": 0,
                    "issues": [],
                    "message": "No issues found.",
                }, indent=2)

            return json.dumps({
                "status": "error",
                "linter": "eslint",
                "target": rel_path,
                "message": (result.stderr or result.stdout or "ESLint execution failed.").strip(),
            }, indent=2)

        else:
            return json.dumps({"status": "error", "message": f"Unsupported file type for linting: {ext}"}, indent=2)

    except subprocess.TimeoutExpired:
        return json.dumps({"status": "error", "message": "Linter execution timed out after 30 seconds."}, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Linter execution failed: {e}"}, indent=2)
