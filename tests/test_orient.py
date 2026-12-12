from pathlib import Path

from quire.git_scan import scan_repo
from quire.orient import orient


def test_orient_reads_module_docstrings(tiny_repo: Path) -> None:
    o = orient(tiny_repo, scan_repo(tiny_repo))
    docs = {f.path: f.docstring for f in o.files}
    assert docs["alpha.py"] == "Alpha module."


def test_orient_keeps_the_whole_first_paragraph(tiny_repo: Path) -> None:
    (tiny_repo / "gamma.py").write_text(
        '"""Gamma module.\n\nSecond line of the same paragraph.\n\nArgs:\n    x: ignored\n"""\n'
    )
    o = orient(tiny_repo, scan_repo(tiny_repo))
    docs = {f.path: f.docstring for f in o.files}
    assert docs["gamma.py"] == "Gamma module."


def test_orient_skips_dunder_init(tiny_repo: Path) -> None:
    (tiny_repo / "__init__.py").write_text("")
    o = orient(tiny_repo, scan_repo(tiny_repo))
    assert all(f.path != "__init__.py" for f in o.files)


def test_orient_prompt_stays_small(tiny_repo: Path) -> None:
    o = orient(tiny_repo, scan_repo(tiny_repo))
    assert len(o.to_prompt()) < 20_000


def test_orient_skips_test_files(tiny_repo: Path) -> None:
    (tiny_repo / "test_alpha.py").write_text('"""Tests for alpha."""\n')
    (tiny_repo / "tests").mkdir()
    (tiny_repo / "tests" / "helpers.py").write_text('"""Test helpers."""\n')
    (tiny_repo / "conftest.py").write_text('"""Fixtures."""\n')

    o = orient(tiny_repo, scan_repo(tiny_repo))
    paths = {f.path for f in o.files}
    assert paths == {"alpha.py", "beta.py"}
