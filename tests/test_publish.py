"""A failed GitHub publish must not be reported as a local release."""

from __future__ import annotations

import asyncio

import pytest

from src.git_manager import GitError
from src.harness import _github_release_ready, _publish


def test_empty_or_local_release_is_not_ready() -> None:
    assert _github_release_ready({"repo_url": "", "commit_sha": "local"}) is False
    assert _github_release_ready({"repo_url": "https://github.com/a/b", "commit_sha": "local"}) is False
    assert _github_release_ready(
        {"repo_url": "https://github.com/a/b", "commit_sha": "a" * 40}
    ) is True


def test_publish_failure_raises_the_git_error(monkeypatch) -> None:
    class BrokenGit:
        async def create_product_repo_and_release(self, *args):
            raise GitError("git push failed: authentication failed")

    monkeypatch.setattr("src.harness._git", BrokenGit())
    order = {"product_id": "prod-check", "client_name": "Shop", "run_id": "run-1", "order_id": "o"}
    world = {"mcp_url": "https://simhours.example/api/mcp"}

    with pytest.raises(GitError, match="authentication failed"):
        asyncio.run(_publish(order, world, {"mold": {}, "files": {}}, "1.0.0", "summary", False))
