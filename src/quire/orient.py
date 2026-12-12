"""Cheap structural signals about a repo. No LLM, no network."""

from __future__ import annotations

import ast
from pathlib import Path

from pydantic import BaseModel, Field

from quire.git_scan import RepoFacts

SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".mypy_cache", ".ruff_cache"}
TEST_DIRS = {"test", "tests"}



class FileSummary(BaseModel):
    path: str
    docstring: str = ""
    names: list[str] = Field(default_factory=list)


class Orientation(BaseModel):
    repo: str
    tree: list[str] = Field(default_factory=list)
    files: list[FileSummary] = Field(default_factory=list)
    readme: str = ""
    commit_subjects: list[str] = Field(default_factory=list)

    def to_prompt(self) -> str:
        """Everything the model needs to propose pages, in a few thousand tokens."""
        lines = [f"# Repository: {self.repo}", "", "## Files"]
        for f in self.files:
            summary = f.docstring or ", ".join(f.names[:5])
            lines.append(f"- {f.path} :: {summary}")
        lines += ["", "## README (truncated)", self.readme[:2000]]
        lines += ["", "## Commit subjects"]
        lines += [f"- {s}" for s in self.commit_subjects[:60]]
        return "\n".join(lines)


def is_test_file(relative: str) -> bool:
    """Tests describe how code is checked, not what it does.

    Without this, the coverage pass dutifully writes pages titled
    "converter-tests" and "data-ingestion-tests", which nobody wants.
    """
    parts = relative.split("/")
    if any(part in TEST_DIRS for part in parts[:-1]):
        return True
    name = parts[-1]
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"


def _summarise(file: Path, relative: str) -> FileSummary:
    """Module docstring and top-level names, read without executing the file."""
    try:
        module = ast.parse(file.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return FileSummary(path=relative)

    raw = ast.get_docstring(module) or ""
    paragraph = raw.split("\n\n")[0].replace("\n", " ").strip()
    names = [
        node.name
        for node in module.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    ]
    return FileSummary(path=relative, docstring=paragraph[:300], names=names)


def orient(repo: Path, facts: RepoFacts) -> Orientation:
    o = Orientation(repo=repo.name, commit_subjects=facts.commit_subjects)

    readme = repo / "README.md"
    if readme.is_file():
        o.readme = readme.read_text(encoding="utf-8", errors="ignore")

    for path in sorted(repo.rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        relative = str(path.relative_to(repo))
        if is_test_file(relative):
            continue
        o.tree.append(relative)
        if path.name != "__init__.py":
            o.files.append(_summarise(path, relative))

    return o