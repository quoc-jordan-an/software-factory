"""Clone a target into an isolated task workspace.

A local source is cloned, not copied. Uncommitted files stay in the source
working tree and are absent from the task workspace. The factory never deletes
a directory that it did not mark.

One checkout is kept per repository. A later task updates that checkout from
the remote default branch. A second checkout is cloned only when the first is
already in use.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from software_factory.exceptions import WorkspaceError
from software_factory.logging_utils import redact
from software_factory.repository.git import GitWorkspace, github_ssh_url
from software_factory.util import validate_task_id

_ACTIVE = {"running", "awaiting_approval", "failed"}


@dataclass
class PreparedRepo:
    task_dir: Path
    repo_path: Path
    branch: str
    base_branch: str
    source: str
    reused: bool = False


class RepositoryManager:
    def __init__(
        self,
        workspace_root: Path,
        *,
        protected_branches: list[str],
        branch_prefix: str,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.protected_branches = protected_branches
        self.branch_prefix = branch_prefix

    def create(self, task_id: str, repo: str) -> PreparedRepo:
        task_id = validate_task_id(task_id)
        task_dir = (self.workspace_root / task_id).resolve()
        if task_dir.parent != self.workspace_root:
            raise WorkspaceError("task directory escapes the workspace root")
        if task_dir.exists():
            raise WorkspaceError(f"workspace already exists: {task_dir}")
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        task_dir.mkdir(parents=True)
        slot: Path | None = None
        created_slot = False
        try:
            slot, created_slot, reused = self._acquire_checkout(task_id, repo)
            git = GitWorkspace(slot, self.protected_branches)
            git.use_github_ssh_origin()
            base = git.update_default_branch()
            if base == "HEAD":
                raise WorkspaceError("the cloned repository has a detached HEAD and no branch to fork")
            branch = f"{self.branch_prefix}/{task_id}"
            git.checkout_new(branch)
            marker = {
                "task_id": task_id,
                "created_by": "software-factory",
                "source": redact_repo(repo),
                "checkout": str(slot),
            }
            (task_dir / ".software-factory.json").write_text(json.dumps(marker, indent=2), encoding="utf-8")
            return PreparedRepo(
                task_dir=task_dir,
                repo_path=slot,
                branch=branch,
                base_branch=base,
                source=redact_repo(repo),
                reused=reused,
            )
        except Exception:
            if slot is not None:
                if created_slot:
                    shutil.rmtree(slot, ignore_errors=True)
                    self._lock_path(slot).unlink(missing_ok=True)
                else:
                    self._release_lock(slot, task_id)
            shutil.rmtree(task_dir, ignore_errors=True)
            raise

    def cleanup(self, task_id: str) -> None:
        shutil.rmtree(self._owned_task_dir(task_id))

    def cleanup_checkout(self, task_id: str) -> None:
        """Remove the cloned repository and keep the task log and saved state."""

        repo = self._owned_task_dir(task_id) / "repo"
        if repo.exists():
            shutil.rmtree(repo)

    def _acquire_checkout(self, task_id: str, repo: str) -> tuple[Path, bool, bool]:
        key = checkout_key(repo)
        for slot in self._slot_paths(key):
            if slot.exists() and self._is_busy(slot, task_id):
                continue
            if not slot.exists():
                slot.parent.mkdir(parents=True, exist_ok=True)
                try:
                    slot.mkdir()
                except FileExistsError:
                    continue
                self._write_lock(slot, task_id)
                try:
                    self._clone_into(slot, repo)
                except Exception:
                    shutil.rmtree(slot, ignore_errors=True)
                    self._lock_path(slot).unlink(missing_ok=True)
                    raise
                return slot, True, False
            if not self._claim(slot, task_id):
                continue
            return slot, False, True
        raise WorkspaceError(f"no free checkout for {repo}")

    def _slot_paths(self, key: str):
        root = self.workspace_root / "checkouts"
        yield root / key
        for number in range(2, 51):
            yield root / f"{key}--{number}"

    def _is_busy(self, slot: Path, task_id: str) -> bool:
        lock = self._read_lock(slot)
        owner = str(lock.get("task_id")) if lock and lock.get("task_id") else ""
        if (slot / ".git").is_dir():
            git = GitWorkspace(slot, self.protected_branches)
            if git.status().strip() and owner != task_id:
                return True
        if not owner or owner == task_id:
            return False
        return self._task_is_active(owner)

    def _task_is_active(self, task_id: str) -> bool:
        path = self.workspace_root / task_id / "state.json"
        if not path.is_file():
            return True
        try:
            status = json.loads(path.read_text(encoding="utf-8")).get("status")
        except json.JSONDecodeError:
            return True
        return status in _ACTIVE

    def _claim(self, slot: Path, task_id: str) -> bool:
        if self._is_busy(slot, task_id):
            return False
        self._write_lock(slot, task_id)
        return not self._is_busy(slot, task_id)

    def _lock_path(self, slot: Path) -> Path:
        return slot.parent / f"{slot.name}.lock"

    def _write_lock(self, slot: Path, task_id: str) -> None:
        payload = {"task_id": task_id, "created_by": "software-factory"}
        target = self._lock_path(slot)
        temporary = target.with_suffix(".tmp")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temporary, target)

    def _read_lock(self, slot: Path) -> dict | None:
        path = self._lock_path(slot)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"task_id": ""}
        return payload if isinstance(payload, dict) else None

    def _release_lock(self, slot: Path, task_id: str) -> None:
        lock = self._read_lock(slot)
        if lock and lock.get("task_id") == task_id:
            self._lock_path(slot).unlink(missing_ok=True)

    def _clone_into(self, destination: Path, repo: str) -> None:
        """Clone into ``destination``, which already holds the checkout lock."""

        partial = destination.parent / f".{destination.name}.partial"
        if partial.exists():
            shutil.rmtree(partial)
        try:
            self._clone_fresh(partial, repo)
            for child in partial.iterdir():
                child.rename(destination / child.name)
        finally:
            if partial.exists():
                shutil.rmtree(partial, ignore_errors=True)
        if not (destination / ".git").exists():
            raise WorkspaceError("git clone did not produce a repository")

    def _clone_fresh(self, destination: Path, repo: str) -> None:
        if _is_remote(repo):
            _git(["clone", "--no-hardlinks", repo, str(destination)])
            return
        source = Path(repo).expanduser().resolve()
        if not source.exists():
            raise WorkspaceError(f"repository path does not exist: {source}")
        if not (source / ".git").exists():
            raise WorkspaceError(f"not a git repository: {source}")
        before = _status(source)
        _git(["clone", "--no-hardlinks", str(source), str(destination)])
        if _status(source) != before:
            raise WorkspaceError("refusing to continue because the source repository status changed during clone")

    def _owned_task_dir(self, task_id: str) -> Path:
        task_id = validate_task_id(task_id)
        task_dir = (self.workspace_root / task_id).resolve()
        if task_dir.parent != self.workspace_root:
            raise WorkspaceError("refusing to delete a path outside the workspace root")
        marker = task_dir / ".software-factory.json"
        if not marker.is_file():
            raise WorkspaceError("refusing to delete a directory the factory did not create")
        try:
            payload = json.loads(marker.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise WorkspaceError("refusing to delete a workspace with an unreadable marker") from exc
        if payload.get("created_by") != "software-factory" or payload.get("task_id") != task_id:
            raise WorkspaceError("refusing to delete a workspace whose marker does not match")
        return task_dir


def checkout_key(repo: str) -> str:
    """Stable directory name for one remote or local repository."""

    ssh_url = github_ssh_url(repo) if _is_remote(repo) else None
    if ssh_url:
        owner, name = ssh_url.removeprefix("git@github.com:").split("/", 1)
        raw = f"github-{owner}-{name.removesuffix('.git')}"
    elif _is_remote(repo):
        raw = repo
    else:
        raw = str(Path(repo).expanduser().resolve())
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-")
    return slug[:100] or "repo"


def redact_repo(repo: str) -> str:
    return redact(repo)


def _is_remote(repo: str) -> bool:
    return repo.startswith(("https://", "http://", "git@", "ssh://"))


def _git(args: list[str]) -> None:
    process = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if process.returncode != 0:
        detail = redact((process.stderr or process.stdout or "git failed").strip())
        raise WorkspaceError(detail)


def _status(path: Path) -> str:
    process = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=path,
        capture_output=True,
        text=True,
        check=False,
    )
    return process.stdout
