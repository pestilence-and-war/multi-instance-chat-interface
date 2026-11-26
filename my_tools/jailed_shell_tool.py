# my_tools/jailed_shell_tool.py

from datetime import datetime
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from typing import Optional

from my_tools.path_security import (
    _build_venv_env,
    _resolve_and_validate_path,
)

# Global tracking for background processes across instances and turns
_GLOBAL_BACKGROUND_PROCESSES = {}


def _check_command_safety(command: str) -> tuple[bool, str]:
    """
    Validates that a shell command does not execute dangerous self-terminating or system-crashing operations.
    """
    cmd_lower = command.lower()

    # 1. Blanket python process kill
    blanket_kill_patterns = [
        r'taskkill\b.*(?:/im|/fi)\s+["\']?python(?:3|w)?(?:\.exe)?["\']?',
        r'(?:pkill|killall)\b.*python',
        r'wmic\s+process\s+where\s+.*name\s*=\s*["\']python(?:\.exe)?["\']\s+delete',
        r'stop-process\b.*-name\s+["\']?python',
    ]
    for pattern in blanket_kill_patterns:
        if re.search(pattern, cmd_lower):
            return False, (
                "Safety Violation: Blanket termination of 'python' processes (e.g., 'taskkill /IM python.exe' or 'pkill python') "
                "is strictly prohibited because the host application itself runs in Python. "
                "To manage services, use 'start_background_service' and 'stop_service(pid)', or terminate the specific child PID directly."
            )

    # 2. Host PID kill
    host_pid = os.getpid()
    host_pid_patterns = [
        rf'taskkill\b.*/pid\s+{host_pid}\b',
        rf'(?:kill|pkill)\b.*(?:\s|-9\s+){host_pid}\b',
        rf'stop-process\b.*-id\s+{host_pid}\b',
        rf'wmic\b.*processid\s*=\s*{host_pid}\b.*delete',
    ]
    for pattern in host_pid_patterns:
        if re.search(pattern, cmd_lower):
            return False, f"Safety Violation: Attempting to terminate host application process PID {host_pid} is prohibited."

    # 3. System reboot/shutdown commands
    system_halt_patterns = [
        r'\bshutdown\s+/[sthrf]\b',
        r'\bshutdown\s+-[hPrf]\b',
        r'\b(?:reboot|init\s+0|init\s+6)\b',
    ]
    for pattern in system_halt_patterns:
        if re.search(pattern, cmd_lower):
            return False, "Safety Violation: System shutdown or reboot commands are prohibited."

    return True, ""


def _prepare_command_for_os(command: str) -> tuple[str, list[str]]:
    """
    Applies cross-platform command normalization (e.g., python3 -> python on Windows)
    and returns (normalized_command, warnings).
    """
    warnings = []
    if sys.platform == "win32":
        # Replace python3 at command start or after command separators (&&, ||, ;, |)
        command = re.sub(r'(^|(?:&&|\|\||[;&|])\s*)python3\b', r'\1python', command)

        # Warn only on single '&' background syntax, not '&&' or stream redirection like '2>&1'
        stripped_redirs = re.sub(r'\d*>&\d+', '', command)
        has_single_amp = bool(re.search(r'(?<!&)&\s*(?!&)', stripped_redirs))
        if has_single_amp and not re.search(r'\bstart\s+/b\b', command, re.IGNORECASE):
            warnings.append(
                "Command contains single '&' on Windows, which runs sequentially (not in background). "
                "Use start_background_service for persistent services."
            )
    return command, warnings


