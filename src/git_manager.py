"""Publish public product repositories as the harness bot identity."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

from src.config import LEDGER_PATH, WORKSPACES, env

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"
_PENDING_SHA = "PENDING_COMMIT_SHA"


class GitError(RuntimeError):
    pass


def _scrub(text: str) -> str:
    token = env("HARNESS_GITHUB_TOKEN")
    if token and token in text:
        text = text.replace(token, "[redacted]")
    return text


def _one_line(text: str, limit: int = 120) -> str:
    cleaned = " ".join(str(text or "").split()).replace("#", "")
    cleaned = cleaned.strip()
    return (cleaned[:limit] or "verified delivery").strip()


def _slug(client_name: str, run_id: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (client_name or "product").lower()).strip("-")
    base = (base[:40] or "product").strip("-")
    suffix = re.sub(r"[^a-z0-9]", "", (run_id or "run").lower())[:8] or "run"
    return f"{base}-{suffix}"


def _safe_workspace(product_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", product_id or "product").strip("-") or "product"
    path = (WORKSPACES / safe).resolve()
    root = WORKSPACES.resolve()
    if path != root and root not in path.parents:
        raise GitError(f"Refusing workspace path outside {root}")
    return path


def _bot_identity() -> tuple[str, str, str]:
    token = env("HARNESS_GITHUB_TOKEN")
    username = env("HARNESS_GITHUB_USERNAME")
    email = env("HARNESS_GITHUB_EMAIL")
    placeholders = ("paste_your", "your_bot", "your_openai", "your_")
    if (
        not token
        or not username
        or not email
        or any(token.startswith(item) or item in token for item in ("paste_your", "your_bot"))
        or any(item in username for item in placeholders[:2])
        or "your_bot" in email
        or email.startswith("your_")
    ):
        raise GitError(
            "Set HARNESS_GITHUB_TOKEN, HARNESS_GITHUB_USERNAME, and HARNESS_GITHUB_EMAIL "
            "to the bot identity before publishing a product repository."
        )
    return token, username, email


def _write_recorded_sha(path: Path, feature_sha: str) -> None:
    text = path.read_text(encoding="utf-8").replace(_PENDING_SHA, feature_sha)
    path.write_text(text, encoding="utf-8", newline="\n")


def _append_ledger(entry: dict) -> None:
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")


class GitManager:
    async def _run_git(self, args: list[str], cwd: Path, check: bool = True) -> str:
        return await asyncio.to_thread(self._git, args, cwd, check)

    async def _run_github(
        self, method: str, path: str, token: str, payload: dict | None = None
    ) -> httpx.Response:
        return await asyncio.to_thread(self._github, method, path, token, payload)

    async def create_product_repo_and_release(
        self,
        product_id: str,
        client_name: str,
        run_id: str,
        summary: str,
        issue_title: str,
        issue_body: str,
        files: dict[str, str],
        version: str = "1.0.0",
    ) -> dict:
        token, username, email = _bot_identity()
        repo_name = _slug(client_name or product_id, run_id)
        repo = await self._create_or_get_repo(
            token,
            username,
            repo_name,
            f"{client_name} verified delivery ({product_id})",
        )
        return await self._release_into_repo(
            token=token,
            username=username,
            email=email,
            repo_name=repo_name,
            html_url=repo["html_url"],
            clone_url=repo["clone_url"],
            product_id=product_id,
            client_name=client_name,
            run_id=run_id,
            summary=_one_line(summary),
            issue_title=issue_title,
            issue_body=issue_body,
            files=files,
            version=version,
            kind="new_product",
        )

    async def push_change_order(
        self,
        product_id: str,
        client_name: str,
        run_id: str,
        summary: str,
        issue_title: str,
        issue_body: str,
        files: dict[str, str],
        version: str,
        repo_url: str | None = None,
    ) -> dict:
        """Open the next issue, commit the policy change, and return the new SHA."""
        token, username, email = _bot_identity()
        owner, repo_name = self._repo_from_url(repo_url, username, client_name or product_id, run_id)
        html_url = repo_url or f"https://github.com/{owner}/{repo_name}"
        clone_url = f"https://github.com/{owner}/{repo_name}.git"
        return await self._release_into_repo(
            token=token,
            username=username,
            email=email,
            repo_name=repo_name,
            html_url=html_url,
            clone_url=clone_url,
            product_id=product_id,
            client_name=client_name,
            run_id=run_id,
            summary=_one_line(summary),
            issue_title=issue_title,
            issue_body=issue_body,
            files=files,
            version=version,
            kind="change",
        )

    def _repo_from_url(
        self, repo_url: str | None, username: str, client_name: str, run_id: str
    ) -> tuple[str, str]:
        if repo_url:
            cleaned = repo_url.rstrip("/").removesuffix(".git")
            parts = [part for part in cleaned.split("/") if part]
            if len(parts) >= 2:
                return parts[-2], parts[-1]
        return username, _slug(client_name, run_id)

    async def _create_or_get_repo(
        self, token: str, username: str, repo_name: str, description: str
    ) -> dict:
        response = await self._run_github(
            "POST",
            "/user/repos",
            token,
            {"name": repo_name, "description": description[:350], "private": False, "auto_init": False},
        )
        if response.status_code in (200, 201):
            body = response.json()
            return {"html_url": body["html_url"], "clone_url": body["clone_url"]}
        if response.status_code == 422:
            existing = await self._run_github("GET", f"/repos/{username}/{repo_name}", token)
            if existing.status_code == 200:
                body = existing.json()
                logger.info("reusing existing public repo %s", body.get("html_url"))
                return {"html_url": body["html_url"], "clone_url": body["clone_url"]}
        raise GitError(
            f"GitHub repo create failed ({response.status_code}): {_scrub(response.text[:400])}"
        )

    async def _create_issue(self, token: str, username: str, repo_name: str, title: str, body: str) -> int:
        response = await self._run_github(
            "POST",
            f"/repos/{username}/{repo_name}/issues",
            token,
            {"title": _one_line(title, 240), "body": body[:60000]},
        )
        if response.status_code not in (200, 201):
            raise GitError(
                f"GitHub issue create failed ({response.status_code}): {_scrub(response.text[:400])}"
            )
        number = response.json().get("number")
        if not isinstance(number, int):
            raise GitError("GitHub issue response did not include a number")
        return number

    def _github(self, method: str, path: str, token: str, payload: dict | None = None) -> httpx.Response:
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "verified-delivery-harness",
        }
        last: httpx.Response | None = None
        for attempt in range(3):
            response = httpx.request(
                method,
                f"{GITHUB_API}{path}",
                headers=headers,
                json=payload,
                timeout=30.0,
            )
            last = response
            if response.status_code not in (502, 503, 504) or attempt == 2:
                return response
        return last  # type: ignore[return-value]

    async def _release_into_repo(
        self,
        token: str,
        username: str,
        email: str,
        repo_name: str,
        html_url: str,
        clone_url: str,
        product_id: str,
        client_name: str,
        run_id: str,
        summary: str,
        issue_title: str,
        issue_body: str,
        files: dict[str, str],
        version: str,
        kind: str,
    ) -> dict:
        issue_number = await self._create_issue(token, username, repo_name, issue_title, issue_body)
        workspace = await self._ensure_checkout(
            product_id,
            clone_url,
            username,
            email,
            clone_existing=kind == "change",
        )
        await self._configure_identity(workspace, username, email)
        await asyncio.to_thread(self._write_files, workspace, files)
        await asyncio.to_thread(self._add_release_section, workspace, version, issue_number, run_id)
        message = f"feat: {summary} (closes #{issue_number}, run: {run_id})"
        feature_sha = await self._commit_with_sha(workspace, message)
        await self._push(workspace, username, token, repo_name)
        await asyncio.to_thread(
            _append_ledger,
            {
                "ts": datetime.now(timezone.utc).isoformat(),
                "action": kind,
                "product_id": product_id,
                "client_name": client_name,
                "run_id": run_id,
                "version": version,
                "repo_url": html_url,
                "commit_sha": feature_sha,
                "issue_number": issue_number,
                "summary": summary,
            }
        )
        logger.info("published %s issue=#%s sha=%s", html_url, issue_number, feature_sha)
        return {"repo_url": html_url, "commit_sha": feature_sha, "issue_number": issue_number}

    async def _ensure_checkout(
        self,
        product_id: str,
        clone_url: str,
        username: str,
        email: str,
        clone_existing: bool,
    ) -> Path:
        workspace = _safe_workspace(product_id)
        workspace.parent.mkdir(parents=True, exist_ok=True)
        if (workspace / ".git").is_dir():
            return workspace
        if clone_existing and not workspace.exists():
            cloned = await self._run_git(
                ["clone", clone_url, str(workspace)],
                workspace.parent,
                check=False,
            )
            if (workspace / ".git").is_dir():
                return workspace
            logger.info("clone did not produce a repo (%s)", _scrub(cloned)[:180])
        workspace.mkdir(parents=True, exist_ok=True)
        await self._init_main(workspace)
        await self._configure_identity(workspace, username, email)
        return workspace

    async def _init_main(self, workspace: Path) -> None:
        try:
            await self._run_git(["init", "-b", "main"], workspace)
        except GitError:
            await self._run_git(["init"], workspace)
            await self._run_git(["checkout", "-B", "main"], workspace)

    async def _configure_identity(self, workspace: Path, username: str, email: str) -> None:
        await self._run_git(["config", "user.name", username], workspace)
        await self._run_git(["config", "user.email", email], workspace)
        await self._run_git(["config", "commit.gpgsign", "false"], workspace)
        await self._run_git(["config", "core.autocrlf", "false"], workspace)

    def _write_files(self, workspace: Path, files: dict[str, str]) -> None:
        root = workspace.resolve()
        for relative, content in files.items():
            if relative == "RELEASES.md":
                continue
            path = (workspace / relative).resolve()
            if path != root and root not in path.parents:
                raise GitError(f"Refusing to write outside the workspace: {relative}")
            path.parent.mkdir(parents=True, exist_ok=True)
            text = content.replace("\r\n", "\n")
            if not text.endswith("\n"):
                text += "\n"
            path.write_text(text, encoding="utf-8", newline="\n")

    def _add_release_section(self, workspace: Path, version: str, issue_number: int, run_id: str) -> None:
        path = workspace / "RELEASES.md"
        existing = path.read_text(encoding="utf-8") if path.exists() else "# Releases\n"
        heading = f"## {version}\n"
        requirement_lines = ""
        requirements_path = workspace / "REQUIREMENTS.md"
        if requirements_path.exists():
            requirement_lines = "\n".join(
                f"  {line}" if line.startswith("- ") else f"  - {line}"
                for line in requirements_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        block = (
            f"{heading}\n"
            f"- version: {version}\n"
            f"- issue: #{issue_number}\n"
            f"- run_id: {run_id}\n"
            f"- commit_sha: {_PENDING_SHA}\n"
            f"- requirements:\n{requirement_lines}\n"
        )
        if heading in existing:
            pattern = re.compile(
                rf"## {re.escape(version)}\n.*?- commit_sha:.*(?:\n|$)",
                re.S,
            )
            updated = pattern.sub(block, existing, count=1)
            text = updated if updated != existing else existing.rstrip() + "\n\n" + block
        else:
            text = existing.rstrip() + "\n\n" + block
        path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8", newline="\n")

    async def _commit_with_sha(self, workspace: Path, message: str) -> str:
        await self._run_git(["add", "."], workspace)
        await self._run_git(["commit", "-m", message], workspace)
        feature_sha = (await self._run_git(["rev-parse", "HEAD"], workspace)).strip()
        if len(feature_sha) != 40:
            raise GitError(f"git rev-parse HEAD returned {feature_sha!r}")
        await asyncio.to_thread(_write_recorded_sha, workspace / "RELEASES.md", feature_sha)
        await self._run_git(["add", "RELEASES.md"], workspace)
        porcelain = (await self._run_git(["status", "--porcelain"], workspace)).strip()
        if porcelain:
            # The feature commit cannot contain its own SHA. Record that SHA on main
            # with the same message so the published RELEASES.md matches it.
            await self._run_git(["commit", "-m", message], workspace)
        recorded = (await self._run_git(["rev-parse", feature_sha], workspace)).strip()
        if recorded != feature_sha:
            raise GitError("release commit SHA disappeared after updating RELEASES.md")
        return feature_sha

    async def _push(self, workspace: Path, username: str, token: str, repo_name: str) -> None:
        public = f"https://github.com/{username}/{repo_name}.git"
        authed = f"https://{quote(username)}:{quote(token, safe='')}@github.com/{username}/{repo_name}.git"
        try:
            await self._set_remote(workspace, authed)
            await self._run_git(["push", "-u", "origin", "HEAD:main"], workspace)
        finally:
            try:
                await self._set_remote(workspace, public)
            except GitError:
                logger.warning("could not restore a token-free origin URL")

    async def _set_remote(self, workspace: Path, url: str) -> None:
        remotes = await self._run_git(["remote"], workspace, check=False)
        if "origin" in remotes.split():
            await self._run_git(["remote", "set-url", "origin", url], workspace)
        else:
            await self._run_git(["remote", "add", "origin", url], workspace)

    def _git(self, args: list[str], cwd: Path, check: bool = True) -> str:
        command = ["git", "-c", f"safe.directory={cwd}", *args]
        env_vars = os.environ.copy()
        env_vars["GIT_TERMINAL_PROMPT"] = "0"
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env_vars,
            check=False,
        )
        if check and completed.returncode != 0:
            detail = _scrub((completed.stderr or completed.stdout or "").strip())
            shown = " ".join(_scrub(arg) for arg in args)
            raise GitError(f"git {shown} failed: {detail}")
        return completed.stdout or ""
