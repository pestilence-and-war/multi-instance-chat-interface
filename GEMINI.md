# Global Environment Execution Rules

## Python Virtual Environment Execution
- Always execute Python scripts, tests, commands, and builds inside the project's local virtual environment (venv, .venv, or env).
- On Windows, prefer .\venv\Scripts\python.exe (or .\.venv\Scripts\python.exe).
- On POSIX systems, prefer ./venv/bin/python (or ./.venv/bin/python).
- If pip packages, py_compile, or pytest are invoked, ensure they are run through the virtual environment's binary (e.g. .\venv\Scripts\python.exe -m pytest ...).
- Do not run global system python for project testing or verification unless explicitly requested.
