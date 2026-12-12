"""Split source files into retrievable chunks.

Code is not prose: a function's meaning lives in its signature, its body and
its imports together. Splitting every N characters cuts through the middle of
that, so Python files are split at top level definitions using the AST, and
only unparseable or non Python files fall back to overlapping windows.
"""

from __future__ import annotations

import ast
from pathlib import Path

from pydantic import BaseModel

WINDOW_CHARS = 1_500
WINDOW_OVERLAP = 200
MAX_CHUNK_CHARS = 4_000
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".mypy_cache", ".ruff_cache"}
SOURCE_SUFFIXES = {".py", ".md", ".sql", ".yaml", ".yml", ".toml", ".ipynb"}


class Chunk(BaseModel):
    """One retrievable piece of a file, with enough context to cite it."""

    repo: str
    path: str
    start_line: int
    end_line: int
    symbol: str = ""
    text: str

    @property
    def citation(self) -> str:
        where = f"{self.path}:{self.start_line}-{self.end_line}"
        return f"{where} ({self.symbol})" if self.symbol else where


def _windows(text: str, size: int = WINDOW_CHARS, overlap: int = WINDOW_OVERLAP) -> list[str]:
    if len(text) <= size:
        return [text]
    step = max(size - overlap, 1)
    pieces = (text[start : start + size] for start in range(0, len(text), step))
    return [piece for piece in pieces if piece.strip()]


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def chunk_python(source: str, repo: str, path: str) -> list[Chunk] | None:
    """Chunk at top level classes and functions. None if the file will not parse."""
    try:
        module = ast.parse(source)
    except SyntaxError:
        return None

    lines = source.splitlines()
    definitions = [
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    ]
    if not definitions:
        return None

    chunks: list[Chunk] = []

    header_end = min(node.lineno for node in definitions) - 1
    header = "\n".join(lines[:header_end]).strip()
    if header:
        chunks.append(
            Chunk(
                repo=repo,
                path=path,
                start_line=1,
                end_line=header_end,
                symbol="module header",
                text=header[:MAX_CHUNK_CHARS],
            )
        )

    for node in definitions:
        end = node.end_lineno or node.lineno
        body = "\n".join(lines[node.lineno - 1 : end])
        # a very long class still has to fit a prompt, so window it
        for part in _windows(body, MAX_CHUNK_CHARS, 0):
            chunks.append(
                Chunk(
                    repo=repo,
                    path=path,
                    start_line=node.lineno,
                    end_line=end,
                    symbol=node.name,
                    text=part,
                )
            )

    return chunks


def chunk_text(source: str, repo: str, path: str) -> list[Chunk]:
    """Overlapping windows, for files with no structure we can read."""
    chunks: list[Chunk] = []
    cursor = 0
    for window in _windows(source):
        start = source.find(window, cursor)
        start = cursor if start == -1 else start
        chunks.append(
            Chunk(
                repo=repo,
                path=path,
                start_line=_line_of(source, start),
                end_line=_line_of(source, start + len(window)),
                text=window,
            )
        )
        cursor = start + 1
    return chunks


def chunk_file(file: Path, repo: str, path: str) -> list[Chunk]:
    source = file.read_text(encoding="utf-8", errors="ignore")
    if not source.strip():
        return []
    if file.suffix == ".py":
        parsed = chunk_python(source, repo, path)
        if parsed is not None:
            return parsed
    return chunk_text(source, repo, path)


def chunk_repo(repo_path: Path) -> list[Chunk]:
    """Every chunk of every source file in one repository."""
    chunks: list[Chunk] = []
    for file in sorted(repo_path.rglob("*")):
        if not file.is_file() or file.suffix not in SOURCE_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in file.parts):
            continue
        chunks.extend(chunk_file(file, repo_path.name, str(file.relative_to(repo_path))))
    return chunks
