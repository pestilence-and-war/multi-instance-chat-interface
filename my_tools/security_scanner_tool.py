# my_tools/security_scanner_tool.py

import json
import os
import subprocess
import sys
from typing import Any, Dict, Optional

from my_tools.path_security import (
    _build_venv_env,
    _find_cli_executable,
    _resolve_and_validate_path,
)

_BANDIT_EXCLUDES = "venv,.venv,env,node_modules,.git,__pycache__,dist,build"


def _extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    """Extracts the first valid JSON object from noisy CLI output."""
    if not raw:
        return None
    for idx, ch in enumerate(raw):
        if ch == "{":
            try:
                parsed, _ = json.JSONDecoder().raw_decode(raw, idx)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    return None


def _summarize_safety_report(raw_data: Dict[str, Any], max_vulns: int = 50) -> Dict[str, Any]:
    """Compacts Safety's 600KB+ JSON report into an actionable summary."""
    vulns = raw_data.get("vulnerabilities", []) or []
    summarized_vulns = []
    for v in vulns[:max_vulns]:
        advisory = (v.get("advisory") or "").strip()
        if len(advisory) > 260:
            advisory = advisory[:260] + "..."
        summarized_vulns.append({
            "vulnerability_id": v.get("vulnerability_id"),
            "package_name": v.get("package_name"),
            "analyzed_version": v.get("analyzed_version"),
            "vulnerable_spec": v.get("vulnerable_spec"),
            "cve": v.get("CVE") or v.get("cve"),
            "advisory": advisory,
        })

    remediations = {}
    for pkg, rem in (raw_data.get("remediations") or {}).items():
        if isinstance(rem, dict):
            remediations[pkg] = {
                "current_version": rem.get("current_version"),
                "recommended_version": rem.get("recommended_version"),
                "other_recommended_versions": rem.get("other_recommended_versions", []),
            }

    summary = {
        "scanned_packages_count": len(raw_data.get("scanned_packages") or {}),
        "affected_packages_count": len(raw_data.get("affected_packages") or {}),
        "total_vulnerabilities": len(vulns),
        "vulnerabilities": summarized_vulns,
        "remediations": remediations,
    }
    if len(vulns) > max_vulns:
        summary["truncated"] = True
    return summary


def _run_safety_check(req_path: str, project_root: str, run_env: Dict[str, str]) -> Dict[str, Any]:
    """Shared helper to run Safety vulnerability check cleanly against a requirements file."""
    safety_exe = _find_cli_executable("safety", project_root=project_root)
    cmd_base = [safety_exe] if safety_exe else [sys.executable, "-m", "safety"]
    cmd = [*cmd_base, "--disable-optional-telemetry", "check", "--file", req_path, "--output", "json"]

    try:
        proc = subprocess.run(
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
        parsed = _extract_json_object(proc.stdout) or _extract_json_object(proc.stderr)
        if parsed is not None:
            return _summarize_safety_report(parsed)
        return {
            "error": "Failed to parse Safety output",
            "returncode": proc.returncode,
            "raw": (proc.stdout or proc.stderr or "")[:1000],
        }
    except subprocess.TimeoutExpired:
        return {"error": "Safety scan timed out after 30 seconds."}
    except Exception as e:
        return {"error": str(e)}


def run_security_audit(path: str = ".") -> str:
    """
    Runs security audits on the specified workspace path using Bandit (for Python SAST)
    and Safety (for requirements.txt dependency vulnerabilities).

    @param path (string): Project-relative path to the directory or file to audit. Defaults to '.' (workspace root).
    """
    target = path.strip() if path else "."
    project_root, full_path, rel_path, err = _resolve_and_validate_path(target)
    if err or not project_root or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or "Project root not configured."}, indent=2)

    if not os.path.exists(full_path):
        return json.dumps({"status": "error", "message": f"Path not found: {path}"}, indent=2)

    run_env, _ = _build_venv_env(project_root)
    results: Dict[str, Any] = {"target": rel_path, "bandit": None, "safety": None}

    # 1. Run Bandit
    if full_path.endswith(".py") or os.path.isdir(full_path):
        try:
            bandit_exe = _find_cli_executable("bandit", project_root=project_root)
            bandit_base = [bandit_exe] if bandit_exe else [sys.executable, "-m", "bandit"]
            cmd = [*bandit_base, "-r", full_path, "-f", "json", "-q", "-x", _BANDIT_EXCLUDES]
            process = subprocess.run(
                cmd,
                cwd=project_root,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                env=run_env,
            )
            parsed_bandit = _extract_json_object(process.stdout)
            if parsed_bandit is not None:
                findings = parsed_bandit.get("results", []) or []
                results["bandit"] = {
                    "issue_count": len(findings),
                    "issues": findings[:50],
                    "metrics_totals": (parsed_bandit.get("metrics") or {}).get("_totals", {}),
                }
                if len(findings) > 50:
                    results["bandit"]["truncated"] = True
            else:
                results["bandit"] = {
                    "error": "Failed to parse Bandit output",
                    "raw": (process.stderr or process.stdout or "")[:1000],
                }
        except subprocess.TimeoutExpired:
            results["bandit"] = {"error": "Bandit scan timed out after 60 seconds."}
        except Exception as e:
            results["bandit"] = {"error": str(e)}

    # 2. Run Safety (if requirements.txt exists in the audited directory)
    req_path = os.path.join(full_path, "requirements.txt") if os.path.isdir(full_path) else None
    if req_path and os.path.isfile(req_path):
        results["safety"] = _run_safety_check(req_path, project_root, run_env)

    return json.dumps({"status": "success", "results": results}, indent=2)
