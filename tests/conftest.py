import subprocess
from pathlib import Path

import pytest


def _run(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def tiny_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "tiny"
    repo.mkdir()
    _run(repo, "init", "-q", "-b", "main")
    _run(repo, "config", "user.email", "ada@example.com")
    _run(repo, "config", "user.name", "Ada Lovelace")

    (repo / "alpha.py").write_text('"""Alpha module."""\n')
    _run(repo, "add", "-A")
    _run(repo, "commit", "-qm", "feat: add alpha")

    _run(repo, "config", "user.name", "dependabot[bot]")
    (repo / "beta.py").write_text('"""Beta module."""\n')
    _run(repo, "add", "-A")
    _run(repo, "commit", "-qm", "chore: bump deps")

    return repo