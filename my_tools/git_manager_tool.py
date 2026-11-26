# my_tools/git_manager_tool.py

import json
from typing import Optional

from git import Repo, exc

from my_tools.path_security import _get_project_root, _resolve_and_validate_path

_MAX_DIFF_CHARS = 50000


def _open_workspace_repo() -> tuple[Optional[Repo], Optional[str], Optional[str]]:
    project_root = _get_project_root()
    if not project_root:
        return None, None, "Project root not configured (CODEBASE_DB_PATH is unset or invalid)."
    try:
        repo = Repo(project_root, search_parent_directories=True)
        return repo, project_root, None
    except exc.InvalidGitRepositoryError:
        return None, project_root, f"Directory '{project_root}' is not inside a Git repository."
    except Exception as e:
        return None, project_root, str(e)


def git_status() -> str:
    """
    Returns the current status of the active workspace's git repository (branch, staged, unstaged, untracked files).
    """
    repo, _, err = _open_workspace_repo()
    if err or not repo:
        return json.dumps({"status": "error", "message": err or "Could not open git repository."}, indent=2)

    try:
        if repo.head.is_detached:
            try:
                branch_name = f"HEAD (detached @ {repo.head.commit.hexsha[:7]})"
            except Exception:
                branch_name = "HEAD (detached)"
        else:
            branch_name = repo.active_branch.name

        has_commits = repo.head.is_valid()
        staged_files = [item.a_path for item in repo.index.diff("HEAD")] if has_commits else [entry[0] for entry in repo.index.entries.keys()]
        unstaged_changes = [item.a_path for item in repo.index.diff(None)]

        status = {
            "repo_root": repo.working_tree_dir,
            "branch": branch_name,
            "is_dirty": repo.is_dirty(untracked_files=True),
            "untracked_files": repo.untracked_files,
            "staged_files": staged_files,
            "unstaged_changes": unstaged_changes,
        }
        return json.dumps({"status": "success", "data": status}, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, indent=2)


def git_diff(file_path: Optional[str] = None, staged: bool = False) -> str:
    """
    Returns the git diff of unstaged (or staged) changes in the active workspace. Optionally for a specific file.

    @param file_path (string): Optional project-relative path to a specific file to diff.
    @param staged (boolean): If True, shows staged changes (--cached) instead of unstaged changes. Defaults to False.
    """
    repo, _, err = _open_workspace_repo()
    if err or not repo:
        return json.dumps({"status": "error", "message": err or "Could not open git repository."}, indent=2)

    target_arg = None
    if file_path:
        _, full_path, _, path_err = _resolve_and_validate_path(file_path)
        if path_err or not full_path:
            return json.dumps({"status": "error", "message": path_err or "Invalid file path."}, indent=2)
        target_arg = full_path

    try:
        args = ["--cached"] if staged else []
        if target_arg:
            args.append("--")
            args.append(target_arg)

        diff_text = repo.git.diff(*args)
        truncated = False
        if len(diff_text) > _MAX_DIFF_CHARS:
            diff_text = diff_text[:_MAX_DIFF_CHARS] + "\n... [DIFF TRUNCATED]"
            truncated = True

        payload = {"status": "success", "staged": staged, "diff": diff_text}
        if truncated:
            payload["truncated"] = True
        return json.dumps(payload, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, indent=2)


def git_commit_history(limit: int = 5) -> str:
    """
    Returns a list of recent commits in the active workspace's git repository.

    @param limit (integer): Number of recent commits to return. Defaults to 5.
    """
    repo, _, err = _open_workspace_repo()
    if err or not repo:
        return json.dumps({"status": "error", "message": err or "Could not open git repository."}, indent=2)

    try:
        if not repo.head.is_valid():
            return json.dumps({"status": "success", "commits": [], "message": "Repository has no commits yet."}, indent=2)

        max_count = max(1, min(100, int(limit))) if limit is not None else 5
        commits = []
        for commit in repo.iter_commits(max_count=max_count):
            commits.append({
                "hash": commit.hexsha,
                "author": commit.author.name,
                "date": commit.authored_datetime.isoformat(),
                "message": commit.message.strip(),
            })
        return json.dumps({"status": "success", "commits": commits}, indent=2)
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)}, indent=2)
