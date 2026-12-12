from pathlib import Path

from quire.chunking import chunk_file, chunk_python, chunk_repo, chunk_text

SOURCE = '''"""Module docstring."""

import os


def alpha(x: int) -> int:
    """Double it."""
    return x * 2


class Beta:
    """A class."""

    def method(self) -> None:
        pass
'''


def test_python_chunks_split_at_definitions() -> None:
    chunks = chunk_python(SOURCE, "demo", "a.py")
    assert chunks is not None
    symbols = [chunk.symbol for chunk in chunks]
    assert symbols == ["module header", "alpha", "Beta"]


def test_python_chunks_carry_line_numbers() -> None:
    chunks = chunk_python(SOURCE, "demo", "a.py")
    assert chunks is not None
    alpha = next(chunk for chunk in chunks if chunk.symbol == "alpha")
    assert alpha.start_line < alpha.end_line
    assert "return x * 2" in alpha.text


def test_citation_includes_path_lines_and_symbol() -> None:
    chunks = chunk_python(SOURCE, "demo", "a.py")
    assert chunks is not None
    alpha = next(chunk for chunk in chunks if chunk.symbol == "alpha")
    assert alpha.citation.startswith("a.py:")
    assert "(alpha)" in alpha.citation


def test_unparseable_python_falls_back_to_windows() -> None:
    assert chunk_python("def broken(:\n", "demo", "a.py") is None


def test_text_chunks_overlap_and_keep_lines() -> None:
    body = "\n".join(f"line {i}" for i in range(400))
    chunks = chunk_text(body, "demo", "notes.md")
    assert len(chunks) > 1
    assert chunks[0].start_line == 1
    assert chunks[-1].end_line > chunks[0].end_line


def test_chunk_file_uses_windows_for_markdown(tmp_path: Path) -> None:
    note = tmp_path / "notes.md"
    note.write_text("# Title\n\nSome prose about chunking.\n")
    chunks = chunk_file(note, "demo", "notes.md")
    assert len(chunks) == 1
    assert chunks[0].symbol == ""


def test_chunk_repo_skips_caches_and_unknown_suffixes(tmp_path: Path) -> None:
    (tmp_path / "keep.py").write_text("def a() -> None:\n    pass\n")
    (tmp_path / "image.png").write_bytes(b"\x89PNG")
    cache = tmp_path / "__pycache__"
    cache.mkdir()
    (cache / "junk.py").write_text("def b() -> None:\n    pass\n")

    paths = {chunk.path for chunk in chunk_repo(tmp_path)}
    assert paths == {"keep.py"}
