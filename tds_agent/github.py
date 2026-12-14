from __future__ import annotations

import asyncio
import base64
import json
import re
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any


REPO_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
MAX_FILES = 200
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
SKIP_PARTS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache"}
BLOCKED_NAMES = {
    ".env", ".ssh", ".aws", ".azure", "telegram.session", "id_rsa", "id_ed25519",
    "credentials", "credentials.json", "secrets.json",
}


class GitHubPublisher:
    def __init__(self, token: str, visibility: str = "private"):
        if visibility not in {"private", "public"}:
            raise ValueError("Repository visibility must be private or public")
        self._token = token
        self.visibility = visibility

    async def authenticated_user(self) -> str:
        return await asyncio.to_thread(self._authenticated_user)

    def _authenticated_user(self) -> str:
        user = self._request("GET", "/user")
        login = user.get("login")
        if not isinstance(login, str) or not login:
            raise RuntimeError("GitHub did not return the authenticated account name.")
        return login

    async def create_and_push(
        self,
        workspace: Path,
        name: str,
        description: str,
        paths: list[str],
    ) -> str:
        return await asyncio.to_thread(self._create_and_push, workspace, name, description, paths)

    def _create_and_push(self, workspace: Path, name: str, description: str, paths: list[str]) -> str:
        if not self._token:
            raise ValueError("GitHub publishing is disabled; configure GITHUB_TOKEN.")
        if not REPO_NAME_RE.fullmatch(name) or name in {".", ".."}:
            raise ValueError("Repository name must use 1-100 letters, digits, dots, underscores, or hyphens.")
        files = self._read_files(workspace, paths)
        if not files:
            raise ValueError("Select at least one regular file from the task workspace.")

        owner = self._authenticated_user()
        repo = self._request(
            "POST",
            "/user/repos",
            {
                "name": name,
                "description": description[:350],
                "private": self.visibility == "private",
                "auto_init": True,
            },
        )
        repo_path = f"/repos/{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(name, safe='')}"
        try:
            branch = repo.get("default_branch") or "main"
            branch_path = urllib.parse.quote(branch, safe="")
            ref_path = f"{repo_path}/git/ref/heads/{branch_path}"
            parent_ref = self._request("GET", ref_path)
            parent_sha = parent_ref.get("object", {}).get("sha")
            if not isinstance(parent_sha, str) or not parent_sha:
                raise RuntimeError("GitHub did not return the initialized repository commit.")
            parent_commit = self._request("GET", f"{repo_path}/git/commits/{parent_sha}")
            base_tree = parent_commit.get("tree", {}).get("sha")
            if not isinstance(base_tree, str) or not base_tree:
                raise RuntimeError("GitHub did not return the initialized repository tree.")

            tree_entries = []
            for path, content, executable in files:
                blob = self._request(
                    "POST",
                    repo_path + "/git/blobs",
                    {"content": base64.b64encode(content).decode("ascii"), "encoding": "base64"},
                )
                tree_entries.append({
                    "path": path,
                    "mode": "100755" if executable else "100644",
                    "type": "blob",
                    "sha": blob["sha"],
                })
            tree = self._request(
                "POST",
                repo_path + "/git/trees",
                {"base_tree": base_tree, "tree": tree_entries},
            )
            commit = self._request(
                "POST",
                repo_path + "/git/commits",
                {"message": "Publish selected task files", "tree": tree["sha"], "parents": [parent_sha]},
            )
            self._request(
                "PATCH",
                f"{repo_path}/git/refs/heads/{branch_path}",
                {"sha": commit["sha"], "force": False},
            )
        except Exception as exc:
            raise RuntimeError(
                f"Repository {owner}/{name} was created, but publishing its selected files failed."
            ) from exc
        return str(repo.get("html_url") or f"https://github.com/{owner}/{name}")

    @staticmethod
    def _read_files(workspace: Path, paths: list[str]) -> list[tuple[str, bytes, bool]]:
        if not isinstance(paths, list) or not paths or len(paths) > MAX_FILES:
            raise ValueError(f"Provide 1-{MAX_FILES} explicit workspace file paths.")
        root = workspace.resolve()
        files: list[tuple[str, bytes, bool]] = []
        seen: set[str] = set()
        total = 0
        for raw_path in paths:
            if not isinstance(raw_path, str) or "\\" in raw_path:
                raise ValueError("Repository file paths must be relative POSIX paths.")
            relative = PurePosixPath(raw_path)
            if (
                relative.is_absolute()
                or not relative.parts
                or any(part in {"", ".", ".."} or ":" in part for part in relative.parts)
            ):
                raise ValueError("Repository file paths must stay inside the task workspace.")
            normalized = relative.as_posix()
            if normalized in seen:
                raise ValueError("Duplicate repository file path.")
            seen.add(normalized)
            lower_parts = [part.lower() for part in relative.parts]
            filename = lower_parts[-1]
            blocked = any(part in SKIP_PARTS for part in lower_parts)
            blocked = blocked or filename in BLOCKED_NAMES
            blocked = blocked or (filename.startswith(".env.") and filename != ".env.example")
            blocked = blocked or filename.endswith((".session", ".pem", ".key"))
            if blocked:
                raise ValueError(f"Refusing to publish a sensitive or generated path: {normalized}")
            candidate = root.joinpath(*relative.parts)
            if any(root.joinpath(*relative.parts[:index]).is_symlink() for index in range(1, len(relative.parts) + 1)):
                raise ValueError("Symbolic links cannot be published.")
            resolved = candidate.resolve(strict=True)
            if root not in resolved.parents or not resolved.is_file():
                raise ValueError("Each repository path must name a regular file inside the workspace.")
            size = resolved.stat().st_size
            if size > MAX_FILE_BYTES:
                raise ValueError(f"File exceeds the {MAX_FILE_BYTES // (1024 * 1024)} MiB per-file limit.")
            total += size
            if total > MAX_TOTAL_BYTES:
                raise ValueError(f"Repository files exceed the {MAX_TOTAL_BYTES // (1024 * 1024)} MiB total limit.")
            mode = resolved.stat().st_mode
            files.append((normalized, resolved.read_bytes(), bool(mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))))
        return files

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            "https://api.github.com" + path,
            data=data,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "tds-telegram-agent",
                **({"Content-Type": "application/json"} if data is not None else {}),
            },
        )
        retries = 0
        while True:
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    result = json.loads(response.read())
                    if not isinstance(result, dict):
                        raise RuntimeError("GitHub returned an invalid response.")
                    return result
            except urllib.error.HTTPError as exc:
                if method == "GET" and exc.code in {429, 500, 502, 503, 504} and retries < 2:
                    retries += 1
                    time.sleep(min(2**retries, 4))
                    continue
                details = ""
                try:
                    error_body = json.loads(exc.read(4096))
                except (json.JSONDecodeError, UnicodeDecodeError, OSError):
                    error_body = {}
                if isinstance(error_body, dict):
                    message = error_body.get("message")
                    if isinstance(message, str) and message.strip():
                        details = ": " + " ".join(message.split())[:400]
                raise RuntimeError(
                    f"GitHub API request failed with HTTP {exc.code}{details}."
                ) from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if method == "GET" and retries < 2:
                    retries += 1
                    time.sleep(min(2**retries, 4))
                    continue
                raise RuntimeError("GitHub API request failed due to a network error.") from None