def _resolve_command_cwd(working_directory: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Returns (project_root, cwd_path, error_message)."""
    project_root, full_cwd, _, err = _resolve_and_validate_path(working_directory or ".")
    if err or not project_root or not full_cwd:
        return None, None, err or "Project root not found."
    if not os.path.isdir(full_cwd):
        return project_root, None, f"Working directory not found: {working_directory}"
    return project_root, full_cwd, None


def _kill_process_tree(proc: Optional[subprocess.Popen], pid: int):
    """Terminates a process and its child tree safely across Windows and POSIX."""
    if sys.platform == "win32":
        subprocess.run(
            f"taskkill /F /T /PID {pid}",
            shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    else:
        try:
            os.killpg(pid, signal.SIGTERM)
        except Exception:
            if proc is not None:
                proc.terminate()
            else:
                os.kill(pid, signal.SIGTERM)


def _close_log_handle(proc_data: Optional[dict]):
    if not proc_data:
        return
    handle = proc_data.get("log_handle")
    if handle:
        try:
            handle.close()
        except Exception:
            pass
        proc_data["log_handle"] = None


def execute_command(command: str, timeout: int = 45, working_directory: Optional[str] = None) -> str:
    """
    Executes a shell command within the project workspace.
    Automatically injects the project's virtual environment (if present) and normalizes Windows quirks.

    @param command (string): The command to execute (e.g., 'python app.py', 'npm test'). REQUIRED.
    @param timeout (integer): Timeout in seconds (1 to 300). Defaults to 45.
    @param working_directory (string): Optional project-relative subdirectory to run in.
    """
    project_root, cwd_path, err = _resolve_command_cwd(working_directory)
    if err or not project_root or not cwd_path:
        return json.dumps({"status": "error", "message": err or "Project root not found."}, indent=2)

    is_safe, error_msg = _check_command_safety(command)
    if not is_safe:
        return json.dumps({"status": "error", "message": error_msg}, indent=2)

    command, warnings = _prepare_command_for_os(command)
    timeout_sec = max(1, min(300, int(timeout))) if timeout is not None else 45

    try:
        run_env, _ = _build_venv_env(project_root)
        popen_kwargs = {
            "shell": True,
            "cwd": cwd_path,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": run_env,
        }
        if sys.platform != "win32":
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(command, **popen_kwargs)

        try:
            stdout, stderr = proc.communicate(timeout=timeout_sec)
            result = {
                "status": "success" if proc.returncode == 0 else "error",
                "stdout": stdout.strip() if stdout else "",
                "stderr": stderr.strip() if stderr else "",
                "returncode": proc.returncode,
                "working_directory": cwd_path,
            }
            if warnings:
                result["warnings"] = warnings
            return json.dumps(result, indent=2)

        except subprocess.TimeoutExpired:
            _kill_process_tree(proc, proc.pid)
            stdout, stderr = proc.communicate()
            result = {
                "status": "error",
                "message": (
                    f"Command timed out after {timeout_sec} seconds. "
                    "Persistent processes (like servers) are not supported in execute_command; use start_background_service instead."
                ),
                "stdout": stdout.strip() if stdout else "",
                "stderr": stderr.strip() if stderr else "",
                "working_directory": cwd_path,
            }
            if warnings:
                result["warnings"] = warnings
            return json.dumps(result, indent=2)

    except Exception as e:
        return json.dumps({"status": "error", "message": f"An unexpected error occurred: {e}"}, indent=2)


def start_background_service(command: str, working_directory: Optional[str] = None, instance=None) -> str:
    """
    (High-Cost) Starts a long-running process (like a web server) in the background.
    Streams output to a log file (preventing pipe deadlocks) and verifies the service stays alive briefly on startup.

    @param command (string): The command to run (e.g., 'python -m http.server 8000'). REQUIRED.
    @param working_directory (string): Optional project-relative subdirectory to start the service in.
    @param instance (object): INTERNAL. The calling ChatInstance.
    """
    project_root, cwd_path, err = _resolve_command_cwd(working_directory)
    if err or not project_root or not cwd_path:
        return json.dumps({"status": "error", "message": err or "Project root not found."}, indent=2)

    is_safe, error_msg = _check_command_safety(command)
    if not is_safe:
        return json.dumps({"status": "error", "message": error_msg}, indent=2)

    command, warnings = _prepare_command_for_os(command)

    log_fd, log_path = tempfile.mkstemp(prefix="aatfs_service_", suffix=".log")
    log_handle = os.fdopen(log_fd, "w+", encoding="utf-8", errors="replace")

    try:
        run_env, _ = _build_venv_env(project_root)
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=cwd_path,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=run_env,
            start_new_session=True,
        )

        # Give the process a brief moment to fail fast on syntax/port/import errors
        time.sleep(0.4)
        exit_code = proc.poll()
        if exit_code is not None:
            log_handle.flush()
            log_handle.seek(0)
            startup_output = log_handle.read().strip()
            log_handle.close()
            try:
                os.remove(log_path)
            except OSError:
                pass
            return json.dumps({
                "status": "error",
                "message": f"Service exited immediately with code {exit_code}.",
                "exit_code": exit_code,
                "output": startup_output,
                "command": command,
            }, indent=2)

        proc_info = {
            "process": proc,
            "command": command,
            "working_directory": cwd_path,
            "started_at": datetime.now().isoformat(),
            "log_path": log_path,
            "log_handle": log_handle,
        }

        _GLOBAL_BACKGROUND_PROCESSES[proc.pid] = proc_info
        if instance and hasattr(instance, "_background_processes"):
            instance._background_processes[proc.pid] = proc_info

        payload = {
            "status": "success",
            "message": "Service started successfully.",
            "pid": proc.pid,
            "command": command,
            "working_directory": cwd_path,
        }
        if warnings:
            payload["warnings"] = warnings
        return json.dumps(payload, indent=2)

    except Exception as e:
        try:
            log_handle.close()
            if os.path.exists(log_path):
                os.remove(log_path)
        except Exception:
            pass
        return json.dumps({"status": "error", "message": f"Failed to start service: {e}"}, indent=2)


def get_service_logs(pid: int, tail_lines: int = 50, instance=None) -> str:
    """
    (Low-Cost) Reads the recent stdout/stderr log output of a background service started with start_background_service.

    @param pid (integer): The PID of the background service. REQUIRED.
    @param tail_lines (integer): Number of recent log lines to return. Defaults to 50.
    @param instance (object): INTERNAL. The calling ChatInstance.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return json.dumps({"status": "error", "message": f"Invalid PID: {pid}"}, indent=2)

    proc_data = _GLOBAL_BACKGROUND_PROCESSES.get(pid)
    if not proc_data and instance and hasattr(instance, "_background_processes"):
        proc_data = instance._background_processes.get(pid)

    if not proc_data:
        return json.dumps({"status": "error", "message": f"No tracked background service found with PID {pid}."}, indent=2)

    proc = proc_data.get("process")
    exit_code = proc.poll() if proc else None
    log_path = proc_data.get("log_path")

    if not log_path or not os.path.exists(log_path):
        return json.dumps({
            "status": "success",
            "pid": pid,
            "is_running": exit_code is None,
            "exit_code": exit_code,
            "logs": "",
            "message": "No log file available for this service.",
        }, indent=2)

    try:
        if proc_data.get("log_handle"):
            try:
                proc_data["log_handle"].flush()
            except Exception:
                pass
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
        n = max(1, int(tail_lines)) if tail_lines is not None else 50
        recent = all_lines[-n:]
        return json.dumps({
            "status": "success",
            "pid": pid,
            "is_running": exit_code is None,
            "exit_code": exit_code,
            "lines_returned": len(recent),
            "total_lines": len(all_lines),
            "logs": "".join(recent),
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error reading service logs: {e}"}, indent=2)


def stop_service(pid: int, instance=None) -> str:
    """
    Stops a background service using its Process ID (PID).

    @param pid (integer): The PID of the service to stop. REQUIRED.
    @param instance (object): INTERNAL. The calling ChatInstance.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return json.dumps({"status": "error", "message": f"Invalid PID: {pid}"}, indent=2)

    if pid == os.getpid():
        return json.dumps({"status": "error", "message": "Safety Violation: Cannot terminate host application process."})

    if pid <= 0:
        return json.dumps({"status": "error", "message": f"Invalid PID: {pid}"})

    proc_data = _GLOBAL_BACKGROUND_PROCESSES.pop(pid, None)
    if instance and hasattr(instance, "_background_processes"):
        inst_data = instance._background_processes.pop(pid, None)
        if not proc_data:
            proc_data = inst_data

    cmd_desc = proc_data["command"] if proc_data else f"PID {pid}"

    try:
        if sys.platform == "win32":
            res = subprocess.run(
                f"taskkill /F /T /PID {pid}",
                shell=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if res.returncode != 0 and "not found" in res.stderr.lower():
                _close_log_handle(proc_data)
                return json.dumps({"status": "error", "message": f"Process {pid} was not found or has already exited."}, indent=2)
        else:
            _kill_process_tree(proc_data.get("process") if proc_data else None, pid)

        _close_log_handle(proc_data)
        if proc_data and proc_data.get("log_path") and os.path.exists(proc_data["log_path"]):
            try:
                os.remove(proc_data["log_path"])
            except OSError:
                pass

        return json.dumps({
            "status": "success",
            "message": f"Service {pid} ({cmd_desc}) stopped.",
        }, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Error stopping service: {e}"}, indent=2)


def list_active_services(instance=None) -> str:
    """
    Lists all background services currently running in this chat session.

    @param instance (object): INTERNAL. The calling ChatInstance.
    """
    services = []
    to_remove = []

    all_procs = dict(_GLOBAL_BACKGROUND_PROCESSES)
    if instance and hasattr(instance, "_background_processes"):
        all_procs.update(instance._background_processes)

    for pid, data in all_procs.items():
        proc = data.get("process")
        if proc and proc.poll() is not None:
            to_remove.append(pid)
        else:
            services.append({
                "pid": pid,
                "command": data.get("command", ""),
                "working_directory": data.get("working_directory", ""),
                "started_at": data.get("started_at", ""),
            })

    for pid in to_remove:
        dead_data = _GLOBAL_BACKGROUND_PROCESSES.pop(pid, None)
        if instance and hasattr(instance, "_background_processes"):
            inst_dead = instance._background_processes.pop(pid, None)
            dead_data = dead_data or inst_dead
        _close_log_handle(dead_data)

    return json.dumps({
        "status": "success",
        "active_services": services,
    }, indent=2)


def jailed_pytest(test_file: str = "", pytest_args: str = "") -> str:
    """(High-Cost) Safely executes pytest against a test file, directory, or the whole project workspace.
    Runs 'pytest' inside the project's virtual environment (or host Python if none) and returns structured output.

    @param test_file (string): Optional project-relative path to a pytest file or directory (e.g., 'tests/' or 'tests/test_app.py'). Defaults to '.' (all tests).
    @param pytest_args (string): Optional extra pytest CLI flags (e.g., '-k test_login -x').
    """
    target = test_file.strip() if test_file else "."
    project_root, full_path, rel_path, err = _resolve_and_validate_path(target)
    if err or not project_root or not full_path or not rel_path:
        return json.dumps({"status": "error", "message": err or "Project root not found."}, indent=2)

    if not os.path.exists(full_path):
        return json.dumps({"status": "error", "message": f"Test target not found: {target}"}, indent=2)

    try:
        run_env, venv_bin = _build_venv_env(project_root)
        python_exe = sys.executable
        if venv_bin:
            candidate = os.path.join(venv_bin, "python.exe" if sys.platform == "win32" else "python")
            if os.path.isfile(candidate):
                python_exe = candidate

        cmd = [python_exe, "-m", "pytest"]
        if rel_path != ".":
            cmd.append(rel_path)
        cmd.extend(["-v", "--tb=short"])
        if pytest_args:
            cmd.extend(shlex.split(pytest_args, posix=(sys.platform != "win32")))

        result = subprocess.run(
            cmd,
            cwd=project_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            env=run_env,
        )

        return json.dumps({
            "status": "success" if result.returncode == 0 else "fail",
            "exit_code": result.returncode,
            "target": rel_path,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }, indent=2)

    except subprocess.TimeoutExpired:
        return json.dumps({"status": "error", "message": "Test execution timed out after 120 seconds."}, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Unexpected error during pytest execution: {e}"}, indent=2)
